"""End-to-end smoke script against a running Quiz Platform server.

Usage:
    backend/.venv/bin/python scripts/smoke_game.py --base-url http://127.0.0.1:8000
"""

import argparse
import asyncio
import json
import os
from urllib.parse import urlparse

import httpx
import websockets


def _to_ws_url(base_url: str, room_code: str) -> str:
    parsed = urlparse(base_url.rstrip("/"))
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return f"{scheme}://{parsed.netloc}/ws/rooms/{room_code}"


async def _recv_until(ws, expected_type: str, label: str, timeout: float = 10.0) -> dict:
    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
        msg = json.loads(raw)
        msg_type = msg.get("type", "<unknown>")
        print(f"[{label}] <- {msg_type}")
        if msg_type == expected_type:
            return msg
        if msg_type == "error":
            raise RuntimeError(f"[{label}] server error: {msg['error']}")


async def run_smoke(base_url: str, origin: str) -> None:
    quiz_payload = {
        "title": "Smoke Test Quiz",
        "questions": [
            {
                "text": "What is the capital of France?",
                "options": ["Berlin", "Paris", "Madrid", "Rome"],
                "correct_index": 1,
                "time_limit_sec": 15,
            },
            {
                "text": "Which data structure uses LIFO ordering?",
                "options": ["Queue", "Stack", "Heap"],
                "correct_index": 1,
                "time_limit_sec": 15,
            },
            {
                "text": "What is 6 * 7?",
                "options": ["36", "40", "42", "48"],
                "correct_index": 2,
                "time_limit_sec": 15,
            },
        ],
    }

    async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=10.0) as http:
        health = await http.get("/api/health")
        health.raise_for_status()
        print(f"[http] GET /api/health -> {health.json()}")

        create_resp = await http.post("/api/rooms", json=quiz_payload)
        create_resp.raise_for_status()
        room = create_resp.json()
        code = room["code"]
        print(f"[http] POST /api/rooms -> code={code}, status={room['status']}")

        players = []
        for nickname in ("Alice", "Bob", "Charlie"):
            join_resp = await http.post(
                f"/api/rooms/{code}/join", json={"nickname": nickname}
            )
            join_resp.raise_for_status()
            players.append(join_resp.json())
            print(f"[http] POST /api/rooms/{code}/join -> nickname={nickname}")

    ws_url = _to_ws_url(base_url, code)
    async with (
        websockets.connect(ws_url, origin=origin) as host_ws,
        websockets.connect(ws_url, origin=origin) as p1_ws,
        websockets.connect(ws_url, origin=origin) as p2_ws,
        websockets.connect(ws_url, origin=origin) as p3_ws,
    ):
        player_sockets = [p1_ws, p2_ws, p3_ws]
        await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
        await _recv_until(host_ws, "lobby_update", "host")

        for idx, (ws, p) in enumerate(zip(player_sockets, players), start=1):
            await ws.send(json.dumps({"type": "auth", "token": p["player_token"]}))
            await _recv_until(ws, "lobby_update", f"player:{p['nickname']}")

        # Question 0: all 3 answer at staggered times (Alice fast, Bob medium, Charlie slow)
        await host_ws.send(json.dumps({"type": "start_game"}))
        await _recv_until(host_ws, "question", "host")
        await asyncio.gather(
            *(
                _recv_until(ws, "question", f"player:{p['nickname']}")
                for ws, p in zip(player_sockets, players)
            )
        )

        await p1_ws.send(json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 1}))
        await _recv_until(p1_ws, "answer_ack", "player:Alice")
        await asyncio.sleep(0.15)
        await p2_ws.send(json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 1}))
        await _recv_until(p2_ws, "answer_ack", "player:Bob")
        await asyncio.sleep(0.15)
        await p3_ws.send(json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 1}))
        await _recv_until(p3_ws, "answer_ack", "player:Charlie")

        await _recv_until(host_ws, "leaderboard", "host")
        await asyncio.gather(
            *(
                _recv_until(ws, "leaderboard", f"player:{p['nickname']}")
                for ws, p in zip(player_sockets, players)
            )
        )

        # Question 1: Alice answers right, Bob answers wrong, Charlie skips -> host closes
        await host_ws.send(json.dumps({"type": "next_question"}))
        await _recv_until(host_ws, "question", "host")
        await asyncio.gather(
            *(
                _recv_until(ws, "question", f"player:{p['nickname']}")
                for ws, p in zip(player_sockets, players)
            )
        )

        await p1_ws.send(json.dumps({"type": "submit_answer", "question_index": 1, "option_index": 1}))
        await _recv_until(p1_ws, "answer_ack", "player:Alice")
        await asyncio.sleep(0.1)
        await p2_ws.send(json.dumps({"type": "submit_answer", "question_index": 1, "option_index": 0}))
        await _recv_until(p2_ws, "answer_ack", "player:Bob")
        await asyncio.sleep(0.1)
        await host_ws.send(json.dumps({"type": "close_question"}))

        await _recv_until(host_ws, "leaderboard", "host")
        await asyncio.gather(
            *(
                _recv_until(ws, "leaderboard", f"player:{p['nickname']}")
                for ws, p in zip(player_sockets, players)
            )
        )

        # Question 2: Bob answers fastest, Alice second, Charlie wrong
        await host_ws.send(json.dumps({"type": "next_question"}))
        await _recv_until(host_ws, "question", "host")
        await asyncio.gather(
            *(
                _recv_until(ws, "question", f"player:{p['nickname']}")
                for ws, p in zip(player_sockets, players)
            )
        )

        await p2_ws.send(json.dumps({"type": "submit_answer", "question_index": 2, "option_index": 2}))
        await _recv_until(p2_ws, "answer_ack", "player:Bob")
        await asyncio.sleep(0.15)
        await p1_ws.send(json.dumps({"type": "submit_answer", "question_index": 2, "option_index": 2}))
        await _recv_until(p1_ws, "answer_ack", "player:Alice")
        await asyncio.sleep(0.1)
        await p3_ws.send(json.dumps({"type": "submit_answer", "question_index": 2, "option_index": 0}))
        await _recv_until(p3_ws, "answer_ack", "player:Charlie")

        await _recv_until(host_ws, "leaderboard", "host")
        await asyncio.gather(
            *(
                _recv_until(ws, "leaderboard", f"player:{p['nickname']}")
                for ws, p in zip(player_sockets, players)
            )
        )

        # Finalize game
        await host_ws.send(json.dumps({"type": "next_question"}))
        finished = await _recv_until(host_ws, "game_finished", "host")
        await asyncio.gather(
            *(
                _recv_until(ws, "game_finished", f"player:{p['nickname']}")
                for ws, p in zip(player_sockets, players)
            )
        )

    print("\nFinal Leaderboard:")
    for entry in finished["leaderboard"]:
        print(
            f"  #{entry['rank']} {entry['nickname']}: "
            f"{entry['score']} pts ({entry['total_time_ms']} ms)"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Play a 3-player smoke game.")
    parser.add_argument(
        "--base-url",
        default=os.environ.get("QUIZ_BASE_URL", "http://127.0.0.1:8000"),
        help="Running server base URL (or set QUIZ_BASE_URL)",
    )
    parser.add_argument(
        "--origin",
        default=os.environ.get("QUIZ_ORIGIN", "http://localhost:3000"),
        help="Origin header sent on WebSocket connect (or set QUIZ_ORIGIN)",
    )
    args = parser.parse_args()
    asyncio.run(run_smoke(args.base_url, args.origin))


if __name__ == "__main__":
    main()
