"""In-process WebSocket room coordinator (Step 1: single-worker architecture)."""

import asyncio
from dataclasses import dataclass, field
import logging
import time
from typing import Literal

from fastapi import WebSocket

from app.core.errors import AppError
from app.models.room import RoomState
from app.models.ws_messages import (
    AnswerAckMessage,
    ErrorDetail,
    ErrorMessage,
    GameFinishedMessage,
    LeaderboardMessage,
    LobbyUpdateMessage,
    QuestionClosedMessage,
)
from app.services.room_service import AuthenticatedPrincipal, OpenedQuestion, RoomService

logger = logging.getLogger(__name__)


class SlidingWindowRateLimiter:
    """In-memory per-connection sliding-window rate limiter."""

    def __init__(self, max_messages: int, window_seconds: float) -> None:
        self.max_messages = max_messages
        self.window_seconds = window_seconds
        self._timestamps: list[float] = []

    def allow(self) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        self._timestamps = [ts for ts in self._timestamps if ts > cutoff]
        if len(self._timestamps) >= self.max_messages:
            return False
        self._timestamps.append(now)
        return True


@dataclass(eq=False)
class ConnectedClient:
    """Active authenticated WebSocket connection in a room."""

    websocket: WebSocket
    principal: AuthenticatedPrincipal
    rate_limiter: SlidingWindowRateLimiter
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class GameCoordinator:
    """Coordinates live WebSocket rooms, broadcasts, and question deadline timers.

    Step 1 supports a single Uvicorn worker because active WebSocket registries and
    deadline timers reside in process memory.
    """

    def __init__(self, room_service: RoomService, send_timeout_seconds: float) -> None:
        self.room_service = room_service
        self.send_timeout_seconds = send_timeout_seconds
        self._rooms: dict[str, set[ConnectedClient]] = {}
        self._timers: dict[str, asyncio.Task[None]] = {}
        self._lock = asyncio.Lock()

    def register_connection(self, client: ConnectedClient) -> None:
        code = client.principal.room_code
        self._rooms.setdefault(code, set()).add(client)

    async def unregister_connection(self, client: ConnectedClient) -> None:
        code = client.principal.room_code
        conns = self._rooms.get(code)
        if conns is not None:
            conns.discard(client)
            if not conns:
                self._rooms.pop(code, None)

        # If a player disconnected mid-question, remaining connected players may all have answered
        if client.principal.role == "player":
            await self._maybe_auto_close_if_all_answered(code)

    def get_connected_player_ids(self, code: str) -> set[str]:
        conns = self._rooms.get(code, set())
        return {
            c.principal.player_id
            for c in conns
            if c.principal.role == "player" and c.principal.player_id is not None
        }

    async def broadcast_lobby_update(self, code: str) -> None:
        players = await self.room_service.get_lobby_players(code)
        msg = LobbyUpdateMessage(player_count=len(players), players=players)
        await self._broadcast(code, msg.model_dump_json())

    async def handle_start_game(self, client: ConnectedClient) -> None:
        self._require_host(client)
        code = client.principal.room_code
        opened = await self.room_service.start_game(code)
        await self._on_question_opened(code, opened)

    async def handle_next_question(self, client: ConnectedClient) -> None:
        self._require_host(client)
        code = client.principal.room_code
        opened = await self.room_service.next_question(code)
        if opened is None:
            self._cancel_timer(code)
            leaderboard = await self.room_service.get_leaderboard(code)
            finished = GameFinishedMessage(reason="completed", leaderboard=leaderboard)
            await self._broadcast(code, finished.model_dump_json())
            return
        await self._on_question_opened(code, opened)

    async def handle_close_question(self, client: ConnectedClient) -> None:
        self._require_host(client)
        code = client.principal.room_code
        meta_q = await self.room_service.valkey.hget(
            self.room_service.keys.room_meta(code), "current_q"
        )
        status = await self.room_service.get_room_status(code)
        if status != RoomState.QUESTION_OPEN or meta_q is None:
            raise AppError(
                "INVALID_STATE",
                "Action is not valid in the current room state.",
                409,
            )
        await self.close_question(code, expected_q_idx=int(meta_q), reason="host_closed")

    async def handle_end_game(self, client: ConnectedClient) -> None:
        self._require_host(client)
        code = client.principal.room_code
        self._cancel_timer(code)
        leaderboard = await self.room_service.end_game(code)
        finished = GameFinishedMessage(reason="host_ended", leaderboard=leaderboard)
        await self._broadcast(code, finished.model_dump_json())

    async def handle_submit_answer(
        self, client: ConnectedClient, question_index: int, option_index: int
    ) -> None:
        if client.principal.role != "player" or client.principal.player_id is None:
            raise AppError("FORBIDDEN", "Only players may submit answers.", 403)

        code = client.principal.room_code
        await self.room_service.submit_answer(
            code=code,
            player_id=client.principal.player_id,
            question_index=question_index,
            option_index=option_index,
        )
        ack = AnswerAckMessage(accepted=True)
        await self.send_json_text(client, ack.model_dump_json())

        await self._maybe_auto_close_if_all_answered(code, expected_q_idx=question_index)

    async def close_question(
        self,
        code: str,
        expected_q_idx: int,
        reason: Literal["timeout", "all_answered", "host_closed"],
    ) -> bool:
        """Attempt atomic CAS close; only the single CAS winner broadcasts."""
        snapshot = await self.room_service.try_close_question(code, expected_q_idx)
        if snapshot is None:
            return False

        self._cancel_timer(code, skip_current_task=True)
        closed_msg = QuestionClosedMessage(
            question_index=snapshot.question_index,
            reason=reason,
            correct_index=snapshot.correct_index,
            player_results=snapshot.player_results,
        )
        leaderboard_msg = LeaderboardMessage(entries=snapshot.leaderboard)
        await self._broadcast(code, closed_msg.model_dump_json())
        await self._broadcast(code, leaderboard_msg.model_dump_json())
        return True

    async def shutdown(self) -> None:
        """Cancel all active question timers on server shutdown."""
        for task in list(self._timers.values()):
            task.cancel()
        self._timers.clear()

    async def send_error(self, client: ConnectedClient, code: str, message: str) -> None:
        payload = ErrorMessage(error=ErrorDetail(code=code, message=message)).model_dump_json()
        await self.send_json_text(client, payload)

    async def send_json_text(self, client: ConnectedClient, payload: str) -> bool:
        """Send payload with per-socket timeout; drop stuck/disconnected clients."""
        try:
            async with client.send_lock:
                await asyncio.wait_for(
                    client.websocket.send_text(payload),
                    timeout=self.send_timeout_seconds,
                )
            return True
        except Exception:
            await self._drop_client(client)
            return False

    async def _on_question_opened(self, code: str, opened: OpenedQuestion) -> None:
        self._schedule_timer(code, opened.question_index, opened.opened_at_ms, opened.deadline_ms)
        await self._broadcast(code, opened.message.model_dump_json())

    def _schedule_timer(
        self, code: str, q_idx: int, opened_at_ms: int, deadline_ms: int
    ) -> None:
        self._cancel_timer(code)
        delay_sec = max(0.0, (deadline_ms - opened_at_ms) / 1000.0)

        async def _timeout_task() -> None:
            try:
                await asyncio.sleep(delay_sec)
                await self.close_question(code, expected_q_idx=q_idx, reason="timeout")
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("Question timer failed for room %s q=%s", code, q_idx)

        self._timers[code] = asyncio.create_task(_timeout_task())

    def _cancel_timer(self, code: str, skip_current_task: bool = False) -> None:
        task = self._timers.get(code)
        if task is None:
            return
        if skip_current_task and task is asyncio.current_task():
            self._timers.pop(code, None)
            return
        self._timers.pop(code, None)
        if not task.done():
            task.cancel()

    async def _maybe_auto_close_if_all_answered(
        self, code: str, expected_q_idx: int | None = None
    ) -> None:
        meta = await self.room_service.valkey.hgetall(
            self.room_service.keys.room_meta(code)
        )
        if not meta or meta.get("status") != RoomState.QUESTION_OPEN.value:
            return
        current_q = int(meta["current_q"])
        if expected_q_idx is not None and current_q != expected_q_idx:
            return

        connected_pids = self.get_connected_player_ids(code)
        if not connected_pids:
            return

        answered_pids = await self.room_service.get_answered_player_ids(code, current_q)
        if connected_pids.issubset(answered_pids):
            await self.close_question(
                code, expected_q_idx=current_q, reason="all_answered"
            )

    async def _broadcast(self, code: str, payload: str) -> None:
        targets = list(self._rooms.get(code, ()))
        if not targets:
            return
        await asyncio.gather(
            *(self.send_json_text(client, payload) for client in targets),
            return_exceptions=True,
        )

    async def _drop_client(self, client: ConnectedClient) -> None:
        conns = self._rooms.get(client.principal.room_code)
        if conns is not None:
            conns.discard(client)
            if not conns:
                self._rooms.pop(client.principal.room_code, None)
        try:
            await asyncio.wait_for(client.websocket.close(code=1001), timeout=0.5)
        except Exception:
            pass

    @staticmethod
    def _require_host(client: ConnectedClient) -> None:
        if client.principal.role != "host":
            raise AppError("FORBIDDEN", "Only the host can perform this action.", 403)
