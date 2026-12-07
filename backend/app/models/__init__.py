"""Model registry ensuring every Pydantic model is imported and rebuilt."""

from app.models.quiz import QuizCreate, QuizQuestion
from app.models.room import (
    CreateRoomRequest,
    CreateRoomResponse,
    HealthResponse,
    JoinRoomRequest,
    JoinRoomResponse,
    PublicRoomResponse,
    RoomState,
)
from app.models.ws_messages import (
    CLIENT_MESSAGE_ADAPTER,
    AnswerAckMessage,
    AuthMessage,
    AuthOkMessage,
    ClientMessage,
    CloseQuestionMessage,
    EndGameMessage,
    ErrorDetail,
    ErrorMessage,
    GameFinishedMessage,
    LeaderboardEntry,
    LeaderboardMessage,
    LobbyPlayer,
    LobbyUpdateMessage,
    NextQuestionMessage,
    PlayerQuestionResult,
    QuestionClosedMessage,
    QuestionMessage,
    StartGameMessage,
    SubmitAnswerMessage,
)

_ALL_MODELS = (
    QuizQuestion,
    QuizCreate,
    CreateRoomRequest,
    CreateRoomResponse,
    JoinRoomRequest,
    JoinRoomResponse,
    PublicRoomResponse,
    HealthResponse,
    AuthMessage,
    StartGameMessage,
    NextQuestionMessage,
    CloseQuestionMessage,
    EndGameMessage,
    SubmitAnswerMessage,
    AuthOkMessage,
    LobbyPlayer,
    LobbyUpdateMessage,
    QuestionMessage,
    AnswerAckMessage,
    PlayerQuestionResult,
    QuestionClosedMessage,
    LeaderboardEntry,
    LeaderboardMessage,
    GameFinishedMessage,
    ErrorDetail,
    ErrorMessage,
)


def register_models() -> None:
    """Rebuild all registered models to validate forward references on entry points."""
    for model in _ALL_MODELS:
        model.model_rebuild()


__all__ = [
    "AnswerAckMessage",
    "AuthMessage",
    "AuthOkMessage",
    "CLIENT_MESSAGE_ADAPTER",
    "ClientMessage",
    "CloseQuestionMessage",
    "CreateRoomRequest",
    "CreateRoomResponse",
    "EndGameMessage",
    "ErrorDetail",
    "ErrorMessage",
    "GameFinishedMessage",
    "HealthResponse",
    "JoinRoomRequest",
    "JoinRoomResponse",
    "LeaderboardEntry",
    "LeaderboardMessage",
    "LobbyPlayer",
    "LobbyUpdateMessage",
    "NextQuestionMessage",
    "PlayerQuestionResult",
    "PublicRoomResponse",
    "QuestionClosedMessage",
    "QuestionMessage",
    "QuizCreate",
    "QuizQuestion",
    "RoomState",
    "StartGameMessage",
    "SubmitAnswerMessage",
    "register_models",
]
