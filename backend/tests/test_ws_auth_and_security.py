"""Tests for WebSocket Origin checks, auth handshake, cross-room isolation, and malformed frames."""

import asyncio
import json

import pytest
import websockets
from websockets.exceptions import ConnectionClosed, InvalidStatus

from tests.conftest import TEST_ORIGIN


async def _create_room_with_player(http) -> tuple[dict, dict]:
    quiz = {
        "title": "Security Quiz",
        "questions": [
            {
                "text": "2 + 2?",
                "options": ["3", "4"],
                "correct_index": 1,
                "time_limit_sec": 15,
            }
        ],
    }
    room = (await http.post("/api/rooms", json=quiz)).json()
    player = (
        await http.post(f"/api/rooms/{room['code']}/join", json={"nickname": "Alice"})
    ).json()
    return room, player


async def test_origin_enforcement_and_allow_missing_origin(server_factory) -> None:
    async with server_factory(ALLOW_MISSING_ORIGIN=False) as ctx:
        room, _ = await _create_room_with_player(ctx["http"])
        ws_url = f"{ctx['ws_base_url']}/ws/rooms/{room['code']}"

        # Missing Origin rejected
        with pytest.raises((InvalidStatus, ConnectionClosed)):
            async with websockets.connect(ws_url):
                pass

        # Disallowed Origin rejected
        with pytest.raises((InvalidStatus, ConnectionClosed)):
            async with websockets.connect(ws_url, origin="https://evil.example.com"):
                pass

        # Allowed Origin accepted
        async with websockets.connect(ws_url, origin=TEST_ORIGIN) as ws:
            await ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
            msg = json.loads(await ws.recv())
            assert msg["type"] == "auth_ok"

    # When ALLOW_MISSING_ORIGIN=True, missing Origin is permitted
    async with server_factory(ALLOW_MISSING_ORIGIN=True) as ctx:
        room, _ = await _create_room_with_player(ctx["http"])
        ws_url = f"{ctx['ws_base_url']}/ws/rooms/{room['code']}"
        async with websockets.connect(ws_url) as ws:
            await ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
            msg = json.loads(await ws.recv())
            assert msg["type"] == "auth_ok"


async def test_ws_auth_timeout_wrong_token_and_cross_room_token(server_factory) -> None:
    async with server_factory(WS_AUTH_TIMEOUT_SECONDS=0.3) as ctx:
        http = ctx["http"]
        ws_base = ctx["ws_base_url"]
        room_a, player_a = await _create_room_with_player(http)
        room_b, _ = await _create_room_with_player(http)

        # 1. Missing auth within timeout -> AUTH_TIMEOUT + close 4001
        async with websockets.connect(
            f"{ws_base}/ws/rooms/{room_a['code']}", origin=TEST_ORIGIN
        ) as ws:
            err = json.loads(await ws.recv())
            assert err["type"] == "error"
            assert err["error"]["code"] == "AUTH_TIMEOUT"
            with pytest.raises(ConnectionClosed) as exc_info:
                await ws.recv()
            assert exc_info.value.rcvd is not None
            assert exc_info.value.rcvd.code == 4001

        # 2. Malformed auth JSON -> MALFORMED_MESSAGE + close 4001
        async with websockets.connect(
            f"{ws_base}/ws/rooms/{room_a['code']}", origin=TEST_ORIGIN
        ) as ws:
            await ws.send("{bad json")
            err = json.loads(await ws.recv())
            assert err["type"] == "error"
            assert err["error"]["code"] == "MALFORMED_MESSAGE"
            with pytest.raises(ConnectionClosed) as exc_info:
                await ws.recv()
            assert exc_info.value.rcvd is not None
            assert exc_info.value.rcvd.code == 4001

        # 3. First message not auth -> AUTH_REQUIRED + close 4001
        async with websockets.connect(
            f"{ws_base}/ws/rooms/{room_a['code']}", origin=TEST_ORIGIN
        ) as ws:
            await ws.send(json.dumps({"type": "start_game"}))
            err = json.loads(await ws.recv())
            assert err["type"] == "error"
            assert err["error"]["code"] == "AUTH_REQUIRED"
            with pytest.raises(ConnectionClosed) as exc_info:
                await ws.recv()
            assert exc_info.value.rcvd is not None
            assert exc_info.value.rcvd.code == 4001

        # 4. Wrong token -> UNAUTHORIZED + close 4001
        async with websockets.connect(
            f"{ws_base}/ws/rooms/{room_a['code']}", origin=TEST_ORIGIN
        ) as ws:
            await ws.send(json.dumps({"type": "auth", "token": "wrong-token"}))
            err = json.loads(await ws.recv())
            assert err["type"] == "error"
            assert err["error"]["code"] == "UNAUTHORIZED"
            with pytest.raises(ConnectionClosed) as exc_info:
                await ws.recv()
            assert exc_info.value.rcvd is not None
            assert exc_info.value.rcvd.code == 4001

        # 5. Cross-room token (Room A token used on Room B) -> UNAUTHORIZED + close 4001
        for token in (room_a["host_token"], player_a["player_token"]):
            async with websockets.connect(
                f"{ws_base}/ws/rooms/{room_b['code']}", origin=TEST_ORIGIN
            ) as ws:
                await ws.send(json.dumps({"type": "auth", "token": token}))
                err = json.loads(await ws.recv())
                assert err["type"] == "error"
                assert err["error"]["code"] == "UNAUTHORIZED"
                with pytest.raises(ConnectionClosed) as exc_info:
                    await ws.recv()
                assert exc_info.value.rcvd is not None
                assert exc_info.value.rcvd.code == 4001


