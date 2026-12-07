"""WebSocket handler with Origin checks, per-IP caps, reconnect sync, and abuse disconnect."""

import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import extract_client_ip, is_origin_allowed
from app.models.room import RoomState
from app.models.ws_messages import (
    CLIENT_MESSAGE_ADAPTER,
    AuthMessage,
    AuthOkMessage,
    CloseQuestionMessage,
    EndGameMessage,
    ErrorDetail,
    ErrorMessage,
    LobbyUpdateMessage,
    NextQuestionMessage,
    StartGameMessage,
    SubmitAnswerMessage,
)
from app.services.game_coordinator import (
    ConnectedClient,
    GameCoordinator,
    SlidingWindowRateLimiter,
)
from app.services.room_service import RoomService

logger = logging.getLogger(__name__)
router = APIRouter(tags=["websocket"])

_KNOWN_CLIENT_TYPES = frozenset(
    {
        "auth",
        "start_game",
        "next_question",
        "close_question",
        "end_game",
        "submit_answer",
    }
)


async def _send_raw_error(websocket: WebSocket, code: str, message: str) -> None:
    payload = ErrorMessage(error=ErrorDetail(code=code, message=message)).model_dump_json()
    try:
        await asyncio.wait_for(websocket.send_text(payload), timeout=1.0)
    except Exception:
        pass


async def _receive_text_frame(
    websocket: WebSocket, max_bytes: int
) -> tuple[str | None, tuple[str, str] | None]:
    """Receive one WebSocket frame and enforce text + size limits."""
    raw_event = await websocket.receive()
    event_type = raw_event.get("type")
    if event_type == "websocket.disconnect":
        raise WebSocketDisconnect(raw_event.get("code", 1000))

    if raw_event.get("bytes") is not None and raw_event.get("text") is None:
        return None, ("MALFORMED_MESSAGE", "Binary WebSocket frames are not supported.")

    text = raw_event.get("text")
    if text is None:
        return None, ("MALFORMED_MESSAGE", "Empty or unsupported WebSocket frame.")

    if len(text.encode("utf-8")) > max_bytes:
        return None, (
            "MESSAGE_TOO_LARGE",
            f"Message exceeds maximum size of {max_bytes} bytes.",
        )

    return text, None


def _parse_client_message(text: str) -> object:
    """Parse JSON string and validate against the ClientMessage discriminated union."""
    try:
        raw_obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AppError("MALFORMED_MESSAGE", "Message must be valid JSON.", 400) from exc

    if not isinstance(raw_obj, dict):
        raise AppError("MALFORMED_MESSAGE", "Message payload must be a JSON object.", 400)

    msg_type = raw_obj.get("type")
    if not isinstance(msg_type, str) or msg_type not in _KNOWN_CLIENT_TYPES:
        raise AppError(
            "UNKNOWN_MESSAGE_TYPE",
            "Unknown or missing message type.",
            400,
        )

    try:
        return CLIENT_MESSAGE_ADAPTER.validate_python(raw_obj)
    except ValidationError as exc:
        raise AppError(
            "MALFORMED_MESSAGE",
            f"Invalid payload for message type '{msg_type}'.",
            400,
        ) from exc


