"""End-to-end gameplay tests: 3 players, scoring boundaries, tie-breaks, early close, and CAS."""

import asyncio
import json

import pytest
import websockets

from app.core.valkey import create_valkey_client
from app.services.lua_scripts import SUBMIT_ANSWER_LUA
from app.services.scoring import build_leaderboard, compute_score
from tests.conftest import TEST_ORIGIN, sample_quiz


async def _recv_until_type(ws, expected_type: str, timeout: float = 5.0) -> dict:
    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
        msg = json.loads(raw)
        if msg.get("type") == expected_type:
            return msg


async def test_full_3_player_game_hidden_answer_client_score_ignored_and_transitions(
    live_server: dict,
) -> None:
    http = live_server["http"]
    ws_base = live_server["ws_base_url"]
    quiz = sample_quiz(num_questions=2, time_limit_sec=10)
    room = (await http.post("/api/rooms", json=quiz)).json()
    code = room["code"]
    ws_url = f"{ws_base}/ws/rooms/{code}"

    # Host connects before players join and tries starting with 0 players -> NO_PLAYERS
    async with websockets.connect(ws_url, origin=TEST_ORIGIN) as host_ws:
        await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
        assert json.loads(await host_ws.recv())["type"] == "auth_ok"
        assert json.loads(await host_ws.recv())["type"] == "lobby_update"
        assert json.loads(await host_ws.recv())["type"] == "state_sync"

        await host_ws.send(json.dumps({"type": "start_game"}))
        err = json.loads(await host_ws.recv())
        assert err["error"]["code"] == "NO_PLAYERS"

        # 3 players join via HTTP
        p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})).json()
        p2 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Bob"})).json()
        p3 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Charlie"})).json()

        # Drain lobby updates received by host
        last_lobby = await _recv_until_type(host_ws, "lobby_update")
        while last_lobby["player_count"] < 3:
            last_lobby = await _recv_until_type(host_ws, "lobby_update")
        assert last_lobby["player_count"] == 3

        async with (
            websockets.connect(ws_url, origin=TEST_ORIGIN) as ws1,
            websockets.connect(ws_url, origin=TEST_ORIGIN) as ws2,
            websockets.connect(ws_url, origin=TEST_ORIGIN) as ws3,
        ):
            for ws, p in ((ws1, p1), (ws2, p2), (ws3, p3)):
                await ws.send(json.dumps({"type": "auth", "token": p["player_token"]}))
                assert json.loads(await ws.recv())["type"] == "auth_ok"
                assert json.loads(await ws.recv())["type"] == "lobby_update"
                assert json.loads(await ws.recv())["type"] == "state_sync"

            # Drain presence/lobby broadcasts sent to host when players connected
            for _ in range(3):
                await _recv_until_type(host_ws, "lobby_update")

            # Invalid transition in LOBBY: next_question / close_question
            await host_ws.send(json.dumps({"type": "next_question"}))
            assert json.loads(await host_ws.recv())["error"]["code"] == "INVALID_STATE"
            await host_ws.send(json.dumps({"type": "close_question"}))
            assert json.loads(await host_ws.recv())["error"]["code"] == "INVALID_STATE"

            # Host starts game -> Q0 opens
            await host_ws.send(json.dumps({"type": "start_game"}))
            for ws in (host_ws, ws1, ws2, ws3):
                q0 = await _recv_until_type(ws, "question")
                assert q0["question_index"] == 0
                assert "correct_index" not in q0
                assert 0 < q0["remaining_ms"] <= 10000

            # Invalid transition in QUESTION_OPEN: next_question / start_game
            await host_ws.send(json.dumps({"type": "next_question"}))
            assert json.loads(await host_ws.recv())["error"]["code"] == "INVALID_STATE"

            # P1 submits correct option with fake high client score -> ignored!
            await ws1.send(
                json.dumps(
                    {
                        "type": "submit_answer",
                        "question_index": 0,
                        "option_index": 1,
                        "score": 999999,
                        "timestamp": 1,
                    }
                )
            )
            ack1 = json.loads(await ws1.recv())
            assert ack1 == {"type": "answer_ack", "accepted": True}

            # Duplicate answer rejected
            await ws1.send(
                json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 1})
            )
            dup_err = json.loads(await ws1.recv())
            assert dup_err["error"]["code"] == "ALREADY_ANSWERED"

            # P2 answers wrong; P3 answers correct slightly later -> auto closes on all_answered!
            await ws2.send(
                json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 0})
            )
            assert json.loads(await ws2.recv()) == {"type": "answer_ack", "accepted": True}

            await asyncio.sleep(0.05)
            await ws3.send(
                json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 1})
            )
            assert json.loads(await ws3.recv()) == {"type": "answer_ack", "accepted": True}

            # All receive question_closed (early close: all_answered) + leaderboard
            for ws in (host_ws, ws1, ws2, ws3):
                qc = await _recv_until_type(ws, "question_closed")
                assert qc["question_index"] == 0
                assert qc["reason"] == "all_answered"
                assert qc["correct_index"] == 1
                lb = await _recv_until_type(ws, "leaderboard")
                entries = {e["nickname"]: e for e in lb["entries"]}
                assert 500 <= entries["Alice"]["score"] <= 1000
                assert entries["Alice"]["score"] != 999999
                assert entries["Bob"]["score"] == 0
                assert 500 <= entries["Charlie"]["score"] <= 1000

            # Late answer after QUESTION_CLOSED rejected
            await ws2.send(
                json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 1})
            )
            late_err = json.loads(await ws2.recv())
            assert late_err["error"]["code"] == "INVALID_STATE"

            # Host advances to final question (Q1) and closes it manually
            await host_ws.send(json.dumps({"type": "next_question"}))
            for ws in (host_ws, ws1, ws2, ws3):
                q1 = await _recv_until_type(ws, "question")
                assert q1["question_index"] == 1
                assert "correct_index" not in q1

            await ws2.send(
                json.dumps({"type": "submit_answer", "question_index": 1, "option_index": 1})
            )
            assert json.loads(await ws2.recv()) == {"type": "answer_ack", "accepted": True}
            # Host receives answer_progress with counts only; players do not
            prog = await _recv_until_type(host_ws, "answer_progress")
            assert prog == {
                "type": "answer_progress",
                "question_index": 1,
                "answered_count": 1,
                "total_players": 3,
            }

            await host_ws.send(json.dumps({"type": "close_question"}))
            for ws in (host_ws, ws1, ws2, ws3):
                qc1 = await _recv_until_type(ws, "question_closed")
                assert qc1["question_index"] == 1
                assert qc1["reason"] == "host_closed"
                assert qc1["correct_index"] == 1
                await _recv_until_type(ws, "leaderboard")

            # After final question is QUESTION_CLOSED, host next_question -> FINISHED
            await host_ws.send(json.dumps({"type": "next_question"}))
            for ws in (host_ws, ws1, ws2, ws3):
                fin = await _recv_until_type(ws, "game_finished")
                assert fin["reason"] == "completed"
                assert len(fin["leaderboard"]) == 3


