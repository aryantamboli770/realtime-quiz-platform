# Architecture & Design Decisions (Step 1)

This document explains **why** key technical and security choices were made in Step 1.

---

## 1. Valkey `TIME` Inside Lua Scripts (Single Authoritative Clock)
- **Decision:** All question open timestamps, deadlines, and answer receive timestamps are read inside Valkey Lua scripts via `redis.call("TIME")`. Python `asyncio.sleep` timers only trigger a close attempt; validity and scoring never trust client timestamps or Python process clocks.
- **Why:**
  - Keeps deadline enforcement (`now_ms <= deadline_ms`) and scoring (`remaining_ms`) atomic with state checks inside the same Valkey execution turn.
  - Eliminates clock skew between the API process and stored Valkey deadlines, which prepares cleanly for Step 2 restart recovery.
- **Trade-off:** Valkey `TIME` reflects system wall-clock time on the Valkey host, so a large NTP clock step during a live 5–120s question could shift remaining time slightly. In practice, modern NTP slews clocks gradually rather than stepping them.

## 2. Atomic Lua Compare-and-Set (CAS) for Closing Questions & Submitting Answers
- **Decision:**
  - `SUBMIT_ANSWER_LUA` atomically checks `status == QUESTION_OPEN`, `current_q == q_idx`, `now_ms <= deadline_ms`, and `HEXISTS answers_key player_id == 0` before writing the answer and incrementing `scores` and `times`.
  - `CLOSE_QUESTION_LUA` performs an atomic compare-and-set (`QUESTION_OPEN -> QUESTION_CLOSED`) for `expected_q_idx`.
- **Why:** Three independent triggers can close a question simultaneously: the deadline timer, the last connected player answering (`all_answered`), and the host sending `close_question`. Atomic CAS guarantees exactly one trigger wins (`OK`), while losers get `NOOP` and do not broadcast duplicate `question_closed` or `leaderboard` messages. Similarly, 20 concurrent answer requests from one player cannot double-score.

## 3. Integer Valkey Hashes + Python Leaderboard Sorting (Instead of Redis `ZSET`)
- **Decision:** Store cumulative `scores` and cumulative `times` as integer hashes in Valkey, updated via `HINCRBY` inside `SUBMIT_ANSWER_LUA`, and sort the leaderboard in Python (`score DESC, total_time_ms ASC, nickname ASC`).
- **Why:** Redis/Valkey `ZSET` scores are IEEE-754 floats and break ties lexicographically by member string. Packing `(score, inverted_time)` into a single float is brittle and hard to explain. Because room size is bounded (`MAX_PLAYERS_PER_ROOM=50`), fetching the hashes in one pipeline and sorting in Python is exact, readable, and guarantees the leaderboard always equals the sum of accepted answers.

## 4. Cumulative Time Tie-Break (Correct Answers Only) & Minimal `answer_ack`
- **Decision:**
  - `times` accumulates `elapsed_ms` only when `is_correct == true`.
  - `answer_ack` returns `{"type": "answer_ack", "accepted": true}` without points or correctness.
- **Why:** Counting only correct-answer times ensures fast wrong guesses do not give a tie-break advantage. Hiding points/correctness until `question_closed` prevents players from inferring or leaking the right option while a question is still open.

## 5. HMAC-SHA256 Token Hashing (`TOKEN_HASH_SECRET`)
- **Decision:** Tokens are 32 random bytes (`secrets.token_urlsafe(32)`), hashed with `HMAC-SHA256(TOKEN_HASH_SECRET, token)` before storage in Valkey. The application refuses to start if `TOKEN_HASH_SECRET` is missing or shorter than 32 characters.
- **Why:** Even if Valkey memory or snapshots are exposed, attackers cannot validate or forge tokens without the process-side `TOKEN_HASH_SECRET`. Tokens are never placed in URLs or logs.

## 6. WebSocket `Origin` Check & Explicit CORS Allow-List
- **Decision:** WebSocket connections validate the `Origin` header against `CORS_ORIGINS` before `accept()`, rejecting missing `Origin` headers unless `ALLOW_MISSING_ORIGIN=true`. Wildcard `*` is forbidden in `CORS_ORIGINS`.
- **Why:** Browser clients always send `Origin`, so checking it blocks cross-site WebSocket hijacking (CSWSH) from malicious websites.
- **Important limitation:** Non-browser clients (CLI scripts, `curl`, custom WebSocket clients) can omit or spoof `Origin`. Therefore, **room tokens (`host_token`, `player_token`) are the real authentication boundary**, never `Origin`.

## 7. NFKC + `casefold()` Nickname Normalization
- **Decision:** Nicknames are NFKC-normalized, trimmed, length-checked (1–20 chars), scanned to reject control (`Cc`/`Cf`/etc.) and zero-width invisible characters, and checked for uniqueness using `casefold()`.
- **Why:** Prevents visually identical lookalike nicknames (e.g., full-width ASCII `Ａｌｉｃｅ` vs `Alice`, or `Alice\u200b` vs `Alice`) from bypassing uniqueness or confusing players.

## 8. Latency-Fairness Limitation (Server-Side Scoring)
- **Decision:** Speed bonus `500 + round(500 * remaining_time / time_limit)` is computed using the server's Valkey `TIME` when the message is processed. Client timestamps are ignored.
- **Why:** Client clocks and timestamps are trivially spoofable.
- **Limitation:** A player with 200ms network round-trip latency loses slightly more remaining time than a player on 20ms latency. This is an explicit trade-off in favor of cheat-resistance and simplicity.

## 9. Single-Worker Architecture in Step 1
- **Decision:** Step 1 runs with a single Uvicorn worker (`--workers 1`).
- **Why:** Active WebSocket connection sets (`_rooms`) and question close `asyncio.Task` timers are held in process memory. Running multiple workers in Step 1 would split room sockets across processes. Multi-worker coordination and restart recovery are addressed in Step 2.

## 10. Non-Blocking Broadcasts With Per-Socket Send Timeout
- **Decision:** `GameCoordinator._broadcast` sends concurrently via `asyncio.gather` with `WS_SEND_TIMEOUT_SECONDS` per socket; any slow or broken socket is dropped immediately.
- **Why:** A single stalled TCP/WebSocket consumer must never delay `question` or `question_closed` frames for the rest of the room.
