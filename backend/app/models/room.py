"""Room state and HTTP API request/response models."""

from enum import Enum

from pydantic import BaseModel, Field

from app.models.quiz import QuizCreate


class RoomState(str, Enum):
    """Finite state machine states for a quiz room."""

    LOBBY = "LOBBY"
    QUESTION_OPEN = "QUESTION_OPEN"
    QUESTION_CLOSED = "QUESTION_CLOSED"
    FINISHED = "FINISHED"


class CreateRoomRequest(QuizCreate):
    """Request payload for POST /api/rooms."""


class CreateRoomResponse(BaseModel):
    """Response payload for POST /api/rooms."""

    code: str
    host_token: str
    status: RoomState
    question_count: int


class JoinRoomRequest(BaseModel):
    """Request payload for POST /api/rooms/{code}/join."""

    nickname: str = Field(..., min_length=1, max_length=64)


class JoinRoomResponse(BaseModel):
    """Response payload for POST /api/rooms/{code}/join."""

    code: str
    player_id: str
    nickname: str
    player_token: str
    status: RoomState


class PublicRoomResponse(BaseModel):
    """Public room status payload for GET /api/rooms/{code}."""

    exists: bool
    code: str
    status: RoomState | None = None
    player_count: int = 0


class HealthResponse(BaseModel):
    """Health check response payload for GET /api/health."""

    status: str
    valkey: str
