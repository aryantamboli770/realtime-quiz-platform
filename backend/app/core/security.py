"""Cryptographic helpers, nickname normalization, IP extraction, and Origin validation."""

import hashlib
import hmac
import ipaddress
import secrets
import unicodedata
from typing import Mapping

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


def derive_ip_hash_key(token_secret: str, explicit_ip_secret: str | None) -> bytes:
    """Return a domain-separated HMAC key for hashing client IP addresses."""
    if explicit_ip_secret:
        return hmac.new(
            explicit_ip_secret.encode("utf-8"),
            b"quiz-platform:ip-hash:v1",
            hashlib.sha256,
        ).digest()
    return hmac.new(
        token_secret.encode("utf-8"),
        b"quiz-platform:ip-hash:v1",
        hashlib.sha256,
    ).digest()


def hash_ip(client_ip: str, ip_hash_key: bytes) -> str:
    """Compute domain-separated keyed HMAC-SHA256 digest of a client IP."""
    return hmac.new(
        ip_hash_key,
        client_ip.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def extract_client_ip(
    headers: Mapping[str, str],
    peer_host: str | None,
    trust_proxy_headers: bool,
    trusted_proxy_cidrs: list[str],
) -> str:
    """Resolve client IP without trusting spoofable X-Forwarded-For headers.

    Forwarded headers are honoured ONLY when trust_proxy_headers=True AND the
    immediate TCP peer IP falls inside trusted_proxy_cidrs. Walks X-Forwarded-For
    from right to left, returning the first hop outside trusted_proxy_cidrs.
    """
    peer = (peer_host or "").strip() or "unknown"
    if not trust_proxy_headers:
        return peer

    try:
        peer_addr = ipaddress.ip_address(peer)
    except ValueError:
        return peer

    trusted_nets = [ipaddress.ip_network(cidr, strict=False) for cidr in trusted_proxy_cidrs]
    if not any(peer_addr in net for net in trusted_nets):
        return peer

    xff = headers.get("x-forwarded-for", "")
    if not xff:
        return peer

    hops = [part.strip() for part in xff.split(",") if part.strip()]
    for hop in reversed(hops):
        try:
            hop_addr = ipaddress.ip_address(hop)
        except ValueError:
            continue
        if not any(hop_addr in net for net in trusted_nets):
            return str(hop_addr)
    return peer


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
