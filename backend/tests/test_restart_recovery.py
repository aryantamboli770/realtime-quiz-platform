"""Tests for SIGKILL server restart recovery and atomic room cleanup."""

import asyncio
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import uuid

import httpx
import websockets

from app.core.valkey import create_valkey_client
from tests.conftest import TEST_IP_SECRET, TEST_ORIGIN, TEST_SECRET, _find_free_port, cleanup_prefix, sample_quiz


def _kill_process_group(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


async def _wait_for_server(base_url: str) -> None:
    async with httpx.AsyncClient(base_url=base_url, timeout=1.0) as client:
        for _ in range(60):
            try:
                resp = await client.get("/api/health")
                if resp.status_code == 200:
                    return
            except Exception:
                pass
            await asyncio.sleep(0.1)
    raise RuntimeError(f"Uvicorn subprocess at {base_url} failed to become healthy")


async def _recv_until_type(ws, expected_type: str, timeout: float = 8.0) -> dict:
    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
        msg = json.loads(raw)
        if msg.get("type") == expected_type:
            return msg


async def test_sigkill_restart_recovery_preserves_scores_and_closes_question_once() -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    valkey_test_url = os.environ.get("VALKEY_TEST_URL", "redis://127.0.0.1:6380/1")
    test_prefix = f"quiz_test:sigkill_{uuid.uuid4().hex[:10]}:"
    port1 = _find_free_port()
    port2 = _find_free_port()

    env = os.environ.copy()
    env.update(
        {
            "TOKEN_HASH_SECRET": TEST_SECRET,
            "IP_HASH_SECRET": TEST_IP_SECRET,
            "VALKEY_URL": valkey_test_url,
            "VALKEY_TEST_URL": valkey_test_url,
            "VALKEY_KEY_PREFIX": test_prefix,
            "CORS_ORIGINS": f'["{TEST_ORIGIN}"]',
            "RECONNECT_GRACE_SECONDS": "30",
        }
    )

    proc1 = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port1),
            "--workers",
            "1",
            "--no-proxy-headers",
        ],
        cwd=str(backend_dir),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    proc2: subprocess.Popen | None = None

    try:
        base1 = f"http://127.0.0.1:{port1}"
        ws1_base = f"ws://127.0.0.1:{port1}"
        await _wait_for_server(base1)

        async with httpx.AsyncClient(base_url=base1, timeout=5.0) as http:
            room = (
                await http.post(
                    "/api/rooms", json=sample_quiz(num_questions=2, time_limit_sec=5)
                )
            ).json()
            code = room["code"]
            p1 = (
                await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})
            ).json()
            p2 = (
                await http.post(f"/api/rooms/{code}/join", json={"nickname": "Bob"})
            ).json()

        async with (
            websockets.connect(f"{ws1_base}/ws/rooms/{code}", origin=TEST_ORIGIN) as host_ws,
            websockets.connect(f"{ws1_base}/ws/rooms/{code}", origin=TEST_ORIGIN) as p1_ws,
        ):
            await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
            await _recv_until_type(host_ws, "state_sync")
            await p1_ws.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
            await _recv_until_type(p1_ws, "state_sync")

            await host_ws.send(json.dumps({"type": "start_game"}))
            await _recv_until_type(p1_ws, "question")
            await p1_ws.send(
                json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 1})
            )
            assert json.loads(await p1_ws.recv()) == {"type": "answer_ack", "accepted": True}

            # Simulate hard crash (SIGKILL whole process group)
            _kill_process_group(proc1)

        # Start fresh server process against the same isolated Valkey test prefix
        proc2 = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port2),
                "--workers",
                "1",
                "--no-proxy-headers",
            ],
            cwd=str(backend_dir),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        base2 = f"http://127.0.0.1:{port2}"
        ws2_base = f"ws://127.0.0.1:{port2}"
        await _wait_for_server(base2)

        async with (
            websockets.connect(f"{ws2_base}/ws/rooms/{code}", origin=TEST_ORIGIN) as host_re,
            websockets.connect(f"{ws2_base}/ws/rooms/{code}", origin=TEST_ORIGIN) as p1_re,
            websockets.connect(f"{ws2_base}/ws/rooms/{code}", origin=TEST_ORIGIN) as p2_re,
        ):
            await host_re.send(json.dumps({"type": "auth", "token": room["host_token"]}))
            host_sync = await _recv_until_type(host_re, "state_sync")
            assert host_sync["status"] in ("QUESTION_OPEN", "QUESTION_CLOSED")

            await p1_re.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
            p1_sync = await _recv_until_type(p1_re, "state_sync")
            assert p1_sync["has_answered"] is True
            alice_score = next(
                e["score"] for e in p1_sync["leaderboard"] if e["nickname"] == "Alice"
            )
            assert 500 <= alice_score <= 1000

            await p2_re.send(json.dumps({"type": "auth", "token": p2["player_token"]}))
            await _recv_until_type(p2_re, "state_sync")

            # Wait for recovered deadline timer (if still open) to close Q0 exactly once
            if host_sync["status"] == "QUESTION_OPEN":
                qc = await _recv_until_type(host_re, "question_closed", timeout=8.0)
                assert qc["question_index"] == 0
                assert qc["reason"] == "timeout"
                lb = await _recv_until_type(host_re, "leaderboard", timeout=2.0)
                lb_alice = next(
                    e["score"] for e in lb["entries"] if e["nickname"] == "Alice"
                )
                assert lb_alice == alice_score
    finally:
        _kill_process_group(proc1)
        if proc2 is not None:
            _kill_process_group(proc2)
        await cleanup_prefix(valkey_test_url, test_prefix)


