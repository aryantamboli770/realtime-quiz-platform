"""Tests for reconnection, state_sync safety, duplicate token 4002, grace periods, and host_left CAS."""

import asyncio
import json

import pytest
import websockets
from websockets.exceptions import ConnectionClosed

from tests.conftest import TEST_ORIGIN, sample_quiz


async def _recv_until_type(ws, expected_type: str, timeout: float = 5.0) -> dict:
    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
        msg = json.loads(raw)
        if msg.get("type") == expected_type:
            return msg


async def test_player_reconnect_during_question_and_reveal_and_state_sync_safety(
    server_factory,
) -> None:
    # Use a short grace period (0.2s) to ALSO prove mid-game players are NOT expired after grace
    async with server_factory(RECONNECT_GRACE_SECONDS=0.2) as ctx:
        http = ctx["http"]
        ws_base = ctx["ws_base_url"]
        room = (await http.post("/api/rooms", json=sample_quiz(num_questions=2, time_limit_sec=20))).json()
        code = room["code"]
        ws_url = f"{ws_base}/ws/rooms/{code}"

        p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})).json()
        p2 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Bob"})).json()

        async with (
            websockets.connect(ws_url, origin=TEST_ORIGIN) as host_ws,
            websockets.connect(ws_url, origin=TEST_ORIGIN) as ws1,
            websockets.connect(ws_url, origin=TEST_ORIGIN) as ws2,
        ):
            await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
            await _recv_until_type(host_ws, "state_sync")

            await ws1.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
            await _recv_until_type(ws1, "state_sync")
            await ws2.send(json.dumps({"type": "auth", "token": p2["player_token"]}))
            await _recv_until_type(ws2, "state_sync")

            await host_ws.send(json.dumps({"type": "start_game"}))
            await _recv_until_type(host_ws, "question")
            await _recv_until_type(ws1, "question")
            await _recv_until_type(ws2, "question")

            # Alice answers Q0; Bob does NOT answer yet
            await ws1.send(
                json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 1})
            )
            assert json.loads(await ws1.recv()) == {"type": "answer_ack", "accepted": True}

            # Alice disconnects and stays away longer than RECONNECT_GRACE_SECONDS (0.2s)
            await ws1.close()
            pres = await _recv_until_type(host_ws, "presence_update")
            alice_status = next(p for p in pres["players"] if p["nickname"] == "Alice")
            assert alice_status["connected"] is False

            await asyncio.sleep(0.35)

            # Alice reconnects mid-question with same token (NO RECONNECT_EXPIRED mid-game!)
            async with websockets.connect(ws_url, origin=TEST_ORIGIN) as ws1_re:
                await ws1_re.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
                sync = await _recv_until_type(ws1_re, "state_sync")
                assert sync["status"] == "QUESTION_OPEN"
                assert sync["current_question_index"] == 0
                assert sync["has_answered"] is True
                # Security: state_sync MUST NOT leak correct_index or other players' answers while open
                assert sync["correct_index"] is None
                assert sync["current_question"] is not None
                assert "correct_index" not in sync["current_question"]
                assert 0 < sync["current_question"]["remaining_ms"] <= 20000
                assert "answers" not in json.dumps(sync)

                # Bob disconnects during QUESTION_OPEN; Alice already answered -> all connected answered -> auto close!
                await ws2.close()
                qc = await _recv_until_type(host_ws, "question_closed")
                assert qc["reason"] == "all_answered"
                assert qc["correct_index"] == 1

                # Bob reconnects during QUESTION_CLOSED reveal and receives full reveal state_sync
                async with websockets.connect(ws_url, origin=TEST_ORIGIN) as ws2_re:
                    await ws2_re.send(json.dumps({"type": "auth", "token": p2["player_token"]}))
                    sync_closed = await _recv_until_type(ws2_re, "state_sync")
                    assert sync_closed["status"] == "QUESTION_CLOSED"
                    assert sync_closed["correct_index"] == 1
                    assert sync_closed["has_answered"] is False
                    lb_map = {e["nickname"]: e["score"] for e in sync_closed["leaderboard"]}
                    assert 500 <= lb_map["Alice"] <= 1000
                    assert lb_map["Bob"] == 0


