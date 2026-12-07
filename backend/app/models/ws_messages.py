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


class LobbyUpdateMessage(BaseModel):
    type: Literal["lobby_update"] = "lobby_update"
    player_count: int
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


class GameFinishedMessage(BaseModel):
    type: Literal["game_finished"] = "game_finished"
    reason: Literal["completed", "host_ended"]
    leaderboard: list[LeaderboardEntry]


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorMessage(BaseModel):
    type: Literal["error"] = "error"
    error: ErrorDetail
