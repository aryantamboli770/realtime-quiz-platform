"""Cryptographic helpers, nickname normalization, and WebSocket Origin validation."""

import hashlib
import hmac
import secrets
import unicodedata

from app.core.errors import AppError

# Unambiguous uppercase alphanumeric alphabet (excludes 0, O, 1, I, L)
ROOM_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
ROOM_CODE_LENGTH = 6
TOKEN_BYTES = 32

# Zero-width / invisible characters that may have non-C categories in some Unicode versions
_EXTRA_INVISIBLE_CHARS = frozenset(
    {
        "\u00ad",  # Soft hyphen
        "\u034f",  # Combining grapheme joiner
        "\u061c",  # Arabic letter mark
        "\u115f",  # Hangul choseong filler
        "\u1160",  # Hangul jungseong filler
        "\u17b4",  # Khmer vowel inherent aq
        "\u17b5",  # Khmer vowel inherent aa
        "\u180e",  # Mongolian vowel separator
        "\u3164",  # Hangul filler
        "\uffa0",  # Halfwidth hangul filler
    }
)


def generate_room_code() -> str:
    """Generate a 6-character unambiguous room code using OS CSPRNG."""
    return "".join(secrets.choice(ROOM_CODE_ALPHABET) for _ in range(ROOM_CODE_LENGTH))


def generate_token() -> str:
    """Generate a URL-safe random token backed by 32 cryptographic bytes."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def generate_player_id() -> str:
    """Generate an opaque per-room player identifier."""
    return secrets.token_hex(8)


def hash_token(raw_token: str, secret: str) -> str:
    """Compute keyed HMAC-SHA256 hex digest of a raw token."""
    return hmac.new(
        secret.encode("utf-8"),
        raw_token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def normalize_nickname(raw_nickname: str) -> tuple[str, str]:
    """NFKC-normalize and validate a nickname; return (display_name, casefold_key).

    Rejects empty/overlong names, control characters (Cc/Cf/Cs/Co/Cn), and
    known zero-width/invisible filler codepoints.
    """
    normalized = unicodedata.normalize("NFKC", raw_nickname).strip()
    if not (1 <= len(normalized) <= 20):
        raise AppError(
            code="INVALID_NICKNAME",
            message="Nickname must be between 1 and 20 characters after trimming.",
            status_code=422,
        )

    for ch in normalized:
        category = unicodedata.category(ch)
        if category.startswith("C") or ch in _EXTRA_INVISIBLE_CHARS:
            raise AppError(
                code="INVALID_NICKNAME",
                message="Nickname contains disallowed control or invisible characters.",
                status_code=422,
            )

    return normalized, normalized.casefold()


def is_origin_allowed(
    origin: str | None,
    allowed_origins: list[str],
    allow_missing_origin: bool,
) -> bool:
    """Validate WebSocket Origin header against explicit allow-list.

    Note: Origin checks protect browser clients from cross-site WebSocket hijacking;
    non-browser clients can spoof or omit Origin, so room tokens remain the real
    authentication boundary.
    """
    if origin is None or not origin.strip():
        return allow_missing_origin
    normalized_origin = origin.strip().rstrip("/")
    return normalized_origin in allowed_origins
