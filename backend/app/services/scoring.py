"""Pure server-side scoring and deterministic leaderboard ranking."""

from app.models.ws_messages import LeaderboardEntry


def compute_score(is_correct: bool, remaining_ms: int, time_limit_ms: int) -> int:
    """Compute integer score for a single answer using exact half-up rounding.

    Formula:
      - wrong / no answer: 0
      - correct: round(500 + 500 * (remaining_time / time_limit))
    Uses the exact same integer formula as SUBMIT_ANSWER_LUA so unit checks
    and Valkey-side Lua scoring never diverge.
    """
    if not is_correct:
        return 0
    if time_limit_ms <= 0:
        raise ValueError("time_limit_ms must be positive")
    clamped_remaining = max(0, min(remaining_ms, time_limit_ms))
    return 500 + (500 * clamped_remaining + time_limit_ms // 2) // time_limit_ms


def build_leaderboard(
    players: dict[str, dict],
    scores: dict[str, str],
    times: dict[str, str],
) -> list[LeaderboardEntry]:
    """Build leaderboard sorted by score DESC, correct-answer time ASC, nickname ASC."""
    rows: list[tuple[int, int, str, str, str]] = []
    for player_id, info in players.items():
        nickname = str(info["nickname"])
        score = int(scores.get(player_id, 0))
        total_time_ms = int(times.get(player_id, 0))
        rows.append((-score, total_time_ms, nickname.casefold(), nickname, player_id))

    rows.sort()
    return [
        LeaderboardEntry(
            rank=idx,
            player_id=player_id,
            nickname=nickname,
            score=-neg_score,
            total_time_ms=total_time_ms,
        )
        for idx, (neg_score, total_time_ms, _fold, nickname, player_id) in enumerate(
            rows, start=1
        )
    ]
