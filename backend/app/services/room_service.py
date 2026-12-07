"""Valkey-backed room lifecycle, auth, rate limiting, recovery, and cleanup service."""

from dataclasses import dataclass
import json
from typing import Callable

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import (
    derive_ip_hash_key,
    generate_player_id,
    generate_room_code,
    generate_token,
    hash_ip,
    hash_token,
    normalize_nickname,
)
from app.core.valkey import ValkeyKeys, get_valkey_time_ms
from app.models.room import (
    CreateRoomRequest,
    CreateRoomResponse,
    JoinRoomResponse,
    PublicRoomResponse,
    RoomState,
)
from app.models.ws_messages import (
    LeaderboardEntry,
    LobbyPlayer,
    PlayerQuestionResult,
    QuestionMessage,
    StateSyncMessage,
)
from app.services.lua_scripts import (
    CLEANUP_ROOM_LUA,
    CLOSE_QUESTION_LUA,
    CREATE_ROOM_LUA,
    END_GAME_LUA,
    HOST_LEFT_END_LUA,
    JOIN_ROOM_LUA,
    MARK_CONNECTION_LUA,
    MARK_DISCONNECTION_LUA,
    NEXT_QUESTION_LUA,
    RATE_LIMIT_LUA,
    REMOVE_LOBBY_PLAYER_LUA,
    RESET_STALE_CONNECTIONS_LUA,
    START_GAME_LUA,
    SUBMIT_ANSWER_LUA,
)
from app.services.scoring import build_leaderboard

MAX_CODE_ATTEMPTS = 10


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    """Verified WebSocket caller identity bound to a specific room."""

    room_code: str
    role: str  # "host" or "player"
    player_id: str | None
    nickname: str | None


@dataclass(frozen=True)
class OpenedQuestion:
    """Metadata for a newly opened question."""

    question_index: int
    opened_at_ms: int
    deadline_ms: int
    message: QuestionMessage


@dataclass(frozen=True)
class ClosedQuestionSnapshot:
    """Authoritative data captured after winning QUESTION_OPEN -> QUESTION_CLOSED CAS."""

    question_index: int
    correct_index: int
    player_results: list[PlayerQuestionResult]
    leaderboard: list[LeaderboardEntry]


@dataclass(frozen=True)
class RecoveredRoom:
    """Open room state recovered from Valkey on server startup."""

    code: str
    status: RoomState
    current_question: int
    deadline_ms: int
    now_ms: int


