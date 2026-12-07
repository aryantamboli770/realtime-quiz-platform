"""Room lifecycle HTTP endpoints."""

from fastapi import APIRouter, Request, status

from app.models.room import (
    CreateRoomRequest,
    CreateRoomResponse,
    JoinRoomRequest,
    JoinRoomResponse,
    PublicRoomResponse,
)
from app.services.game_coordinator import GameCoordinator
from app.services.room_service import RoomService

router = APIRouter(prefix="/api/rooms", tags=["rooms"])


@router.post("", response_model=CreateRoomResponse, status_code=status.HTTP_201_CREATED)
async def create_room(payload: CreateRoomRequest, request: Request) -> CreateRoomResponse:
    """Create a new quiz room and return the 6-char room code and host_token."""
    room_service: RoomService = request.app.state.room_service
    return await room_service.create_room(payload)


@router.post("/{code}/join", response_model=JoinRoomResponse)
async def join_room(
    code: str, payload: JoinRoomRequest, request: Request
) -> JoinRoomResponse:
    """Join an existing LOBBY room with a unique nickname and receive a player_token."""
    room_service: RoomService = request.app.state.room_service
    coordinator: GameCoordinator = request.app.state.coordinator
    joined = await room_service.join_room(code, payload.nickname)
    await coordinator.broadcast_lobby_update(joined.code)
    return joined


@router.get("/{code}", response_model=PublicRoomResponse)
async def get_public_room(code: str, request: Request) -> PublicRoomResponse:
    """Return public room status only (exists, status, player_count)."""
    room_service: RoomService = request.app.state.room_service
    return await room_service.get_public_room_info(code)
