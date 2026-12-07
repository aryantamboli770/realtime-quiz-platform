"""Multi-room concurrent load test against a running Quiz Platform server.

Notes:
  - Client load generator and server run on the SAME machine in local benchmarks.
  - Measured latency:
      1) Broadcast delivery latency: time from host sending start_game / next_question
         to each player receiving the corresponding 'question' WebSocket frame.
      2) Answer ack latency: time from player sending 'submit_answer' to receiving
         'answer_ack'.

Usage:
    backend/.venv/bin/python scripts/load_test.py --rooms 5 --players 10 --questions 3
"""

import argparse
import asyncio
import json
import os
import platform
import resource
import subprocess
import sys
import time
from urllib.parse import urlparse

import httpx
import websockets


def _to_ws_url(base_url: str, room_code: str) -> str:
    parsed = urlparse(base_url.rstrip("/"))
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return f"{scheme}://{parsed.netloc}/ws/rooms/{room_code}"


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round((pct / 100.0) * (len(sorted_vals) - 1)))))
    return sorted_vals[idx]


def _get_rss_mb(pid: int) -> float | None:
    try:
        out = subprocess.check_output(
            ["ps", "-o", "rss=", "-p", str(pid)], text=True
        ).strip()
        return round(int(out) / 1024.0, 2) if out else None
    except Exception:
        return None


async def _recv_until(ws, expected_type: str, timeout: float = 15.0) -> dict:
    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
        msg = json.loads(raw)
        if msg.get("type") == expected_type:
            return msg


async def _run_single_room(
    base_url: str,
    origin: str,
    num_players: int,
    num_questions: int,
    broadcast_latencies_ms: list[float],
    ack_latencies_ms: list[float],
    errors: list[str],
) -> None:
    quiz = {
        "title": "Load Test Quiz",
        "questions": [
            {
                "text": f"Load Q{i + 1}",
                "options": ["A", "B", "C", "D"],
                "correct_index": 1,
                "time_limit_sec": 30,
            }
            for i in range(num_questions)
        ],
    }
    try:
        async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=15.0) as http:
            room = (await http.post("/api/rooms", json=quiz)).json()
            if "code" not in room:
                errors.append(f"create_room failed: {room}")
                return
            code = room["code"]
            join_resps = await asyncio.gather(
                *(
                    http.post(f"/api/rooms/{code}/join", json={"nickname": f"P{idx}"})
                    for idx in range(num_players)
                )
            )
            players = []
            for resp in join_resps:
                body = resp.json()
                if resp.status_code != 200:
                    errors.append(f"join failed in {code}: {body}")
                    return
                players.append(body)

        ws_url = _to_ws_url(base_url, code)
        host_ws = await websockets.connect(ws_url, origin=origin)
        player_sockets = await asyncio.gather(
            *(websockets.connect(ws_url, origin=origin) for _ in players)
        )

        try:
            await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
            await _recv_until(host_ws, "state_sync")

            async def _auth_player(ws, p: dict) -> None:
                await ws.send(json.dumps({"type": "auth", "token": p["player_token"]}))
                await _recv_until(ws, "state_sync")

            await asyncio.gather(
                *(_auth_player(ws, p) for ws, p in zip(player_sockets, players))
            )

            for q_idx in range(num_questions):
                action = "start_game" if q_idx == 0 else "next_question"
                t_send = time.perf_counter()
                await host_ws.send(json.dumps({"type": action}))
                await _recv_until(host_ws, "question")

                async def _wait_q(ws) -> None:
                    await _recv_until(ws, "question")
                    broadcast_latencies_ms.append((time.perf_counter() - t_send) * 1000.0)

                await asyncio.gather(*(_wait_q(ws) for ws in player_sockets))

                async def _answer(ws, opt_idx: int) -> None:
                    t0 = time.perf_counter()
                    await ws.send(
                        json.dumps(
                            {
                                "type": "submit_answer",
                                "question_index": q_idx,
                                "option_index": opt_idx,
                            }
                        )
                    )
                    await _recv_until(ws, "answer_ack")
                    ack_latencies_ms.append((time.perf_counter() - t0) * 1000.0)

                await asyncio.gather(
                    *(
                        _answer(ws, 1 if idx % 2 == 0 else 0)
                        for idx, ws in enumerate(player_sockets)
                    )
                )

                await _recv_until(host_ws, "leaderboard")
                await asyncio.gather(
                    *(_recv_until(ws, "leaderboard") for ws in player_sockets)
                )

            await host_ws.send(json.dumps({"type": "next_question"}))
            await _recv_until(host_ws, "game_finished")
            await asyncio.gather(
                *(_recv_until(ws, "game_finished") for ws in player_sockets)
            )
        finally:
            await asyncio.gather(
                host_ws.close(),
                *(ws.close() for ws in player_sockets),
                return_exceptions=True,
            )
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")


