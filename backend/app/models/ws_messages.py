"""Typed WebSocket message schemas for client and server envelopes."""

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.models.room import RoomState


# --- Client -> Server Messages ---


class AuthMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")
    type: Literal["auth"]
    token: str = Field(..., min_length=1, max_length=256)


class StartGameMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")
    type: Literal["start_game"]


class NextQuestionMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")
    type: Literal["next_question"]


class CloseQuestionMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")
    type: Literal["close_question"]


class EndGameMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")
    type: Literal["end_game"]


class SubmitAnswerMessage(BaseModel):
    # Extra fields such as client-sent "score" or "timestamp" are ignored.
    model_config = ConfigDict(extra="ignore")
    type: Literal["submit_answer"]
    question_index: int = Field(..., ge=0)
    option_index: int = Field(..., ge=0)


ClientMessage = Annotated[
    Union[
        AuthMessage,
        StartGameMessage,
        NextQuestionMessage,
        CloseQuestionMessage,
        EndGameMessage,
        SubmitAnswerMessage,
    ],
    Field(discriminator="type"),
]

CLIENT_MESSAGE_ADAPTER: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)


# --- Server -> Client Messages ---


class AuthOkMessage(BaseModel):
    type: Literal["auth_ok"] = "auth_ok"
    role: Literal["host", "player"]
    room_code: str
    status: RoomState
    player_id: str | None = None
    nickname: str | None = None


class LobbyPlayer(BaseModel):
    player_id: str
    nickname: str
    connected: bool = True


class LobbyUpdateMessage(BaseModel):
    type: Literal["lobby_update"] = "lobby_update"
    player_count: int
    host_connected: bool = True
    players: list[LobbyPlayer]


class PresenceUpdateMessage(BaseModel):
    type: Literal["presence_update"] = "presence_update"
    host_connected: bool
    players: list[LobbyPlayer]


class QuestionMessage(BaseModel):
    type: Literal["question"] = "question"
    question_index: int
    total_questions: int
    text: str
    options: list[str]
    time_limit_sec: int
    remaining_ms: int


class AnswerAckMessage(BaseModel):
    type: Literal["answer_ack"] = "answer_ack"
    accepted: Literal[True] = True


class AnswerProgressMessage(BaseModel):
    """Host-only live counter of accepted answers for the open question."""

    type: Literal["answer_progress"] = "answer_progress"
    question_index: int
    answered_count: int
    total_players: int


class PlayerQuestionResult(BaseModel):
    player_id: str
    nickname: str
    points_awarded: int
    total_score: int


class QuestionClosedMessage(BaseModel):
    type: Literal["question_closed"] = "question_closed"
    question_index: int
    reason: Literal["timeout", "all_answered", "host_closed"]
    correct_index: int
    player_results: list[PlayerQuestionResult]


class LeaderboardEntry(BaseModel):
    rank: int
    player_id: str
    nickname: str
    score: int
    total_time_ms: int


class LeaderboardMessage(BaseModel):
    type: Literal["leaderboard"] = "leaderboard"
    entries: list[LeaderboardEntry]


class StateSyncMessage(BaseModel):
    type: Literal["state_sync"] = "state_sync"
    room_code: str
    status: RoomState
    host_connected: bool
    players: list[LobbyPlayer]
    current_question_index: int
    total_questions: int
    current_question: QuestionMessage | None = None
    correct_index: int | None = None
    has_answered: bool | None = None
    answered_count: int = 0
    leaderboard: list[LeaderboardEntry]


class GameFinishedMessage(BaseModel):
    type: Literal["game_finished"] = "game_finished"
    reason: Literal["completed", "host_ended", "host_left"]
    leaderboard: list[LeaderboardEntry]


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorMessage(BaseModel):
    type: Literal["error"] = "error"
    error: ErrorDetail
