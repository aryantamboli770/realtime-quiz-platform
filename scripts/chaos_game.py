"""Chaos resilience smoke script against a running Quiz Platform server.

Exercises player and host disconnects and reconnects mid-question and during reveal.

Usage:
    backend/.venv/bin/python scripts/chaos_game.py --base-url http://127.0.0.1:8000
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


async def run_chaos(base_url: str, origin: str) -> None:
    quiz = {
        "title": "Chaos Resilience Quiz",
        "questions": [
            {
                "text": "Q1: What is 10 + 5?",
                "options": ["12", "15", "18"],
                "correct_index": 1,
                "time_limit_sec": 20,
            },
            {
                "text": "Q2: Which protocol provides full-duplex frames?",
                "options": ["HTTP/1.0", "WebSocket", "DNS"],
                "correct_index": 1,
                "time_limit_sec": 20,
            },
        ],
    }

    async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=10.0) as http:
        room = (await http.post("/api/rooms", json=quiz)).json()
        code = room["code"]
        print(f"[http] Created room {code}")
        p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})).json()
        p2 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Bob"})).json()
        p3 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Charlie"})).json()

    ws_url = _to_ws_url(base_url, code)
    host_ws = await websockets.connect(ws_url, origin=origin)
    p1_ws = await websockets.connect(ws_url, origin=origin)
    p2_ws = await websockets.connect(ws_url, origin=origin)
    p3_ws = await websockets.connect(ws_url, origin=origin)

    try:
        await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
        await _recv_until(host_ws, "state_sync", "host")
        for ws, p in ((p1_ws, p1), (p2_ws, p2), (p3_ws, p3)):
            await ws.send(json.dumps({"type": "auth", "token": p["player_token"]}))
            await _recv_until(ws, "state_sync", f"player:{p['nickname']}")

        # Start Q0
        await host_ws.send(json.dumps({"type": "start_game"}))
        await _recv_until(host_ws, "question", "host")
        await _recv_until(p1_ws, "question", "player:Alice")
        await _recv_until(p2_ws, "question", "player:Bob")
        await _recv_until(p3_ws, "question", "player:Charlie")

        # Alice answers, then drops and reconnects mid-question
        await p1_ws.send(json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 1}))
        await _recv_until(p1_ws, "answer_ack", "player:Alice")
        await p1_ws.close()
        print("[chaos] Disconnected Alice mid-question after answering")

        # Host drops and reconnects mid-question
        await host_ws.close()
        print("[chaos] Disconnected host mid-question")

        await asyncio.sleep(0.15)
        host_ws = await websockets.connect(ws_url, origin=origin)
        await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
        host_sync = await _recv_until(host_ws, "state_sync", "host:reconnect")
        assert host_sync["status"] == "QUESTION_OPEN"
        assert host_sync["correct_index"] is None

        p1_ws = await websockets.connect(ws_url, origin=origin)
        await p1_ws.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
        p1_sync = await _recv_until(p1_ws, "state_sync", "player:Alice:reconnect")
        assert p1_sync["has_answered"] is True
        assert p1_sync["correct_index"] is None

        # Bob answers wrong, Charlie drops during Q0 (never blocks all_answered!)
        await p2_ws.send(json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 0}))
        await _recv_until(p2_ws, "answer_ack", "player:Bob")
        await p3_ws.close()
        print("[chaos] Disconnected Charlie without answering -> Q0 should auto-close")

        await _recv_until(host_ws, "leaderboard", "host")
        await _recv_until(p1_ws, "leaderboard", "player:Alice")
        await _recv_until(p2_ws, "leaderboard", "player:Bob")

        # Charlie reconnects during QUESTION_CLOSED reveal
        p3_ws = await websockets.connect(ws_url, origin=origin)
        await p3_ws.send(json.dumps({"type": "auth", "token": p3["player_token"]}))
        p3_sync = await _recv_until(p3_ws, "state_sync", "player:Charlie:reveal_reconnect")
        assert p3_sync["status"] == "QUESTION_CLOSED"
        assert p3_sync["correct_index"] == 1

        # Play Q1 normally and finish
        await host_ws.send(json.dumps({"type": "next_question"}))
        for ws, label in (
            (host_ws, "host"),
            (p1_ws, "player:Alice"),
            (p2_ws, "player:Bob"),
            (p3_ws, "player:Charlie"),
        ):
            await _recv_until(ws, "question", label)

        await p3_ws.send(json.dumps({"type": "submit_answer", "question_index": 1, "option_index": 1}))
        await p1_ws.send(json.dumps({"type": "submit_answer", "question_index": 1, "option_index": 1}))
        await p2_ws.send(json.dumps({"type": "submit_answer", "question_index": 1, "option_index": 1}))
        for ws, label in (
            (host_ws, "host"),
            (p1_ws, "player:Alice"),
            (p2_ws, "player:Bob"),
            (p3_ws, "player:Charlie"),
        ):
            await _recv_until(ws, "leaderboard", label)

        await host_ws.send(json.dumps({"type": "next_question"}))
        finished = await _recv_until(host_ws, "game_finished", "host")
        print("\nFinal Leaderboard after chaos:")
        for entry in finished["leaderboard"]:
            print(
                f"  #{entry['rank']} {entry['nickname']}: "
                f"{entry['score']} pts ({entry['total_time_ms']} ms)"
            )
    finally:
        await asyncio.gather(
            host_ws.close(),
            p1_ws.close(),
            p2_ws.close(),
            p3_ws.close(),
            return_exceptions=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Chaos disconnect/reconnect game test.")
    parser.add_argument(
        "--base-url",
        default=os.environ.get("QUIZ_BASE_URL", "http://127.0.0.1:8000"),
    )
    parser.add_argument(
        "--origin",
        default=os.environ.get("QUIZ_ORIGIN", "http://localhost:3000"),
    )
    args = parser.parse_args()
    asyncio.run(run_chaos(args.base_url, args.origin))


if __name__ == "__main__":
    main()