async def run_load(
    base_url: str,
    origin: str,
    num_rooms: int,
    num_players: int,
    num_questions: int,
    server_pid: int | None,
) -> None:
    broadcast_latencies_ms: list[float] = []
    ack_latencies_ms: list[float] = []
    errors: list[str] = []

    t_start = time.perf_counter()
    await asyncio.gather(
        *(
            _run_single_room(
                base_url,
                origin,
                num_players,
                num_questions,
                broadcast_latencies_ms,
                ack_latencies_ms,
                errors,
            )
            for _ in range(num_rooms)
        )
    )
    elapsed_s = time.perf_counter() - t_start

    b_sorted = sorted(broadcast_latencies_ms)
    a_sorted = sorted(ack_latencies_ms)
    raw_maxrss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    divisor = (1024 * 1024) if platform.system() == "Darwin" else 1024
    client_rss_mb = round(raw_maxrss / divisor, 2)
    server_rss_mb = _get_rss_mb(server_pid) if server_pid else None

    print("=== Load Test Report ===")
    print(
        f"Machine: {platform.platform()} | Python {platform.python_version()} | "
        f"CPUs: {os.cpu_count()}"
    )
    print("Topology: Client and server share one machine (127.0.0.1)")
    print(
        f"Settings: target={base_url}, rooms={num_rooms}, players_per_room={num_players}, "
        f"total_sockets={num_rooms * (num_players + 1)}, questions={num_questions}"
    )
    print(
        "Latency definitions: "
        "broadcast = host send(start_game/next_question) -> player recv(question); "
        "ack = player send(submit_answer) -> player recv(answer_ack)"
    )
    print(f"Wall time: {elapsed_s:.2f}s | Errors: {len(errors)}")
    if b_sorted:
        print(
            f"Broadcast delivery (n={len(b_sorted)}): "
            f"p50={_percentile(b_sorted, 50):.2f}ms, "
            f"p95={_percentile(b_sorted, 95):.2f}ms, "
            f"p99={_percentile(b_sorted, 99):.2f}ms"
        )
    if a_sorted:
        print(
            f"Answer ack (n={len(a_sorted)}): "
            f"p50={_percentile(a_sorted, 50):.2f}ms, "
            f"p95={_percentile(a_sorted, 95):.2f}ms, "
            f"p99={_percentile(a_sorted, 99):.2f}ms"
        )
    print(
        f"Memory: client_max_rss={client_rss_mb} MB"
        + (f", server_rss={server_rss_mb} MB" if server_rss_mb is not None else "")
    )
    if errors:
        print("Sample errors:", errors[:5])
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run N-room x M-player WS load test.")
    parser.add_argument(
        "--base-url",
        default=os.environ.get("QUIZ_BASE_URL", "http://127.0.0.1:8000"),
    )
    parser.add_argument(
        "--origin",
        default=os.environ.get("QUIZ_ORIGIN", "http://localhost:3000"),
    )
    parser.add_argument("--rooms", type=int, default=5)
    parser.add_argument("--players", type=int, default=10)
    parser.add_argument("--questions", type=int, default=3)
    parser.add_argument("--server-pid", type=int, default=None)
    args = parser.parse_args()
    asyncio.run(
        run_load(
            args.base_url,
            args.origin,
            args.rooms,
            args.players,
            args.questions,
            args.server_pid,
        )
    )


if __name__ == "__main__":
    main()