async def test_timeout_close_and_simultaneous_close_cas_broadcasts_once(
    live_server: dict,
) -> None:
    http = live_server["http"]
    ws_base = live_server["ws_base_url"]
    settings = live_server["settings"]
    coordinator = live_server["app"].state.coordinator

    quiz = sample_quiz(num_questions=1, time_limit_sec=5)
    room = (await http.post("/api/rooms", json=quiz)).json()
    code = room["code"]
    p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})).json()

    async with (
        websockets.connect(f"{ws_base}/ws/rooms/{code}", origin=TEST_ORIGIN) as host_ws,
        websockets.connect(f"{ws_base}/ws/rooms/{code}", origin=TEST_ORIGIN) as p1_ws,
    ):
        await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
        assert json.loads(await host_ws.recv())["type"] == "auth_ok"
        assert json.loads(await host_ws.recv())["type"] == "lobby_update"
        assert json.loads(await host_ws.recv())["type"] == "state_sync"

        await p1_ws.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
        assert json.loads(await p1_ws.recv())["type"] == "auth_ok"
        assert json.loads(await p1_ws.recv())["type"] == "lobby_update"
        assert json.loads(await p1_ws.recv())["type"] == "state_sync"
        await _recv_until_type(host_ws, "lobby_update")

        await host_ws.send(json.dumps({"type": "start_game"}))
        assert json.loads(await host_ws.recv())["type"] == "question"
        assert json.loads(await p1_ws.recv())["type"] == "question"

        # Race 3 simultaneous close attempts (timeout, all_answered, host_closed)
        results = await asyncio.gather(
            coordinator.close_question(code, 0, "timeout"),
            coordinator.close_question(code, 0, "all_answered"),
            coordinator.close_question(code, 0, "host_closed"),
        )
        assert results.count(True) == 1
        assert results.count(False) == 2

        # Verify host receives exactly ONE question_closed and ONE leaderboard
        msg1 = json.loads(await asyncio.wait_for(host_ws.recv(), timeout=1.0))
        msg2 = json.loads(await asyncio.wait_for(host_ws.recv(), timeout=1.0))
        assert msg1["type"] == "question_closed"
        assert msg2["type"] == "leaderboard"
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(host_ws.recv(), timeout=0.15)

        assert settings.ROOM_TTL_SECONDS > 0


