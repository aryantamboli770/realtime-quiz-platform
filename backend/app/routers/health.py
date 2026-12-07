"""Health check router."""

from fastapi import APIRouter, Request

from app.core.errors import AppError
from app.models.room import HealthResponse

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health_check(request: Request) -> HealthResponse:
    """Verify API process and Valkey connectivity."""
    valkey = request.app.state.valkey
    try:
        pong = await valkey.ping()
        if not pong:
            raise RuntimeError("Valkey ping returned false")
    except Exception as exc:
        raise AppError(
            code="SERVICE_UNAVAILABLE",
            message="Backing data store is unavailable.",
            status_code=503,
        ) from exc

    return HealthResponse(status="ok", valkey="ok")
