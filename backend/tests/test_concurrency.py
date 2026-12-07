"""Concurrency tests for atomic single-answer enforcement, 20-player rush, and multi-room isolation."""

import asyncio
import json

import websockets

from tests.conftest import TEST_ORIGIN, sample_quiz


async def _recv_until_type(ws, expected_type: str, timeout: float = 8.0) -> dict:
    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
        msg = json.loads(raw)
        if msg.get("type") == expected_type:
            return msg


async def test_20_concurrent_submissions_from_same_player_accepts_exactly_one(
    live_server: dict,
) -> None:
    http = live_server["http"]
    ws_base = live_server["ws_base_url"]
    room = (await http.post("/api/rooms", json=sample_quiz(num_questions=1, time_limit_sec=20))).json()
    code = room["code"]
    p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Spammer"})).json()
    p2 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Observer"})).json()

    ws_url = f"{ws_base}/ws/rooms/{code}"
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
        await _recv_until_type(ws1, "question")

        room_service = live_server["app"].state.room_service
        tasks = [
            room_service.submit_answer(code, p1["player_id"], 0, 1)
            for _ in range(20)
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        successes = [r for r in results if not isinstance(r, Exception)]
        failures = [r for r in results if isinstance(r, Exception)]

        assert len(successes) == 1
        assert len(failures) == 19
        assert all(getattr(f, "code", None) == "ALREADY_ANSWERED" for f in failures)

        await host_ws.send(json.dumps({"type": "close_question"}))
        qc = await _recv_until_type(host_ws, "question_closed")
        lb = await _recv_until_type(host_ws, "leaderboard")
        assert len(qc["player_results"]) == 2
        spammer_res = next(r for r in qc["player_results"] if r["player_id"] == p1["player_id"])
        spammer_lb = next(e for e in lb["entries"] if e["player_id"] == p1["player_id"])
        assert spammer_res["points_awarded"] == spammer_lb["score"]
        assert 500 <= spammer_lb["score"] <= 1000


async def _run_simultaneous_players_game(live_server: dict, num_players: int) -> None:
    http = live_server["http"]
    ws_base = live_server["ws_base_url"]
    quiz = sample_quiz(num_questions=2, time_limit_sec=20)
    room = (await http.post("/api/rooms", json=quiz)).json()
    code = room["code"]
    ws_url = f"{ws_base}/ws/rooms/{code}"

    players = []
    for idx in range(num_players):
        p = (await http.post(f"/api/rooms/{code}/join", json={"nickname": f"Player{idx}"})).json()
        players.append(p)

    async with websockets.connect(ws_url, origin=TEST_ORIGIN) as host_ws:
        await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
        await _recv_until_type(host_ws, "state_sync")

        player_sockets = []
        try:
            for p in players:
                ws = await websockets.connect(ws_url, origin=TEST_ORIGIN)
                player_sockets.append(ws)
                await ws.send(json.dumps({"type": "auth", "token": p["player_token"]}))
                assert json.loads(await ws.recv())["type"] == "auth_ok"
                await _recv_until_type(ws, "state_sync")

            expected_totals = {p["player_id"]: 0 for p in players}

            for q_idx in range(2):
                if q_idx == 0:
                    await host_ws.send(json.dumps({"type": "start_game"}))
                else:
                    await host_ws.send(json.dumps({"type": "next_question"}))

                await _recv_until_type(host_ws, "question")
                await asyncio.gather(
                    *(_recv_until_type(ws, "question") for ws in player_sockets)
                )

                async def _send_and_ack(ws, opt_idx: int) -> dict:
                    await ws.send(
                        json.dumps(
                            {
                                "type": "submit_answer",
                                "question_index": q_idx,
                                "option_index": opt_idx,
                            }
                        )
                    )
                    return await _recv_until_type(ws, "answer_ack")

                acks = await asyncio.gather(
                    *(
                        _send_and_ack(ws, 1 if idx % 3 != 0 else 0)
                        for idx, ws in enumerate(player_sockets)
                    )
                )
                assert all(a == {"type": "answer_ack", "accepted": True} for a in acks)

                qc = await _recv_until_type(host_ws, "question_closed")
                lb = await _recv_until_type(host_ws, "leaderboard")
                assert qc["reason"] == "all_answered"

                for res in qc["player_results"]:
                    expected_totals[res["player_id"]] += res["points_awarded"]

                for entry in lb["entries"]:
                    assert entry["score"] == expected_totals[entry["player_id"]]
        finally:
            await asyncio.gather(*(ws.close() for ws in player_sockets), return_exceptions=True)


async def test_6_players_simultaneous_answers_leaderboard_equals_sum_of_accepted_points(
    live_server: dict,
) -> None:
    await _run_simultaneous_players_game(live_server, num_players=6)


async def test_20_players_simultaneous_answers_leaderboard_equals_sum_of_accepted_points(
    live_server: dict,
) -> None:
    await _run_simultaneous_players_game(live_server, num_players=20)


async def test_5_concurrent_rooms_run_without_cross_talk(live_server: dict) -> None:
    http = live_server["http"]
    ws_base = live_server["ws_base_url"]

    async def _play_isolated_room(room_idx: int) -> None:
        # Give each room distinct question text & correct option index to detect any cross-talk
        quiz = {
            "title": f"Room {room_idx}",
            "questions": [
                {
                    "text": f"Room-{room_idx}-Unique-Question",
                    "options": ["Opt0", "Opt1", "Opt2", "Opt3"],
                    "correct_index": room_idx % 4,
                    "time_limit_sec": 20,
                }
            ],
        }
        room = (await http.post("/api/rooms", json=quiz)).json()
        code = room["code"]
        ws_url = f"{ws_base}/ws/rooms/{code}"
        p1 = (
            await http.post(f"/api/rooms/{code}/join", json={"nickname": f"R{room_idx}P1"})
        ).json()
        p2 = (
            await http.post(f"/api/rooms/{code}/join", json={"nickname": f"R{room_idx}P2"})
        ).json()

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
            q = await _recv_until_type(ws1, "question")
            assert q["text"] == f"Room-{room_idx}-Unique-Question"
            await _recv_until_type(ws2, "question")

            await ws1.send(
                json.dumps(
                    {
                        "type": "submit_answer",
                        "question_index": 0,
                        "option_index": room_idx % 4,
                    }
                )
            )
            await ws2.send(
                json.dumps(
                    {
                        "type": "submit_answer",
                        "question_index": 0,
                        "option_index": (room_idx + 1) % 4,
                    }
                )
            )
            qc = await _recv_until_type(host_ws, "question_closed")
            assert qc["correct_index"] == room_idx % 4
            lb = await _recv_until_type(host_ws, "leaderboard")
            nicknames = {e["nickname"] for e in lb["entries"]}
            assert nicknames == {f"R{room_idx}P1", f"R{room_idx}P2"}

    await asyncio.gather(*(_play_isolated_room(i) for i in range(5)))