class RoomService:
    """Encapsulates all Valkey reads and atomic Lua state mutations for rooms."""

    def __init__(
        self,
        valkey: Redis,
        settings: Settings,
        code_generator: Callable[[], str] = generate_room_code,
    ) -> None:
        self.valkey = valkey
        self.settings = settings
        self.keys = ValkeyKeys(settings.VALKEY_KEY_PREFIX)
        self.code_generator = code_generator
        self._secret = settings.TOKEN_HASH_SECRET.get_secret_value()
        explicit_ip_secret = (
            settings.IP_HASH_SECRET.get_secret_value()
            if settings.IP_HASH_SECRET is not None
            else None
        )
        self._ip_hash_key = derive_ip_hash_key(self._secret, explicit_ip_secret)

        # Register Lua scripts once per service instance
        self._create_room = valkey.register_script(CREATE_ROOM_LUA)
        self._join_room = valkey.register_script(JOIN_ROOM_LUA)
        self._mark_connection = valkey.register_script(MARK_CONNECTION_LUA)
        self._mark_disconnection = valkey.register_script(MARK_DISCONNECTION_LUA)
        self._reset_stale_connections = valkey.register_script(RESET_STALE_CONNECTIONS_LUA)
        self._host_left_end = valkey.register_script(HOST_LEFT_END_LUA)
        self._remove_lobby_player = valkey.register_script(REMOVE_LOBBY_PLAYER_LUA)
        self._start_game = valkey.register_script(START_GAME_LUA)
        self._next_question = valkey.register_script(NEXT_QUESTION_LUA)
        self._submit_answer = valkey.register_script(SUBMIT_ANSWER_LUA)
        self._close_question = valkey.register_script(CLOSE_QUESTION_LUA)
        self._end_game = valkey.register_script(END_GAME_LUA)
        self._cleanup_room = valkey.register_script(CLEANUP_ROOM_LUA)
        self._rate_limit = valkey.register_script(RATE_LIMIT_LUA)

    def hash_client_ip(self, client_ip: str) -> str:
        """Compute domain-separated HMAC digest of client IP."""
        return hash_ip(client_ip, self._ip_hash_key)

    async def enforce_ip_rate_limit(
        self, scope: str, client_ip: str, max_requests: int, window_seconds: int
    ) -> None:
        """Atomically enforce per-IP HTTP rate limit in Valkey; fail closed on outage."""
        ip_digest = self.hash_client_ip(client_ip)
        try:
            res = await self._rate_limit(
                keys=[self.keys.rate_limit(scope, ip_digest)],
                args=[str(max_requests), str(window_seconds)],
            )
        except RedisError as exc:
            raise AppError(
                code="SERVICE_UNAVAILABLE",
                message="Backing data store is unavailable.",
                status_code=503,
            ) from exc

        allowed = int(res[0]) == 1
        retry_after = max(1, int(res[1]))
        if not allowed:
            raise AppError(
                code="RATE_LIMITED",
                message="Too many requests from this client. Please retry later.",
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )

    async def create_room(self, payload: CreateRoomRequest) -> CreateRoomResponse:
        """Create a room with an atomically claimed 6-char code and hashed host token."""
        host_token = generate_token()
        host_token_hash = hash_token(host_token, self._secret)
        quiz_json = json.dumps(payload.model_dump(mode="json"))
        ttl = str(self.settings.ROOM_TTL_SECONDS)

        try:
            for _ in range(MAX_CODE_ATTEMPTS):
                code = self.code_generator()
                res = await self._create_room(
                    keys=[
                        self.keys.room_claim(code),
                        self.keys.room_meta(code),
                        self.keys.room_quiz(code),
                        self.keys.room_tokens(code),
                        self.keys.active_rooms(),
                    ],
                    args=[
                        code,
                        payload.title,
                        host_token_hash,
                        str(len(payload.questions)),
                        str(self.settings.MAX_PLAYERS_PER_ROOM),
                        quiz_json,
                        ttl,
                        str(self.settings.MAX_OPEN_ROOMS),
                    ],
                )
                if res and res[0] == "MAX_ROOMS":
                    raise AppError(
                        code="CAPACITY_EXCEEDED",
                        message="Server has reached maximum open rooms. Please retry later.",
                        status_code=503,
                        headers={"Retry-After": "30"},
                    )
                if res and res[0] == "OK":
                    return CreateRoomResponse(
                        code=code,
                        host_token=host_token,
                        status=RoomState.LOBBY,
                        question_count=len(payload.questions),
                    )
        except AppError:
            raise
        except RedisError as exc:
            raise AppError(
                code="SERVICE_UNAVAILABLE",
                message="Backing data store is unavailable.",
                status_code=503,
            ) from exc

        raise AppError(
            code="CODE_ALLOCATION_FAILED",
            message="Unable to allocate a unique room code. Please retry.",
            status_code=503,
        )

    async def join_room(self, code: str, raw_nickname: str) -> JoinRoomResponse:
        """Validate nickname and join an existing LOBBY room atomically."""
        normalized_code = code.strip().upper()
        display_nickname, norm_nickname = normalize_nickname(raw_nickname)
        player_id = generate_player_id()
        player_token = generate_token()
        player_token_hash = hash_token(player_token, self._secret)

        try:
            res = await self._join_room(
                keys=self.keys.all_base_keys(normalized_code),
                args=[
                    player_id,
                    display_nickname,
                    norm_nickname,
                    player_token_hash,
                    str(self.settings.ROOM_TTL_SECONDS),
                ],
            )
        except RedisError as exc:
            raise AppError(
                code="SERVICE_UNAVAILABLE",
                message="Backing data store is unavailable.",
                status_code=503,
            ) from exc

        if res[0] == "ERR":
            err = res[1]
            if err == "ROOM_NOT_FOUND":
                raise AppError("ROOM_NOT_FOUND", "Room does not exist.", 404)
            if err == "GAME_ALREADY_STARTED":
                raise AppError(
                    "GAME_ALREADY_STARTED",
                    "Cannot join after the game has started.",
                    409,
                )
            if err == "ROOM_FULL":
                raise AppError("ROOM_FULL", "Room has reached maximum capacity.", 409)
            if err == "NICKNAME_TAKEN":
                raise AppError(
                    "NICKNAME_TAKEN",
                    "That nickname is already taken in this room.",
                    409,
                )
            raise AppError("JOIN_FAILED", "Unable to join room.", 400)

        return JoinRoomResponse(
            code=normalized_code,
            player_id=player_id,
            nickname=display_nickname,
            player_token=player_token,
            status=RoomState.LOBBY,
        )

    async def get_public_room_info(self, code: str) -> PublicRoomResponse:
        """Return safe public room metadata (existence, state, player count)."""
        normalized_code = code.strip().upper()
        meta_key = self.keys.room_meta(normalized_code)
        players_key = self.keys.room_players(normalized_code)

        async with self.valkey.pipeline(transaction=False) as pipe:
            pipe.hget(meta_key, "status")
            pipe.hlen(players_key)
            status_raw, player_count = await pipe.execute()

        if status_raw is None:
            return PublicRoomResponse(exists=False, code=normalized_code)

        return PublicRoomResponse(
            exists=True,
            code=normalized_code,
            status=RoomState(status_raw),
            player_count=int(player_count),
        )

    async def authenticate_token(
        self, code: str, raw_token: str
    ) -> AuthenticatedPrincipal:
        """Verify raw token belongs to this exact room and return principal."""
        normalized_code = code.strip().upper()
        meta_key = self.keys.room_meta(normalized_code)
        status_raw = await self.valkey.hget(meta_key, "status")
        if status_raw is None:
            raise AppError("ROOM_NOT_FOUND", "Room does not exist.", 404)

        token_hash = hash_token(raw_token, self._secret)
        token_raw = await self.valkey.hget(
            self.keys.room_tokens(normalized_code), token_hash
        )
        if token_raw is None:
            if status_raw == RoomState.LOBBY.value:
                raise AppError(
                    "UNAUTHORIZED",
                    "Session token is invalid or expired. Please rejoin the room.",
                    401,
                )
            raise AppError("UNAUTHORIZED", "Invalid token for this room.", 401)

        token_data = json.loads(token_raw)
        role = token_data["role"]
        player_id = token_data.get("player_id")
        nickname: str | None = None

        if role == "player" and player_id:
            player_raw = await self.valkey.hget(
                self.keys.room_players(normalized_code), player_id
            )
            if player_raw is None:
                raise AppError(
                    "UNAUTHORIZED",
                    "Player session was removed from the lobby. Please rejoin the room.",
                    401,
                )
            nickname = json.loads(player_raw)["nickname"]

        return AuthenticatedPrincipal(
            room_code=normalized_code,
            role=role,
            player_id=player_id,
            nickname=nickname,
        )

    async def mark_connected(
        self, code: str, role: str, player_id: str | None, conn_delta: int
    ) -> RoomState:
        """Atomically record WS connect/reconnect in Valkey and refresh activity."""
        res = await self._mark_connection(
            keys=self.keys.all_base_keys(code),
            args=[
                role,
                player_id or "",
                str(conn_delta),
                str(self.settings.ROOM_TTL_SECONDS),
            ],
        )
        if res[0] == "ERR":
            self._raise_state_error(res[1])
        return RoomState(res[1])

    async def mark_disconnected(
        self, code: str, role: str, player_id: str | None
    ) -> RoomState | None:
        """Atomically record WS disconnect in Valkey and refresh activity."""
        res = await self._mark_disconnection(
            keys=self.keys.all_base_keys(code),
            args=[role, player_id or "", str(self.settings.ROOM_TTL_SECONDS)],
        )
        if res[0] == "ERR":
            return None
        return RoomState(res[1])

    async def try_end_game_host_left(
        self, code: str, grace_seconds: float
    ) -> list[LeaderboardEntry] | None:
        """Atomic CAS ending game as FINISHED if host is still disconnected past grace."""
        grace_ms = max(0, int(grace_seconds * 1000))
        res = await self._host_left_end(
            keys=self.keys.all_base_keys(code),
            args=[str(grace_ms), str(self.settings.ROOM_TTL_SECONDS)],
        )
        if not res or res[0] != "OK":
            return None
        return await self.get_leaderboard(code)

    async def try_remove_lobby_player(
        self, code: str, player_id: str, grace_seconds: float
    ) -> bool:
        """Atomically evict disconnected LOBBY player past grace; frees slot & nickname."""
        grace_ms = max(0, int(grace_seconds * 1000))
        res = await self._remove_lobby_player(
            keys=self.keys.all_base_keys(code),
            args=[player_id, str(grace_ms), str(self.settings.ROOM_TTL_SECONDS)],
        )
        return bool(res and res[0] == "REMOVED")

    async def get_room_status(self, code: str) -> RoomState | None:
        status_raw = await self.valkey.hget(self.keys.room_meta(code), "status")
        return RoomState(status_raw) if status_raw is not None else None

    async def get_presence(self, code: str) -> tuple[bool, list[LobbyPlayer]]:
        """Return (host_connected, sorted players list with connected flags)."""
        async with self.valkey.pipeline(transaction=False) as pipe:
            pipe.hget(self.keys.room_meta(code), "host_connected")
            pipe.hgetall(self.keys.room_players(code))
            host_conn_raw, players_raw = await pipe.execute()

        host_connected = host_conn_raw == "1"
        parsed = [json.loads(raw) for raw in players_raw.values()]
        parsed.sort(
            key=lambda item: (int(item["joined_at_ms"]), item["nickname"].casefold())
        )
        players = [
            LobbyPlayer(
                player_id=item["player_id"],
                nickname=item["nickname"],
                connected=bool(item.get("connected", False)),
            )
            for item in parsed
        ]
        return host_connected, players

    async def get_lobby_players(self, code: str) -> list[LobbyPlayer]:
        _, players = await self.get_presence(code)
        return players

    async def build_state_sync(
        self, code: str, principal: AuthenticatedPrincipal
    ) -> StateSyncMessage:
        """Build complete current state snapshot safe for the caller's role & room state."""
        async with self.valkey.pipeline(transaction=False) as pipe:
            pipe.hgetall(self.keys.room_meta(code))
            pipe.get(self.keys.room_quiz(code))
            pipe.hgetall(self.keys.room_players(code))
            pipe.hgetall(self.keys.room_scores(code))
            pipe.hgetall(self.keys.room_times(code))
            meta, quiz_raw, players_raw, scores_raw, times_raw = await pipe.execute()

        if not meta or quiz_raw is None:
            raise AppError("ROOM_NOT_FOUND", "Room does not exist.", 404)

        status = RoomState(meta["status"])
        current_q = int(meta["current_q"])
        deadline_ms = int(meta.get("q_deadline_ms", 0))
        host_connected = meta.get("host_connected") == "1"

        quiz = json.loads(quiz_raw)
        total_questions = len(quiz["questions"])

        players_dict = {pid: json.loads(raw) for pid, raw in players_raw.items()}
        sorted_players = sorted(
            players_dict.values(),
            key=lambda item: (int(item["joined_at_ms"]), item["nickname"].casefold()),
        )
        lobby_players = [
            LobbyPlayer(
                player_id=item["player_id"],
                nickname=item["nickname"],
                connected=bool(item.get("connected", False)),
            )
            for item in sorted_players
        ]

        current_question_msg: QuestionMessage | None = None
        correct_index: int | None = None
        has_answered: bool | None = None

        if status == RoomState.QUESTION_OPEN and 0 <= current_q < total_questions:
            q = quiz["questions"][current_q]
            now_ms = await get_valkey_time_ms(self.valkey)
            remaining_ms = max(0, deadline_ms - now_ms)
            current_question_msg = QuestionMessage(
                question_index=current_q,
                total_questions=total_questions,
                text=q["text"],
                options=q["options"],
                time_limit_sec=int(q["time_limit_sec"]),
                remaining_ms=remaining_ms,
            )
        elif status == RoomState.QUESTION_CLOSED and 0 <= current_q < total_questions:
            correct_index = int(quiz["questions"][current_q]["correct_index"])

        if (
            principal.role == "player"
            and principal.player_id is not None
            and status in (RoomState.QUESTION_OPEN, RoomState.QUESTION_CLOSED)
            and 0 <= current_q < total_questions
        ):
            has_answered = bool(
                await self.valkey.hexists(
                    self.keys.question_answers(code, current_q), principal.player_id
                )
            )

        answered_count = 0
        if (
            principal.role == "host"
            and status in (RoomState.QUESTION_OPEN, RoomState.QUESTION_CLOSED)
            and 0 <= current_q < total_questions
        ):
            answered_count = int(
                await self.valkey.hlen(self.keys.question_answers(code, current_q))
            )

        leaderboard = build_leaderboard(players_dict, scores_raw, times_raw)
        return StateSyncMessage(
            room_code=code,
            status=status,
            host_connected=host_connected,
            players=lobby_players,
            current_question_index=current_q,
            total_questions=total_questions,
            current_question=current_question_msg,
            correct_index=correct_index,
            has_answered=has_answered,
            answered_count=answered_count,
            leaderboard=leaderboard,
        )

    async def start_game(self, code: str) -> OpenedQuestion:
        """Transition LOBBY -> QUESTION_OPEN (question 0)."""
        res = await self._start_game(
            keys=self.keys.all_base_keys(code),
            args=[str(self.settings.ROOM_TTL_SECONDS)],
        )
        if res[0] == "ERR":
            self._raise_state_error(res[1])

        q_idx = int(res[1])
        opened_at_ms = int(res[2])
        deadline_ms = int(res[3])
        msg = await self._build_question_message(code, q_idx, deadline_ms)
        return OpenedQuestion(
            question_index=q_idx,
            opened_at_ms=opened_at_ms,
            deadline_ms=deadline_ms,
            message=msg,
        )

    async def next_question(self, code: str) -> OpenedQuestion | None:
        """Advance from QUESTION_CLOSED to next QUESTION_OPEN, or FINISHED (returns None)."""
        res = await self._next_question(
            keys=self.keys.all_base_keys(code),
            args=[str(self.settings.ROOM_TTL_SECONDS)],
        )
        if res[0] == "ERR":
            self._raise_state_error(res[1])
        if res[0] == "FINISHED":
            return None

        q_idx = int(res[1])
        opened_at_ms = int(res[2])
        deadline_ms = int(res[3])
        msg = await self._build_question_message(code, q_idx, deadline_ms)
        return OpenedQuestion(
            question_index=q_idx,
            opened_at_ms=opened_at_ms,
            deadline_ms=deadline_ms,
            message=msg,
        )

    async def submit_answer(
        self, code: str, player_id: str, question_index: int, option_index: int
    ) -> int:
        """Atomically validate deadline, record answer, and return total answers count."""
        res = await self._submit_answer(
            keys=[
                *self.keys.all_base_keys(code),
                self.keys.question_answers(code, question_index),
            ],
            args=[
                player_id,
                str(question_index),
                str(option_index),
                str(self.settings.ROOM_TTL_SECONDS),
            ],
        )
        if res[0] == "ERR":
            self._raise_state_error(res[1])
        return int(res[3])

    async def get_answered_player_ids(self, code: str, question_index: int) -> set[str]:
        keys = await self.valkey.hkeys(self.keys.question_answers(code, question_index))
        return set(keys)

    async def try_close_question(
        self, code: str, expected_question_index: int
    ) -> ClosedQuestionSnapshot | None:
        """Atomically CAS QUESTION_OPEN -> QUESTION_CLOSED."""
        res = await self._close_question(
            keys=[
                *self.keys.all_base_keys(code),
                self.keys.question_answers(code, expected_question_index),
            ],
            args=[str(expected_question_index), str(self.settings.ROOM_TTL_SECONDS)],
        )
        if res[0] == "ERR":
            self._raise_state_error(res[1])
        if res[0] == "NOOP":
            return None

        return await self._build_closed_snapshot(code, expected_question_index)

    async def end_game(self, code: str) -> list[LeaderboardEntry]:
        """Transition LOBBY/QUESTION_OPEN/QUESTION_CLOSED -> FINISHED and return leaderboard."""
        res = await self._end_game(
            keys=self.keys.all_base_keys(code),
            args=[str(self.settings.ROOM_TTL_SECONDS)],
        )
        if res[0] == "ERR":
            self._raise_state_error(res[1])
        return await self.get_leaderboard(code)

    async def get_leaderboard(self, code: str) -> list[LeaderboardEntry]:
        """Read atomically updated player/score/time hashes and compute ranking."""
        async with self.valkey.pipeline(transaction=False) as pipe:
            pipe.hgetall(self.keys.room_players(code))
            pipe.hgetall(self.keys.room_scores(code))
            pipe.hgetall(self.keys.room_times(code))
            players_raw, scores_raw, times_raw = await pipe.execute()

        players = {pid: json.loads(raw) for pid, raw in players_raw.items()}
        return build_leaderboard(players, scores_raw, times_raw)

    async def get_current_question_message_if_open(
        self, code: str
    ) -> QuestionMessage | None:
        """Fetch current question (without answer) and remaining_ms if QUESTION_OPEN."""
        meta = await self.valkey.hgetall(self.keys.room_meta(code))
        if not meta or meta.get("status") != RoomState.QUESTION_OPEN.value:
            return None
        q_idx = int(meta["current_q"])
        deadline_ms = int(meta["q_deadline_ms"])
        return await self._build_question_message(code, q_idx, deadline_ms)

    async def scan_rooms_for_recovery(self) -> list[RecoveredRoom]:
        """Scan Valkey rooms on startup, reset stale connection flags, and return open rooms."""
        prefix = self.settings.VALKEY_KEY_PREFIX
        pattern = f"{prefix}room:*:meta"
        codes: set[str] = set(await self.valkey.smembers(self.keys.active_rooms()))
        async for meta_key in self.valkey.scan_iter(match=pattern):
            # Extract {code} from {prefix}room:{code}:meta
            suffix = meta_key[len(f"{prefix}room:") :]
            if suffix.endswith(":meta"):
                codes.add(suffix[: -len(":meta")])

        recovered: list[RecoveredRoom] = []
        for code in sorted(codes):
            await self.valkey.sadd(self.keys.active_rooms(), code)
            reset_res = await self._reset_stale_connections(
                keys=self.keys.all_base_keys(code),
                args=[str(self.settings.ROOM_TTL_SECONDS)],
            )
            if not reset_res or reset_res[0] != "OK":
                await self.valkey.srem(self.keys.active_rooms(), code)
                continue

            status = RoomState(reset_res[1])
            now_ms = int(reset_res[2])
            if status == RoomState.FINISHED:
                continue

            meta = await self.valkey.hgetall(self.keys.room_meta(code))
            if not meta:
                continue
            recovered.append(
                RecoveredRoom(
                    code=code,
                    status=status,
                    current_question=int(meta.get("current_q", -1)),
                    deadline_ms=int(meta.get("q_deadline_ms", 0)),
                    now_ms=now_ms,
                )
            )
        return recovered

    async def cleanup_candidate_rooms(self) -> int:
        """Run atomic Lua cleanup re-check across tracked rooms; return deleted count."""
        codes = sorted(await self.valkey.smembers(self.keys.active_rooms()))
        retention_ms = self.settings.FINISHED_ROOM_RETENTION_SECONDS * 1000
        idle_ms = self.settings.ABANDONED_ROOM_IDLE_SECONDS * 1000
        deleted = 0

        for code in codes:
            q_count_raw = await self.valkey.hget(self.keys.room_meta(code), "question_count")
            q_count = int(q_count_raw) if q_count_raw is not None else 0
            answer_keys = [
                self.keys.question_answers(code, idx) for idx in range(q_count)
            ]
            res = await self._cleanup_room(
                keys=[
                    *self.keys.all_base_keys(code),
                    self.keys.active_rooms(),
                    *answer_keys,
                ],
                args=[code, str(retention_ms), str(idle_ms)],
            )
            if res and res[0] == "DELETED":
                deleted += 1
        return deleted

    async def _build_question_message(
        self, code: str, q_idx: int, deadline_ms: int
    ) -> QuestionMessage:
        quiz_raw = await self.valkey.get(self.keys.room_quiz(code))
        if quiz_raw is None:
            raise AppError("ROOM_NOT_FOUND", "Room quiz data not found.", 404)
        quiz = json.loads(quiz_raw)
        question = quiz["questions"][q_idx]
        now_ms = await get_valkey_time_ms(self.valkey)
        remaining_ms = max(0, deadline_ms - now_ms)
        return QuestionMessage(
            question_index=q_idx,
            total_questions=len(quiz["questions"]),
            text=question["text"],
            options=question["options"],
            time_limit_sec=int(question["time_limit_sec"]),
            remaining_ms=remaining_ms,
        )

    async def _build_closed_snapshot(
        self, code: str, q_idx: int
    ) -> ClosedQuestionSnapshot:
        async with self.valkey.pipeline(transaction=False) as pipe:
            pipe.get(self.keys.room_quiz(code))
            pipe.hgetall(self.keys.room_players(code))
            pipe.hgetall(self.keys.room_scores(code))
            pipe.hgetall(self.keys.room_times(code))
            pipe.hgetall(self.keys.question_answers(code, q_idx))
            quiz_raw, players_raw, scores_raw, times_raw, answers_raw = (
                await pipe.execute()
            )

        quiz = json.loads(quiz_raw)
        correct_index = int(quiz["questions"][q_idx]["correct_index"])
        players = {pid: json.loads(raw) for pid, raw in players_raw.items()}
        leaderboard = build_leaderboard(players, scores_raw, times_raw)

        player_results: list[PlayerQuestionResult] = []
        for entry in leaderboard:
            ans_raw = answers_raw.get(entry.player_id)
            points_awarded = int(json.loads(ans_raw)["points"]) if ans_raw else 0
            player_results.append(
                PlayerQuestionResult(
                    player_id=entry.player_id,
                    nickname=entry.nickname,
                    points_awarded=points_awarded,
                    total_score=entry.score,
                )
            )

        return ClosedQuestionSnapshot(
            question_index=q_idx,
            correct_index=correct_index,
            player_results=player_results,
            leaderboard=leaderboard,
        )

    @staticmethod
    def _raise_state_error(err: str) -> None:
        mapping: dict[str, tuple[str, int]] = {
            "ROOM_NOT_FOUND": ("Room does not exist.", 404),
            "INVALID_STATE": ("Action is not valid in the current room state.", 409),
            "NO_PLAYERS": ("At least one player must join before starting.", 409),
            "UNAUTHORIZED": ("Caller is not registered in this room.", 401),
            "QUESTION_EXPIRED": ("Answer deadline has already passed.", 409),
            "INVALID_OPTION": ("Selected option index is out of range.", 422),
            "ALREADY_ANSWERED": ("Answer already submitted for this question.", 409),
        }
        message, status = mapping.get(err, ("Operation failed.", 400))
        raise AppError(code=err, message=message, status_code=status)
