"""Application settings loaded from environment variables and backend/.env."""

from functools import lru_cache
import ipaddress
import json
from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_FILE_PATH = BACKEND_DIR / ".env"


class Settings(BaseSettings):
    """Typed application settings validated at startup."""

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE_PATH),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # Required cryptographic secret for HMAC-SHA256 token hashing
    TOKEN_HASH_SECRET: SecretStr
    # Optional separate secret for keyed IP hashing (if unset, a domain-separated
    # subkey derived from TOKEN_HASH_SECRET is used).
    IP_HASH_SECRET: SecretStr | None = None

    # Valkey connection
    VALKEY_PORT: int = Field(default=6380, ge=1, le=65535)
    VALKEY_URL: str = "redis://127.0.0.1:6380/0"
    VALKEY_TEST_URL: str = "redis://127.0.0.1:6380/1"
    VALKEY_KEY_PREFIX: str = Field(default="quiz:", min_length=1)

    # Server bind host and port (single worker only)
    APP_HOST: str = "127.0.0.1"
    APP_PORT: int = Field(default=8000, ge=1, le=65535)

    # Explicit Origin / CORS allow-list (never "*")
    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://127.0.0.1:3000", "http://localhost:3000"]
    )
    ALLOW_MISSING_ORIGIN: bool = False

    # Proxy trust for X-Forwarded-For (disabled by default)
    TRUST_PROXY_HEADERS: bool = False
    TRUSTED_PROXY_CIDRS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["127.0.0.1/32", "::1/128"]
    )

    # Room, reconnect, and cleanup limits
    MAX_PLAYERS_PER_ROOM: int = Field(default=50, ge=1, le=500)
    ROOM_TTL_SECONDS: int = Field(default=21600, ge=60)
    RECONNECT_GRACE_SECONDS: float = Field(default=60.0, gt=0.0)
    FINISHED_ROOM_RETENTION_SECONDS: int = Field(default=600, ge=1)
    ABANDONED_ROOM_IDLE_SECONDS: int = Field(default=1800, ge=1)
    CLEANUP_INTERVAL_SECONDS: float = Field(default=30.0, gt=0.0)

    # Abuse and capacity limits
    RATE_LIMIT_CREATE_MAX: int = Field(default=20, ge=1)
    RATE_LIMIT_CREATE_WINDOW_SECONDS: int = Field(default=3600, ge=1)
    RATE_LIMIT_JOIN_MAX: int = Field(default=120, ge=1)
    RATE_LIMIT_JOIN_WINDOW_SECONDS: int = Field(default=60, ge=1)
    MAX_OPEN_ROOMS: int = Field(default=200, ge=1)
    MAX_CONNECTIONS_PER_ROOM: int = Field(default=100, ge=1)
    MAX_SOCKETS_PER_IP: int = Field(default=100, ge=1)

    # WebSocket limits
    WS_AUTH_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0.0)
    WS_MAX_MESSAGE_BYTES: int = Field(default=4096, ge=256)
    WS_RATE_LIMIT_MAX_MESSAGES: int = Field(default=15, ge=1)
    WS_RATE_LIMIT_WINDOW_SECONDS: float = Field(default=5.0, gt=0.0)
    WS_RATE_LIMIT_MAX_VIOLATIONS: int = Field(default=3, ge=1)
    WS_SEND_TIMEOUT_SECONDS: float = Field(default=2.0, gt=0.0)

    @field_validator("TOKEN_HASH_SECRET")
    @classmethod
    def validate_token_hash_secret(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        if len(raw) < 32:
            raise ValueError(
                "TOKEN_HASH_SECRET must be at least 32 characters long. "
                "Generate one with: openssl rand -hex 32"
            )
        return SecretStr(raw)

    @field_validator("IP_HASH_SECRET")
    @classmethod
    def validate_ip_hash_secret(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        raw = value.get_secret_value().strip()
        if not raw:
            return None
        if len(raw) < 32:
            raise ValueError(
                "IP_HASH_SECRET must be at least 32 characters long when provided."
            )
        return SecretStr(raw)

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: object) -> list[str]:
        items = _parse_string_list(value, "CORS_ORIGINS")
        if not items:
            raise ValueError("CORS_ORIGINS must contain at least one explicit origin")
        for origin in items:
            if origin == "*" or "*" in origin:
                raise ValueError("CORS_ORIGINS must not contain wildcard '*'")
        return [origin.rstrip("/") for origin in items]

    @field_validator("TRUSTED_PROXY_CIDRS", mode="before")
    @classmethod
    def parse_trusted_proxy_cidrs(cls, value: object) -> list[str]:
        items = _parse_string_list(value, "TRUSTED_PROXY_CIDRS")
        validated: list[str] = []
        for item in items:
            network = ipaddress.ip_network(item, strict=False)
            validated.append(str(network))
        return validated


def _parse_string_list(value: object, field_name: str) -> list[str]:
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        if raw.startswith("["):
            parsed = json.loads(raw)
            if not isinstance(parsed, list):
                raise ValueError(f"{field_name} JSON must be a list of strings")
            return [str(item).strip() for item in parsed if str(item).strip()]
        return [part.strip() for part in raw.split(",") if part.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    raise ValueError(f"{field_name} must be a list or comma-separated string")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached validated Settings instance."""
    return Settings()
