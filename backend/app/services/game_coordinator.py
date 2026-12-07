"""In-process WebSocket room coordinator with reconnection, recovery, and cleanup."""

import asyncio
from dataclasses import dataclass, field
import logging
import time
from typing import Literal

from fastapi import WebSocket

from app.core.config import Settings
from app.core.errors import AppError
from app.models.room import RoomState
from app.models.ws_messages import (
    AnswerAckMessage,
    AnswerProgressMessage,
    ErrorDetail,
    ErrorMessage,
    GameFinishedMessage,
    LeaderboardMessage,
    LobbyUpdateMessage,
    PresenceUpdateMessage,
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
    rate_limit_violations: int = 0


def _identity_key(principal: AuthenticatedPrincipal) -> tuple[str, str, str | None]:
    return (principal.room_code, principal.role, principal.player_id)


class GameCoordinator:
    """Coordinates live WebSocket rooms, reconnects, recovery, cleanup, and timers.

    Runs on a single Uvicorn worker because active WebSocket registries and
    deadline timers reside in process memory.
    """

    def __init__(self, room_service: RoomService, settings: Settings) -> None:
        self.room_service = room_service
        self.settings = settings
        self.send_timeout_seconds = settings.WS_SEND_TIMEOUT_SECONDS
        self._rooms: dict[str, set[ConnectedClient]] = {}
        self._by_identity: dict[tuple[str, str, str | None], ConnectedClient] = {}
        self._ip_socket_counts: dict[str, int] = {}
        self._timers: dict[str, asyncio.Task[None]] = {}
        self._host_grace_timers: dict[str, asyncio.Task[None]] = {}
        self._lobby_player_timers: dict[tuple[str, str], asyncio.Task[None]] = {}
        self._cleanup_task: asyncio.Task[None] | None = None
        self._state_lock = asyncio.Lock()

    def try_acquire_ip_slot(self, ip_hash: str) -> bool:
        """Increment per-IP active socket count if below MAX_SOCKETS_PER_IP."""
        current = self._ip_socket_counts.get(ip_hash, 0)
        if current >= self.settings.MAX_SOCKETS_PER_IP:
            return False
        self._ip_socket_counts[ip_hash] = current + 1
        return True

    def release_ip_slot(self, ip_hash: str) -> None:
        """Decrement per-IP active socket count cleanly."""
        current = self._ip_socket_counts.get(ip_hash, 0)
        if current <= 1:
            self._ip_socket_counts.pop(ip_hash, None)
        else:
            self._ip_socket_counts[ip_hash] = current - 1

    async def startup(self) -> None:
        """Recover open rooms from Valkey on startup and launch cleanup loop."""
        recovered = await self.room_service.scan_rooms_for_recovery()
        for room in recovered:
            if room.status == RoomState.QUESTION_OPEN:
                if room.now_ms >= room.deadline_ms:
                    await self.close_question(
                        room.code, expected_q_idx=room.current_question, reason="timeout"
                    )
                else:
                    self._schedule_timer(
                        room.code, room.current_question, room.now_ms, room.deadline_ms
                    )
            self._schedule_host_grace_timer(room.code)

        self._cleanup_task = asyncio.create_task(self._cleanup_loop())

    async def register_connection(
        self, client: ConnectedClient
    ) -> tuple[RoomState, ConnectedClient | None]:
        """Register an authenticated WS connection, replacing any duplicate session."""
        code = client.principal.room_code
        ident = _identity_key(client.principal)
        replaced: ConnectedClient | None = None

        async with self._state_lock:
            room_conns = self._rooms.setdefault(code, set())
            existing = self._by_identity.get(ident)
            if existing is not None and existing is not client:
                replaced = existing
                room_conns.discard(existing)
                conn_delta = 0
            else:
                if len(room_conns) >= self.settings.MAX_CONNECTIONS_PER_ROOM:
                    if not room_conns:
                        self._rooms.pop(code, None)
                    raise AppError(
                        "ROOM_CONNECTION_LIMIT",
                        "Room has reached maximum active WebSocket connections.",
                        429,
                    )
                conn_delta = 1

            room_conns.add(client)
            self._by_identity[ident] = client

            # Cancel pending grace timers for this identity
            if client.principal.role == "host":
                self._cancel_host_grace_timer(code)
            elif client.principal.role == "player" and client.principal.player_id:
                self._cancel_lobby_player_timer(code, client.principal.player_id)

        try:
            status = await self.room_service.mark_connected(
                code=code,
                role=client.principal.role,
                player_id=client.principal.player_id,
                conn_delta=conn_delta,
            )
        except Exception:
            async with self._state_lock:
                if self._by_identity.get(ident) is client:
                    self._by_identity.pop(ident, None)
                conns = self._rooms.get(code)
                if conns is not None:
                    conns.discard(client)
                    if not conns:
                        self._rooms.pop(code, None)
            raise

        if replaced is not None:
            await self._close_replaced_client(replaced)

        return status, replaced

    async def unregister_connection(self, client: ConnectedClient) -> None:
        """Unregister socket only if it is still the active socket for its identity."""
        code = client.principal.room_code
        ident = _identity_key(client.principal)

        async with self._state_lock:
            if self._by_identity.get(ident) is not client:
                return
            self._by_identity.pop(ident, None)
            conns = self._rooms.get(code)
            if conns is not None:
                conns.discard(client)
                if not conns:
                    self._rooms.pop(code, None)

        status = await self.room_service.mark_disconnected(
            code=code,
            role=client.principal.role,
            player_id=client.principal.player_id,
        )
        if status is None:
            return

        await self.broadcast_presence_update(code, status)

        if client.principal.role == "host" and status in (
            RoomState.LOBBY,
            RoomState.QUESTION_OPEN,
            RoomState.QUESTION_CLOSED,
        ):
            self._schedule_host_grace_timer(code)
        elif client.principal.role == "player" and client.principal.player_id:
            if status == RoomState.LOBBY:
                self._schedule_lobby_player_timer(code, client.principal.player_id)
            elif status == RoomState.QUESTION_OPEN:
                await self._maybe_auto_close_if_all_answered(code)

    def get_connected_player_ids(self, code: str) -> set[str]:
        conns = self._rooms.get(code, set())
        return {
            c.principal.player_id
            for c in conns
            if c.principal.role == "player" and c.principal.player_id is not None
        }

    async def broadcast_lobby_update(self, code: str) -> None:
        host_connected, players = await self.room_service.get_presence(code)
        msg = LobbyUpdateMessage(
            player_count=len(players),
            host_connected=host_connected,
            players=players,
        )
        await self._broadcast(code, msg.model_dump_json())

    async def broadcast_presence_update(
        self,
        code: str,
        status: RoomState | None = None,
        exclude: ConnectedClient | None = None,
    ) -> None:
        host_connected, players = await self.room_service.get_presence(code)
        presence = PresenceUpdateMessage(host_connected=host_connected, players=players)
        await self._broadcast(code, presence.model_dump_json(), exclude=exclude)
        if status == RoomState.LOBBY:
            lobby = LobbyUpdateMessage(
                player_count=len(players),
                host_connected=host_connected,
                players=players,
            )
            await self._broadcast(code, lobby.model_dump_json(), exclude=exclude)

    async def handle_start_game(self, client: ConnectedClient) -> None:
        self._require_host(client)
        code = client.principal.room_code
        opened = await self.room_service.start_game(code)
        self._cancel_all_lobby_player_timers(code)
        await self._on_question_opened(code, opened)

    async def handle_next_question(self, client: ConnectedClient) -> None:
        self._require_host(client)
        code = client.principal.room_code
        opened = await self.room_service.next_question(code)
        if opened is None:
            self._cancel_timer(code)
            self._cancel_host_grace_timer(code)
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
        self._cancel_host_grace_timer(code)
        self._cancel_all_lobby_player_timers(code)
        leaderboard = await self.room_service.end_game(code)
        finished = GameFinishedMessage(reason="host_ended", leaderboard=leaderboard)
        await self._broadcast(code, finished.model_dump_json())

    async def handle_submit_answer(
        self, client: ConnectedClient, question_index: int, option_index: int
    ) -> None:
        if client.principal.role != "player" or client.principal.player_id is None:
            raise AppError("FORBIDDEN", "Only players may submit answers.", 403)

        code = client.principal.room_code
        answered_count = await self.room_service.submit_answer(
            code=code,
            player_id=client.principal.player_id,
            question_index=question_index,
            option_index=option_index,
        )
        ack = AnswerAckMessage(accepted=True)
        await self.send_json_text(client, ack.model_dump_json())

        host_client = self._by_identity.get((code, "host", None))
        if host_client is not None:
            total_players = int(
                await self.room_service.valkey.hlen(
                    self.room_service.keys.room_players(code)
                )
            )
            progress = AnswerProgressMessage(
                question_index=question_index,
                answered_count=answered_count,
                total_players=total_players,
            )
            await self.send_json_text(host_client, progress.model_dump_json())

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

    async def end_game_host_left(self, code: str) -> bool:
        """Atomic CAS ending game when host grace expires; broadcasts exactly once."""
        leaderboard = await self.room_service.try_end_game_host_left(
            code, self.settings.RECONNECT_GRACE_SECONDS
        )
        if leaderboard is None:
            return False

        self._cancel_timer(code)
        self._cancel_all_lobby_player_timers(code)
        finished = GameFinishedMessage(reason="host_left", leaderboard=leaderboard)
        await self._broadcast(code, finished.model_dump_json())
        return True

    async def shutdown(self) -> None:
        """Cancel all active timers and background cleanup loop on server shutdown."""
        if self._cleanup_task is not None and not self._cleanup_task.done():
            self._cleanup_task.cancel()
        self._cleanup_task = None

        for task in list(self._timers.values()):
            task.cancel()
        self._timers.clear()

        for task in list(self._host_grace_timers.values()):
            task.cancel()
        self._host_grace_timers.clear()

        for task in list(self._lobby_player_timers.values()):
            task.cancel()
        self._lobby_player_timers.clear()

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

    def _schedule_host_grace_timer(self, code: str) -> None:
        self._cancel_host_grace_timer(code)
        delay_sec = self.settings.RECONNECT_GRACE_SECONDS

        async def _host_grace_task() -> None:
            try:
                await asyncio.sleep(delay_sec)
                self._host_grace_timers.pop(code, None)
                await self.end_game_host_left(code)
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("Host grace timer failed for room %s", code)

        self._host_grace_timers[code] = asyncio.create_task(_host_grace_task())

    def _cancel_host_grace_timer(self, code: str) -> None:
        task = self._host_grace_timers.pop(code, None)
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    def _schedule_lobby_player_timer(self, code: str, player_id: str) -> None:
        self._cancel_lobby_player_timer(code, player_id)
        delay_sec = self.settings.RECONNECT_GRACE_SECONDS
        key = (code, player_id)

        async def _lobby_player_task() -> None:
            try:
                await asyncio.sleep(delay_sec)
                self._lobby_player_timers.pop(key, None)
                removed = await self.room_service.try_remove_lobby_player(
                    code, player_id, delay_sec
                )
                if removed:
                    await self.broadcast_lobby_update(code)
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception(
                    "Lobby player grace timer failed for room %s player=%s",
                    code,
                    player_id,
                )

        self._lobby_player_timers[key] = asyncio.create_task(_lobby_player_task())

    def _cancel_lobby_player_timer(self, code: str, player_id: str) -> None:
        task = self._lobby_player_timers.pop((code, player_id), None)
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    def _cancel_all_lobby_player_timers(self, code: str) -> None:
        for key in [k for k in self._lobby_player_timers if k[0] == code]:
            task = self._lobby_player_timers.pop(key, None)
            if task is not None and not task.done():
                task.cancel()

    async def _cleanup_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self.settings.CLEANUP_INTERVAL_SECONDS)
                await self.room_service.cleanup_candidate_rooms()
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("Background room cleanup pass failed")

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

    async def _broadcast(
        self, code: str, payload: str, exclude: ConnectedClient | None = None
    ) -> None:
        targets = [c for c in self._rooms.get(code, ()) if c is not exclude]
        if not targets:
            return
        await asyncio.gather(
            *(self.send_json_text(client, payload) for client in targets),
            return_exceptions=True,
        )

    async def _close_replaced_client(self, old_client: ConnectedClient) -> None:
        try:
            err = ErrorMessage(
                error=ErrorDetail(
                    code="SESSION_REPLACED",
                    message="Connection replaced by a newer session with the same token.",
                )
            ).model_dump_json()
            async with old_client.send_lock:
                await asyncio.wait_for(old_client.websocket.send_text(err), timeout=0.5)
        except Exception:
            pass
        try:
            await asyncio.wait_for(
                old_client.websocket.close(code=4002, reason="Replaced by newer connection"),
                timeout=0.5,
            )
        except Exception:
            pass

    async def _drop_client(self, client: ConnectedClient) -> None:
        try:
            await asyncio.wait_for(client.websocket.close(code=1001), timeout=0.5)
        except Exception:
            pass
        await self.unregister_connection(client)

    @staticmethod
    def _require_host(client: ConnectedClient) -> None:
        if client.principal.role != "host":
            raise AppError("FORBIDDEN", "Only the host can perform this action.", 403)