async def test_duplicate_socket_replaces_old_with_4002_without_false_disconnect(
    live_server: dict,
) -> None:
    http = live_server["http"]
    ws_base = live_server["ws_base_url"]
    room = (await http.post("/api/rooms", json=sample_quiz(num_questions=1))).json()
    code = room["code"]
    ws_url = f"{ws_base}/ws/rooms/{code}"
    p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})).json()

    async with websockets.connect(ws_url, origin=TEST_ORIGIN) as host_ws:
        await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
        await _recv_until_type(host_ws, "state_sync")

        ws1 = await websockets.connect(ws_url, origin=TEST_ORIGIN)
        await ws1.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
        await _recv_until_type(ws1, "state_sync")

        # Second socket connects with Alice's same token -> replaces ws1
        async with websockets.connect(ws_url, origin=TEST_ORIGIN) as ws2:
            await ws2.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
            await _recv_until_type(ws2, "state_sync")

            err = json.loads(await asyncio.wait_for(ws1.recv(), timeout=2.0))
            assert err["error"]["code"] == "SESSION_REPLACED"
            with pytest.raises(ConnectionClosed) as exc_info:
                await asyncio.wait_for(ws1.recv(), timeout=2.0)
            assert exc_info.value.rcvd is not None
            assert exc_info.value.rcvd.code == 4002

            # Alice must still be marked connected and able to play normally on ws2
            await asyncio.sleep(0.05)
            await host_ws.send(json.dumps({"type": "start_game"}))
            q = await _recv_until_type(ws2, "question")
            assert q["question_index"] == 0
            await ws2.send(
                json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 1})
            )
            assert json.loads(await ws2.recv()) == {"type": "answer_ack", "accepted": True}
            qc = await _recv_until_type(ws2, "question_closed")
            assert qc["reason"] == "all_answered"


async def test_lobby_player_removed_after_grace_period_and_told_to_rejoin(
    server_factory,
) -> None:
    async with server_factory(RECONNECT_GRACE_SECONDS=0.2) as ctx:
        http = ctx["http"]
        ws_base = ctx["ws_base_url"]
        room = (await http.post("/api/rooms", json=sample_quiz(num_questions=1))).json()
        code = room["code"]
        ws_url = f"{ws_base}/ws/rooms/{code}"
        p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})).json()

        async with websockets.connect(ws_url, origin=TEST_ORIGIN) as host_ws:
            await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
            await _recv_until_type(host_ws, "state_sync")

            ws1 = await websockets.connect(ws_url, origin=TEST_ORIGIN)
            await ws1.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
            await _recv_until_type(ws1, "state_sync")

            # Player drops in LOBBY and stays disconnected beyond 0.2s grace
            await ws1.close()
            lobby_after = await _recv_until_type(host_ws, "lobby_update", timeout=2.0)
            while lobby_after["player_count"] > 0:
                lobby_after = await _recv_until_type(host_ws, "lobby_update", timeout=2.0)
            assert lobby_after["player_count"] == 0

            # Old token is rejected with a clear error telling them to rejoin
            async with websockets.connect(ws_url, origin=TEST_ORIGIN) as ws1_late:
                await ws1_late.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
                err = json.loads(await asyncio.wait_for(ws1_late.recv(), timeout=2.0))
                assert err["error"]["code"] == "UNAUTHORIZED"
                assert "rejoin" in err["error"]["message"].lower()

            # Freed nickname can now be reused cleanly
            rejoin = await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})
            assert rejoin.status_code == 200