async def test_player_cannot_run_host_actions_and_malformed_messages_handled(
    server_factory,
) -> None:
    async with server_factory(
        WS_MAX_MESSAGE_BYTES=512,
        WS_RATE_LIMIT_MAX_MESSAGES=12,
        WS_RATE_LIMIT_WINDOW_SECONDS=5.0,
    ) as ctx:
        http = ctx["http"]
        ws_base = ctx["ws_base_url"]
        room, player = await _create_room_with_player(http)
        ws_url = f"{ws_base}/ws/rooms/{room['code']}"

        async with websockets.connect(ws_url, origin=TEST_ORIGIN) as player_ws:
            await player_ws.send(json.dumps({"type": "auth", "token": player["player_token"]}))
            assert json.loads(await player_ws.recv())["type"] == "auth_ok"
            assert json.loads(await player_ws.recv())["type"] == "lobby_update"
            assert json.loads(await player_ws.recv())["type"] == "state_sync"

            # Player attempting host actions -> FORBIDDEN
            for host_action in ("start_game", "next_question", "close_question", "end_game"):
                await player_ws.send(json.dumps({"type": host_action}))
                resp = json.loads(await player_ws.recv())
                assert resp["type"] == "error"
                assert resp["error"]["code"] == "FORBIDDEN"

            # Malformed JSON -> MALFORMED_MESSAGE, connection stays alive
            await player_ws.send("{not valid json")
            resp = json.loads(await player_ws.recv())
            assert resp["error"]["code"] == "MALFORMED_MESSAGE"

            # Unknown message type -> UNKNOWN_MESSAGE_TYPE
            await player_ws.send(json.dumps({"type": "hack_leaderboard"}))
            resp = json.loads(await player_ws.recv())
            assert resp["error"]["code"] == "UNKNOWN_MESSAGE_TYPE"

            # Oversized message -> MESSAGE_TOO_LARGE
            await player_ws.send(json.dumps({"type": "submit_answer", "pad": "x" * 600}))
            resp = json.loads(await player_ws.recv())
            assert resp["error"]["code"] == "MESSAGE_TOO_LARGE"

            # Binary frame -> MALFORMED_MESSAGE
            await player_ws.send(b"\x00\x01\x02")
            resp = json.loads(await player_ws.recv())
            assert resp["error"]["code"] == "MALFORMED_MESSAGE"

            # Connection still alive after errors: valid error from invalid state works
            await player_ws.send(
                json.dumps({"type": "submit_answer", "question_index": 0, "option_index": 1})
            )
            resp = json.loads(await player_ws.recv())
            assert resp["error"]["code"] == "INVALID_STATE"

            # Trigger per-socket rate limit
            got_rate_limited = False
            for _ in range(10):
                await player_ws.send(json.dumps({"type": "unknown_spam"}))
                msg = json.loads(await player_ws.recv())
                if msg.get("error", {}).get("code") == "RATE_LIMITED":
                    got_rate_limited = True
                    break
            assert got_rate_limited


async def test_slow_client_does_not_block_other_clients(server_factory) -> None:
    async with server_factory(WS_SEND_TIMEOUT_SECONDS=0.25) as ctx:
        http = ctx["http"]
        ws_base = ctx["ws_base_url"]
        room, player = await _create_room_with_player(http)
        coordinator = ctx["app"].state.coordinator

        async with websockets.connect(
            f"{ws_base}/ws/rooms/{room['code']}", origin=TEST_ORIGIN
        ) as host_ws:
            await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
            assert json.loads(await host_ws.recv())["type"] == "auth_ok"
            assert json.loads(await host_ws.recv())["type"] == "lobby_update"
            assert json.loads(await host_ws.recv())["type"] == "state_sync"

            send_started = asyncio.Event()
            closed_event = asyncio.Event()
            closed_codes: list[int] = []

            # Inject a stuck client whose send_text hangs until cancelled by send timeout
            class StuckWebSocket:
                async def send_text(self, _payload: str) -> None:
                    send_started.set()
                    await asyncio.Future()

                async def close(self, code: int = 1000) -> None:
                    closed_codes.append(code)
                    closed_event.set()

            from app.services.game_coordinator import ConnectedClient, SlidingWindowRateLimiter
            from app.services.room_service import AuthenticatedPrincipal

            stuck_client = ConnectedClient(
                websocket=StuckWebSocket(),  # type: ignore[arg-type]
                principal=AuthenticatedPrincipal(
                    room_code=room["code"],
                    role="player",
                    player_id=player["player_id"],
                    nickname=player["nickname"],
                ),
                rate_limiter=SlidingWindowRateLimiter(10, 5.0),
            )
            await coordinator.register_connection(stuck_client)

            await host_ws.send(json.dumps({"type": "start_game"}))
            # Verify stuck client entered send_text and host received question WHILE stuck client was still blocked
            await asyncio.wait_for(send_started.wait(), timeout=2.0)
            q_msg = await asyncio.wait_for(host_ws.recv(), timeout=2.0)
            assert json.loads(q_msg)["type"] == "question"
            assert not closed_event.is_set()

            # Once send timeout elapses, stuck client is closed with 1001 and dropped from registry
            await asyncio.wait_for(closed_event.wait(), timeout=2.0)
            assert closed_codes == [1001]
            assert stuck_client not in coordinator._rooms.get(room["code"], set())