@router.websocket("/ws/rooms/{code}")
async def room_websocket(websocket: WebSocket, code: str) -> None:
    """Real-time room WebSocket endpoint with Origin check, IP caps, and state sync."""
    settings: Settings = websocket.app.state.settings
    room_service: RoomService = websocket.app.state.room_service
    coordinator: GameCoordinator = websocket.app.state.coordinator

    origin = websocket.headers.get("origin")
    if not is_origin_allowed(
        origin, settings.CORS_ORIGINS, settings.ALLOW_MISSING_ORIGIN
    ):
        await websocket.close(code=1008)
        return

    peer_host = websocket.client.host if websocket.client else None
    client_ip = extract_client_ip(
        headers=websocket.headers,
        peer_host=peer_host,
        trust_proxy_headers=settings.TRUST_PROXY_HEADERS,
        trusted_proxy_cidrs=settings.TRUSTED_PROXY_CIDRS,
    )
    ip_hash = room_service.hash_client_ip(client_ip)
    if not coordinator.try_acquire_ip_slot(ip_hash):
        await websocket.close(code=1008)
        return

    await websocket.accept()
    normalized_code = code.strip().upper()
    client: ConnectedClient | None = None

    try:
        # Step 1: Authenticate within WS_AUTH_TIMEOUT_SECONDS
        try:
            auth_text, frame_err = await asyncio.wait_for(
                _receive_text_frame(websocket, settings.WS_MAX_MESSAGE_BYTES),
                timeout=settings.WS_AUTH_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            await _send_raw_error(
                websocket, "AUTH_TIMEOUT", "Authentication message required within 5 seconds."
            )
            await websocket.close(code=4001)
            return

        if frame_err is not None or auth_text is None:
            err_code, err_msg = frame_err or ("MALFORMED_MESSAGE", "Invalid frame.")
            await _send_raw_error(websocket, err_code, err_msg)
            await websocket.close(code=4001)
            return

        try:
            auth_msg = _parse_client_message(auth_text)
        except AppError as exc:
            await _send_raw_error(websocket, exc.code, exc.message)
            await websocket.close(code=4001)
            return

        if not isinstance(auth_msg, AuthMessage):
            await _send_raw_error(
                websocket, "AUTH_REQUIRED", "First message must be of type 'auth'."
            )
            await websocket.close(code=4001)
            return

        try:
            principal = await room_service.authenticate_token(
                normalized_code, auth_msg.token
            )
        except AppError as exc:
            await _send_raw_error(websocket, exc.code, exc.message)
            close_code = 4004 if exc.code == "ROOM_NOT_FOUND" else 4001
            await websocket.close(code=close_code)
            return
        except RedisError:
            await _send_raw_error(
                websocket, "SERVICE_UNAVAILABLE", "Backing data store is unavailable."
            )
            await websocket.close(code=1013)
            return

        candidate = ConnectedClient(
            websocket=websocket,
            principal=principal,
            rate_limiter=SlidingWindowRateLimiter(
                max_messages=settings.WS_RATE_LIMIT_MAX_MESSAGES,
                window_seconds=settings.WS_RATE_LIMIT_WINDOW_SECONDS,
            ),
        )

        try:
            status, _replaced = await coordinator.register_connection(candidate)
        except AppError as exc:
            await _send_raw_error(websocket, exc.code, exc.message)
            await websocket.close(code=1008)
            return
        except RedisError:
            await _send_raw_error(
                websocket, "SERVICE_UNAVAILABLE", "Backing data store is unavailable."
            )
            await websocket.close(code=1013)
            return

        client = candidate

        # Notify existing room peers before sending handshake frames to this socket
        await coordinator.broadcast_presence_update(normalized_code, status, exclude=client)

        auth_ok = AuthOkMessage(
            role=principal.role,  # type: ignore[arg-type]
            room_code=principal.room_code,
            status=status,
            player_id=principal.player_id,
            nickname=principal.nickname,
        )
        await coordinator.send_json_text(client, auth_ok.model_dump_json())

        # Maintain Step 1 initial frame order (lobby_update / question) followed by full state_sync
        if status == RoomState.LOBBY:
            host_connected, players = await room_service.get_presence(normalized_code)
            lobby_msg = LobbyUpdateMessage(
                player_count=len(players),
                host_connected=host_connected,
                players=players,
            )
            await coordinator.send_json_text(client, lobby_msg.model_dump_json())
        elif status == RoomState.QUESTION_OPEN:
            current_q = await room_service.get_current_question_message_if_open(
                normalized_code
            )
            if current_q is not None:
                await coordinator.send_json_text(client, current_q.model_dump_json())

        state_sync = await room_service.build_state_sync(normalized_code, principal)
        await coordinator.send_json_text(client, state_sync.model_dump_json())

        # Step 2: Authenticated message loop
        while True:
            text, frame_err = await _receive_text_frame(
                websocket, settings.WS_MAX_MESSAGE_BYTES
            )
            if not client.rate_limiter.allow():
                client.rate_limit_violations += 1
                await coordinator.send_error(
                    client,
                    "RATE_LIMITED",
                    "Too many WebSocket messages; slow down.",
                )
                if client.rate_limit_violations >= settings.WS_RATE_LIMIT_MAX_VIOLATIONS:
                    await websocket.close(code=4008, reason="Rate limit exceeded")
                    return
                continue

            if frame_err is not None or text is None:
                err_code, err_msg = frame_err or ("MALFORMED_MESSAGE", "Invalid frame.")
                await coordinator.send_error(client, err_code, err_msg)
                continue

            try:
                msg = _parse_client_message(text)
                if isinstance(msg, AuthMessage):
                    raise AppError(
                        "ALREADY_AUTHENTICATED",
                        "Connection is already authenticated.",
                        400,
                    )
                elif isinstance(msg, StartGameMessage):
                    await coordinator.handle_start_game(client)
                elif isinstance(msg, NextQuestionMessage):
                    await coordinator.handle_next_question(client)
                elif isinstance(msg, CloseQuestionMessage):
                    await coordinator.handle_close_question(client)
                elif isinstance(msg, EndGameMessage):
                    await coordinator.handle_end_game(client)
                elif isinstance(msg, SubmitAnswerMessage):
                    await coordinator.handle_submit_answer(
                        client,
                        question_index=msg.question_index,
                        option_index=msg.option_index,
                    )
            except AppError as exc:
                await coordinator.send_error(client, exc.code, exc.message)
            except Exception:
                logger.exception(
                    "Unhandled WebSocket message error in room %s", normalized_code
                )
                await coordinator.send_error(
                    client,
                    "INTERNAL_ERROR",
                    "An unexpected error occurred while processing the message.",
                )
    except WebSocketDisconnect:
        pass
    finally:
        coordinator.release_ip_slot(ip_hash)
        if client is not None:
            await coordinator.unregister_connection(client)