async def test_host_disconnect_grace_expiry_ends_game_and_cas_race_with_reconnect(
    server_factory,
) -> None:
    # 1. Host drops and grace expires -> game ends with reason host_left
    async with server_factory(RECONNECT_GRACE_SECONDS=0.25) as ctx:
        http = ctx["http"]
        ws_base = ctx["ws_base_url"]
        room = (await http.post("/api/rooms", json=sample_quiz(num_questions=1, time_limit_sec=20))).json()
        code = room["code"]
        ws_url = f"{ws_base}/ws/rooms/{code}"
        p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})).json()

        host_ws = await websockets.connect(ws_url, origin=TEST_ORIGIN)
        await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
        await _recv_until_type(host_ws, "state_sync")

        async with websockets.connect(ws_url, origin=TEST_ORIGIN) as p1_ws:
            await p1_ws.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
            await _recv_until_type(p1_ws, "state_sync")

            await host_ws.send(json.dumps({"type": "start_game"}))
            await _recv_until_type(p1_ws, "question")

            # Host drops mid-question
            await host_ws.close()
            pres = await _recv_until_type(p1_ws, "presence_update")
            assert pres["host_connected"] is False

            finished = await _recv_until_type(p1_ws, "game_finished", timeout=2.0)
            assert finished["reason"] == "host_left"

    # 2. Atomic CAS race: host reconnects at the exact moment host_left grace tries to end game
    async with server_factory(RECONNECT_GRACE_SECONDS=1.0) as ctx:
        http = ctx["http"]
        ws_base = ctx["ws_base_url"]
        coordinator = ctx["app"].state.coordinator
        room_service = ctx["app"].state.room_service
        room = (await http.post("/api/rooms", json=sample_quiz(num_questions=1, time_limit_sec=20))).json()
        code = room["code"]
        ws_url = f"{ws_base}/ws/rooms/{code}"
        p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})).json()

        host_ws = await websockets.connect(ws_url, origin=TEST_ORIGIN)
        await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
        await _recv_until_type(host_ws, "state_sync")

        async with websockets.connect(ws_url, origin=TEST_ORIGIN) as p1_ws:
            await p1_ws.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
            await _recv_until_type(p1_ws, "state_sync")
            await host_ws.send(json.dumps({"type": "start_game"}))
            await _recv_until_type(p1_ws, "question")
            await host_ws.close()
            await _recv_until_type(p1_ws, "presence_update")

            # Cancel automatic background timer and set host_disconnected_at_ms past grace
            # so ONLY our concurrent gather races reconnect vs end_game_host_left
            coordinator._cancel_host_grace_timer(code)
            await room_service.valkey.hset(
                room_service.keys.room_meta(code), "host_disconnected_at_ms", "1000"
            )

            async def _reconnect_host() -> str:
                async with websockets.connect(ws_url, origin=TEST_ORIGIN) as h2:
                    await h2.send(json.dumps({"type": "auth", "token": room["host_token"]}))
                    sync = await _recv_until_type(h2, "state_sync")
                    return sync["status"]

            status_seen, host_left_won = await asyncio.gather(
                _reconnect_host(),
                coordinator.end_game_host_left(code),
            )
            final_status = (await room_service.get_room_status(code)).value
            # Exactly one outcome: either host_left won (FINISHED) or reconnect won (QUESTION_OPEN)
            if host_left_won:
                assert final_status == "FINISHED"
            else:
                assert status_seen == "QUESTION_OPEN"
                assert final_status == "QUESTION_OPEN"


async def test_simultaneous_close_attempts_after_reconnects(live_server: dict) -> None:
    http = live_server["http"]
    ws_base = live_server["ws_base_url"]
    coordinator = live_server["app"].state.coordinator
    room = (await http.post("/api/rooms", json=sample_quiz(num_questions=1, time_limit_sec=20))).json()
    code = room["code"]
    ws_url = f"{ws_base}/ws/rooms/{code}"
    p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})).json()

    host_ws = await websockets.connect(ws_url, origin=TEST_ORIGIN)
    await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
    await _recv_until_type(host_ws, "state_sync")
    p1_ws = await websockets.connect(ws_url, origin=TEST_ORIGIN)
    await p1_ws.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
    await _recv_until_type(p1_ws, "state_sync")

    await host_ws.send(json.dumps({"type": "start_game"}))
    await _recv_until_type(host_ws, "question")
    await _recv_until_type(p1_ws, "question")

    # Both host and player disconnect and reconnect during QUESTION_OPEN
    await host_ws.close()
    await p1_ws.close()

    async with (
        websockets.connect(ws_url, origin=TEST_ORIGIN) as host_re,
        websockets.connect(ws_url, origin=TEST_ORIGIN) as p1_re,
    ):
        await host_re.send(json.dumps({"type": "auth", "token": room["host_token"]}))
        await _recv_until_type(host_re, "state_sync")
        await p1_re.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
        await _recv_until_type(p1_re, "state_sync")

        await p1_re.send(
            json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 1})
        )
        # Race host close + coordinator timeout simultaneously after reconnects
        results = await asyncio.gather(
            coordinator.close_question(code, 0, "host_closed"),
            coordinator.close_question(code, 0, "timeout"),
        )
        assert results.count(True) <= 1
        qc = await _recv_until_type(host_re, "question_closed")
        assert qc["question_index"] == 0
        with pytest.raises(asyncio.TimeoutError):
            await _recv_until_type(host_re, "question_closed", timeout=0.15)