async def test_startup_recovery_closes_expired_question_immediately_and_once(
    server_factory,
) -> None:
    async with server_factory(CLEANUP_INTERVAL_SECONDS=60.0) as ctx:
        http = ctx["http"]
        settings = ctx["settings"]
        room_service = ctx["app"].state.room_service
        coordinator = ctx["app"].state.coordinator

        room = (await http.post("/api/rooms", json=sample_quiz(num_questions=1))).json()
        code = room["code"]
        await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})
        await room_service.start_game(code)

        # Force q_deadline_ms into the past while still QUESTION_OPEN (simulating downtime past deadline)
        valkey = create_valkey_client(settings.VALKEY_URL)
        try:
            await valkey.hset(
                room_service.keys.room_meta(code),
                mapping={"q_deadline_ms": "1000"},
            )
        finally:
            await valkey.aclose()

        # Running startup recovery closes immediately and only once
        await coordinator.startup()
        assert (await room_service.get_room_status(code)).value == "QUESTION_CLOSED"
        # Calling recovery/close again is a safe no-op
        assert await coordinator.close_question(code, 0, "timeout") is False


async def test_cleanup_removes_all_keys_and_survives_reconnect_race(server_factory) -> None:
    async with server_factory(
        FINISHED_ROOM_RETENTION_SECONDS=1,
        ABANDONED_ROOM_IDLE_SECONDS=1,
        CLEANUP_INTERVAL_SECONDS=60.0,
    ) as ctx:
        http = ctx["http"]
        ws_base = ctx["ws_base_url"]
        settings = ctx["settings"]
        room_service = ctx["app"].state.room_service
        valkey = create_valkey_client(settings.VALKEY_URL)

        try:
            # 1. Finished room cleanup leaves ZERO keys in Valkey
            r1 = (await http.post("/api/rooms", json=sample_quiz(num_questions=2))).json()
            code1 = r1["code"]
            p1 = (await http.post(f"/api/rooms/{code1}/join", json={"nickname": "Alice"})).json()
            await room_service.start_game(code1)
            await room_service.submit_answer(code1, p1["player_id"], 0, 1)
            await room_service.end_game(code1)

            # Force finished_at_ms older than retention window
            await valkey.hset(room_service.keys.room_meta(code1), "finished_at_ms", "1000")
            deleted = await room_service.cleanup_candidate_rooms()
            assert deleted == 1
            leaked_keys = [
                k async for k in valkey.scan_iter(match=f"{settings.VALKEY_KEY_PREFIX}room:{code1}:*")
            ]
            assert leaked_keys == []

            # 2. Abandoned room (0 connections, idle past limit) is removed with zero leaked keys
            r2 = (await http.post("/api/rooms", json=sample_quiz(num_questions=1))).json()
            code2 = r2["code"]
            await valkey.hset(
                room_service.keys.room_meta(code2),
                mapping={"last_activity_ms": "1000", "ws_conn_count": "0"},
            )
            deleted2 = await room_service.cleanup_candidate_rooms()
            assert deleted2 == 1
            leaked_keys2 = [
                k async for k in valkey.scan_iter(match=f"{settings.VALKEY_KEY_PREFIX}room:{code2}:*")
            ]
            assert leaked_keys2 == []

            # 3. Room reconnected right before cleanup survives atomic Lua re-check
            r3 = (await http.post("/api/rooms", json=sample_quiz(num_questions=1))).json()
            code3 = r3["code"]
            await valkey.hset(
                room_service.keys.room_meta(code3),
                mapping={"last_activity_ms": "1000", "ws_conn_count": "0"},
            )
            async with websockets.connect(
                f"{ws_base}/ws/rooms/{code3}", origin=TEST_ORIGIN
            ) as host_ws:
                await host_ws.send(json.dumps({"type": "auth", "token": r3["host_token"]}))
                await _recv_until_type(host_ws, "state_sync")

                deleted3 = await room_service.cleanup_candidate_rooms()
                assert deleted3 == 0
                assert await valkey.exists(room_service.keys.room_meta(code3)) == 1
        finally:
            await valkey.aclose()