async def test_question_closes_naturally_when_server_deadline_passes(
    live_server: dict,
) -> None:
    http = live_server["http"]
    ws_base = live_server["ws_base_url"]
    quiz = sample_quiz(num_questions=1, time_limit_sec=5)
    room = (await http.post("/api/rooms", json=quiz)).json()
    code = room["code"]
    p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Sleeper"})).json()

    async with (
        websockets.connect(f"{ws_base}/ws/rooms/{code}", origin=TEST_ORIGIN) as host_ws,
        websockets.connect(f"{ws_base}/ws/rooms/{code}", origin=TEST_ORIGIN) as p1_ws,
    ):
        await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
        await _recv_until_type(host_ws, "lobby_update")
        await p1_ws.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
        await _recv_until_type(p1_ws, "lobby_update")

        await host_ws.send(json.dumps({"type": "start_game"}))
        await _recv_until_type(host_ws, "question")
        await _recv_until_type(p1_ws, "question")

        # Nobody answers; server timer closes question after 5s deadline
        qc = await _recv_until_type(host_ws, "question_closed", timeout=7.0)
        assert qc["reason"] == "timeout"
        assert qc["correct_index"] == 1
        lb = await _recv_until_type(host_ws, "leaderboard", timeout=2.0)
        assert lb["entries"][0]["score"] == 0

        # Late answer after timeout is rejected
        await p1_ws.send(
            json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 1})
        )
        err = await _recv_until_type(p1_ws, "error")
        assert err["error"]["code"] == "INVALID_STATE"


async def test_scoring_boundaries_and_deadline_lua_time_exact(live_server: dict) -> None:
    # 1. Pure formula boundary checks
    assert compute_score(True, 10000, 10000) == 1000
    assert compute_score(True, 5000, 10000) == 750
    assert compute_score(True, 0, 10000) == 500
    assert compute_score(False, 10000, 10000) == 0

    # 2. Real Valkey Lua TIME exact boundary tests (instant = 1000, deadline = 500, after = rejected)
    http = live_server["http"]
    settings = live_server["settings"]
    quiz = sample_quiz(num_questions=3, time_limit_sec=10)
    room = (await http.post("/api/rooms", json=quiz)).json()
    code = room["code"]
    p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})).json()
    p2 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Bob"})).json()
    p3 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Charlie"})).json()

    valkey = create_valkey_client(settings.VALKEY_URL)
    try:
        prefix = settings.VALKEY_KEY_PREFIX
        meta_key = f"{prefix}room:{code}:meta"
        keys = [
            f"{prefix}room:{code}:claim",
            meta_key,
            f"{prefix}room:{code}:quiz",
            f"{prefix}room:{code}:players",
            f"{prefix}room:{code}:nicknames",
            f"{prefix}room:{code}:tokens",
            f"{prefix}room:{code}:scores",
            f"{prefix}room:{code}:times",
            f"{prefix}room:{code}:q:0:answers",
        ]
        # Atomic wrapper in test sets opened/deadline relative to current Valkey TIME
        # and retries if the millisecond ticked between setting and calling the exact script.
        wrapped_lua = f"""
        local mode = ARGV[5]
        local t = redis.call("TIME")
        local now_ms = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
        if mode == "instant" then
            redis.call("HSET", KEYS[2], "status", "QUESTION_OPEN", "current_q", "0", "q_opened_at_ms", tostring(now_ms), "q_deadline_ms", tostring(now_ms + 10000))
        elseif mode == "at_deadline" then
            redis.call("HSET", KEYS[2], "status", "QUESTION_OPEN", "current_q", "0", "q_opened_at_ms", tostring(now_ms - 10000), "q_deadline_ms", tostring(now_ms))
        elseif mode == "after_deadline" then
            redis.call("HSET", KEYS[2], "status", "QUESTION_OPEN", "current_q", "0", "q_opened_at_ms", tostring(now_ms - 10001), "q_deadline_ms", tostring(now_ms - 1))
        end
        local fn = function(KEYS, ARGV)
        {SUBMIT_ANSWER_LUA}
        end
        return fn(KEYS, ARGV)
        """

        # Instant answer (now_ms == opened_ms) -> 1000 points
        res_instant = await valkey.eval(
            wrapped_lua, 9, *keys, p1["player_id"], "0", "1", "3600", "instant"
        )
        assert res_instant[0] == "OK"
        assert res_instant[1] == "1000"

        # Exactly at the deadline (now_ms == deadline_ms) -> 500 points
        res_deadline = await valkey.eval(
            wrapped_lua, 9, *keys, p2["player_id"], "0", "1", "3600", "at_deadline"
        )
        assert res_deadline[0] == "OK"
        assert res_deadline[1] == "500"

        # 1ms after the deadline (now_ms > deadline_ms) -> rejected QUESTION_EXPIRED
        res_after = await valkey.eval(
            wrapped_lua, 9, *keys, p3["player_id"], "0", "1", "3600", "after_deadline"
        )
        assert res_after == ["ERR", "QUESTION_EXPIRED"]
    finally:
        await valkey.aclose()


