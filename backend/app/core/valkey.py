"""Async Valkey client factory, health check, and key schema builder."""

from redis.asyncio import Redis


class ValkeyKeys:
    """Centralized Valkey key naming for rooms, players, tokens, answers, and rate limits."""

    def __init__(self, prefix: str = "quiz:") -> None:
        self.prefix = prefix

    def active_rooms(self) -> str:
        return f"{self.prefix}rooms:active"

    def rate_limit(self, scope: str, ip_hash: str) -> str:
        return f"{self.prefix}rl:{scope}:{ip_hash}"

    def room_claim(self, code: str) -> str:
        return f"{self.prefix}room:{code}:claim"

    def room_meta(self, code: str) -> str:
        return f"{self.prefix}room:{code}:meta"

    def room_quiz(self, code: str) -> str:
        return f"{self.prefix}room:{code}:quiz"

    def room_players(self, code: str) -> str:
        return f"{self.prefix}room:{code}:players"

    def room_nicknames(self, code: str) -> str:
        return f"{self.prefix}room:{code}:nicknames"

    def room_tokens(self, code: str) -> str:
        return f"{self.prefix}room:{code}:tokens"

    def room_scores(self, code: str) -> str:
        return f"{self.prefix}room:{code}:scores"

    def room_times(self, code: str) -> str:
        return f"{self.prefix}room:{code}:times"

    def question_answers(self, code: str, question_index: int) -> str:
        return f"{self.prefix}room:{code}:q:{question_index}:answers"

    def all_base_keys(self, code: str) -> list[str]:
        return [
            self.room_claim(code),
            self.room_meta(code),
            self.room_quiz(code),
            self.room_players(code),
            self.room_nicknames(code),
            self.room_tokens(code),
            self.room_scores(code),
            self.room_times(code),
        ]

    def all_room_keys(self, code: str, question_count: int) -> list[str]:
        keys = self.all_base_keys(code)
        for q_idx in range(question_count):
            keys.append(self.question_answers(code, q_idx))
        return keys


def create_valkey_client(valkey_url: str) -> Redis:
    """Create an async redis-py client connected to Valkey."""
    return Redis.from_url(
        valkey_url,
        encoding="utf-8",
        decode_responses=True,
        socket_connect_timeout=5.0,
        socket_timeout=5.0,
    )


async def get_valkey_time_ms(client: Redis) -> int:
    """Read authoritative Valkey server clock in epoch milliseconds."""
    seconds, microseconds = await client.time()
    return int(seconds) * 1000 + int(microseconds) // 1000
