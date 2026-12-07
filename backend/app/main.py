"""FastAPI application entrypoint and lifespan wiring."""

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.valkey import create_valkey_client
from app.models import register_models
from app.routers import health_router, rooms_router
from app.services.game_coordinator import GameCoordinator
from app.services.room_service import RoomService
from app.ws import room_ws_router


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    configure_logging()
    register_models()
    resolved_settings = settings if settings is not None else get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        valkey = create_valkey_client(resolved_settings.VALKEY_URL)
        room_service = RoomService(valkey=valkey, settings=resolved_settings)
        coordinator = GameCoordinator(
            room_service=room_service,
            send_timeout_seconds=resolved_settings.WS_SEND_TIMEOUT_SECONDS,
        )
        app.state.settings = resolved_settings
        app.state.valkey = valkey
        app.state.room_service = room_service
        app.state.coordinator = coordinator
        try:
            yield
        finally:
            await coordinator.shutdown()
            await valkey.aclose()

    app = FastAPI(
        title="Real-Time Multiplayer Quiz Platform",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.CORS_ORIGINS,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )

    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(rooms_router)
    app.include_router(room_ws_router)
    return app


app = create_app()