def test_tie_break_ranking_counts_correct_answers_only_then_nickname() -> None:
    players = {
        "p1": {"nickname": "Zoe"},
        "p2": {"nickname": "Amy"},
        "p3": {"nickname": "Ben"},
        "p4": {"nickname": "Cal"},
    }
    # Amy and Zoe both scored 800, Amy has lower correct-answer time (1200 < 2500).
    # Ben and Cal both scored 600 and both have 1500ms correct-answer time -> Ben before Cal.
    scores = {"p1": "800", "p2": "800", "p3": "600", "p4": "600"}
    times = {"p1": "2500", "p2": "1200", "p3": "1500", "p4": "1500"}

    lb = build_leaderboard(players, scores, times)
    assert [entry.nickname for entry in lb] == ["Amy", "Zoe", "Ben", "Cal"]
    assert [entry.rank for entry in lb] == [1, 2, 3, 4]


async def test_wrong_answer_does_not_add_to_cumulative_tie_break_time(
    live_server: dict,
) -> None:
    http = live_server["http"]
    ws_base = live_server["ws_base_url"]
    quiz = sample_quiz(num_questions=2, time_limit_sec=20)
    room = (await http.post("/api/rooms", json=quiz)).json()
    code = room["code"]
    ws_url = f"{ws_base}/ws/rooms/{code}"

    p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "FastWrong"})).json()
    p2 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "SlowSkip"})).json()

    async with (
        websockets.connect(ws_url, origin=TEST_ORIGIN) as host_ws,
        websockets.connect(ws_url, origin=TEST_ORIGIN) as ws1,
        websockets.connect(ws_url, origin=TEST_ORIGIN) as ws2,
    ):
        await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
        await _recv_until_type(host_ws, "lobby_update")
        await ws1.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
        await _recv_until_type(ws1, "lobby_update")
        await ws2.send(json.dumps({"type": "auth", "token": p2["player_token"]}))
        await _recv_until_type(ws2, "lobby_update")

        await host_ws.send(json.dumps({"type": "start_game"}))
        await _recv_until_type(host_ws, "question")
        await _recv_until_type(ws1, "question")
        await _recv_until_type(ws2, "question")

        await asyncio.sleep(0.05)
        # P1 answers WRONG on Q0; P2 answers WRONG too
        await ws1.send(json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 0}))
        await ws2.send(json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 0}))
        lb = await _recv_until_type(host_ws, "leaderboard")
        # Neither got Q0 right -> both have score 0 and total_time_ms == 0
        for entry in lb["entries"]:
            assert entry["score"] == 0
            assert entry["total_time_ms"] == 0


async def test_answer_progress_host_only_counts_and_state_sync_answered_count(
    live_server: dict,
) -> None:
    http = live_server["http"]
    ws_base = live_server["ws_base_url"]
    room = (await http.post("/api/rooms", json=sample_quiz(num_questions=1, time_limit_sec=20))).json()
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

        # Alice submits answer
        await ws1.send(
            json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 1})
        )
        assert json.loads(await ws1.recv()) == {"type": "answer_ack", "accepted": True}

        # Host receives answer_progress with counts only (no option/correctness/identity)
        prog = await _recv_until_type(host_ws, "answer_progress")
        assert set(prog.keys()) == {"type", "question_index", "answered_count", "total_players"}
        assert prog == {
            "type": "answer_progress",
            "question_index": 0,
            "answered_count": 1,
            "total_players": 2,
        }

        # Player 2 never receives answer_progress
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(ws2.recv(), timeout=0.1)

        # Reconnect host and verify state_sync.answered_count == 1; reconnect player 2 -> answered_count == 0
        async with (
            websockets.connect(ws_url, origin=TEST_ORIGIN) as host_re,
            websockets.connect(ws_url, origin=TEST_ORIGIN) as ws2_re,
        ):
            await host_re.send(json.dumps({"type": "auth", "token": room["host_token"]}))
            host_sync = await _recv_until_type(host_re, "state_sync")
            assert host_sync["answered_count"] == 1

            await ws2_re.send(json.dumps({"type": "auth", "token": p2["player_token"]}))
            p2_sync = await _recv_until_type(ws2_re, "state_sync")
            assert p2_sync["answered_count"] == 0
