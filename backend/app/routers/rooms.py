"""Room lifecycle HTTP endpoints with per-IP atomic rate limiting."""

from fastapi import APIRouter, Request, status

from app.core.config import Settings
from app.core.security import extract_client_ip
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


def _client_ip(request: Request, settings: Settings) -> str:
    peer_host = request.client.host if request.client else None
    return extract_client_ip(
        headers=request.headers,
        peer_host=peer_host,
        trust_proxy_headers=settings.TRUST_PROXY_HEADERS,
        trusted_proxy_cidrs=settings.TRUSTED_PROXY_CIDRS,
    )


@router.post("", response_model=CreateRoomResponse, status_code=status.HTTP_201_CREATED)
async def create_room(payload: CreateRoomRequest, request: Request) -> CreateRoomResponse:
    """Create a new quiz room and return the 6-char room code and host_token."""
    settings: Settings = request.app.state.settings
    room_service: RoomService = request.app.state.room_service
    client_ip = _client_ip(request, settings)
    await room_service.enforce_ip_rate_limit(
        scope="create_room",
        client_ip=client_ip,
        max_requests=settings.RATE_LIMIT_CREATE_MAX,
        window_seconds=settings.RATE_LIMIT_CREATE_WINDOW_SECONDS,
    )
    return await room_service.create_room(payload)


@router.post("/{code}/join", response_model=JoinRoomResponse)
async def join_room(
    code: str, payload: JoinRoomRequest, request: Request
) -> JoinRoomResponse:
    """Join an existing LOBBY room with a unique nickname and receive a player_token."""
    settings: Settings = request.app.state.settings
    room_service: RoomService = request.app.state.room_service
    coordinator: GameCoordinator = request.app.state.coordinator
    client_ip = _client_ip(request, settings)
    await room_service.enforce_ip_rate_limit(
        scope="join_room",
        client_ip=client_ip,
        max_requests=settings.RATE_LIMIT_JOIN_MAX,
        window_seconds=settings.RATE_LIMIT_JOIN_WINDOW_SECONDS,
    )
    joined = await room_service.join_room(code, payload.nickname)
    await coordinator.broadcast_lobby_update(joined.code)
    return joined


@router.get("/{code}", response_model=PublicRoomResponse)
async def get_public_room(code: str, request: Request) -> PublicRoomResponse:
    """Return public room status only (exists, status, player_count)."""
    room_service: RoomService = request.app.state.room_service
    return await room_service.get_public_room_info(code)
