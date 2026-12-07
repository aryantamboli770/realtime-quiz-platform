"""Pytest fixtures providing isolated real-Valkey prefixes and live Uvicorn servers."""

import asyncio
from contextlib import asynccontextmanager
import os
import socket
from typing import AsyncIterator, Callable
import uuid

import httpx
import pytest
import uvicorn

from app.core.config import Settings, get_settings
from app.core.valkey import create_valkey_client
from app.main import create_app

TEST_ORIGIN = "http://localhost:3000"
TEST_SECRET = "a" * 64


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def make_test_settings(**overrides: object) -> Settings:
    """Build isolated Settings targeting real Valkey test DB with unique key prefix."""
    base_valkey_test_url = os.environ.get("VALKEY_TEST_URL")
    if not base_valkey_test_url:
        # Read default test URL from backend/.env if present
        base_valkey_test_url = get_settings().VALKEY_TEST_URL

    prefix = f"quiz_test:{uuid.uuid4().hex[:12]}:"
    params: dict[str, object] = {
        "TOKEN_HASH_SECRET": TEST_SECRET,
        "VALKEY_URL": base_valkey_test_url,
        "VALKEY_TEST_URL": base_valkey_test_url,
        "VALKEY_KEY_PREFIX": prefix,
        "CORS_ORIGINS": [TEST_ORIGIN, "http://127.0.0.1:3000"],
        "ALLOW_MISSING_ORIGIN": False,
        "MAX_PLAYERS_PER_ROOM": 50,
        "ROOM_TTL_SECONDS": 3600,
        "WS_AUTH_TIMEOUT_SECONDS": 5.0,
        "WS_MAX_MESSAGE_BYTES": 4096,
        "WS_RATE_LIMIT_MAX_MESSAGES": 100,
        "WS_RATE_LIMIT_WINDOW_SECONDS": 5.0,
        "WS_SEND_TIMEOUT_SECONDS": 1.0,
    }
    params.update(overrides)
    return Settings(**params)  # type: ignore[arg-type]


async def _cleanup_prefix(valkey_url: str, prefix: str) -> None:
    client = create_valkey_client(valkey_url)
    try:
        keys = [k async for k in client.scan_iter(match=f"{prefix}*")]
        if keys:
            await client.delete(*keys)
    finally:
        await client.aclose()


@pytest.fixture
def server_factory() -> Callable[..., object]:
    """Return an async context manager launching a real Uvicorn server for tests."""
    created_prefixes: list[tuple[str, str]] = []

    @asynccontextmanager
    async def _start(**setting_overrides: object) -> AsyncIterator[dict[str, object]]:
        test_settings = make_test_settings(**setting_overrides)
        created_prefixes.append((test_settings.VALKEY_URL, test_settings.VALKEY_KEY_PREFIX))

        app = create_app(test_settings)
        port = _find_free_port()
        config = uvicorn.Config(
            app=app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            lifespan="on",
        )
        server = uvicorn.Server(config)
        serve_task = asyncio.create_task(server.serve())

        while not server.started:
            await asyncio.sleep(0.01)

        base_url = f"http://127.0.0.1:{port}"
        ws_base_url = f"ws://127.0.0.1:{port}"
        async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as http_client:
            try:
                yield {
                    "app": app,
                    "settings": test_settings,
                    "base_url": base_url,
                    "ws_base_url": ws_base_url,
                    "http": http_client,
                }
            finally:
                server.should_exit = True
                await serve_task
                await _cleanup_prefix(
                    test_settings.VALKEY_URL, test_settings.VALKEY_KEY_PREFIX
                )

    return _start


@pytest.fixture
async def live_server(server_factory: Callable[..., object]) -> AsyncIterator[dict[str, object]]:
    """Default live Uvicorn server + HTTP client backed by isolated real Valkey."""
    async with server_factory() as ctx:
        yield ctx


def sample_quiz(
    num_questions: int = 2,
    time_limit_sec: int = 20,
) -> dict[str, object]:
    """Return a valid quiz creation payload for tests."""
    questions = []
    for idx in range(num_questions):
        questions.append(
            {
                "text": f"Question {idx + 1}: What is {idx + 2} + {idx + 3}?",
                "options": ["Wrong A", f"Answer {idx + 5}", "Wrong C", "Wrong D"],
                "correct_index": 1,
                "time_limit_sec": time_limit_sec,
            }
        )
    return {"title": "Sample Quiz", "questions": questions}
