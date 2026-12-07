"""HTTP API routers."""

from app.routers.health import router as health_router
from app.routers.rooms import router as rooms_router

__all__ = ["health_router", "rooms_router"]
