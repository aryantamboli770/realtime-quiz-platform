# Architecture & Design Decisions

This document explains **why** key technical and security choices were made across Steps 1 and 2.

---

## Step 1 Decisions

### 1. Valkey `TIME` Inside Lua Scripts (Single Authoritative Clock)
- **Decision:** All question open timestamps, deadlines, and answer receive timestamps are read inside Valkey Lua scripts via `redis.call("TIME")`. Python `asyncio.sleep` timers only trigger a close attempt; validity and scoring never trust client timestamps or Python process clocks.
- **Why:** Keeps deadline enforcement (`now_ms <= deadline_ms`) and scoring (`remaining_ms`) atomic with state checks inside the same Valkey execution turn and makes deadlines portable across process restarts.
- **Trade-off:** Valkey `TIME` reflects system wall-clock time on the Valkey host, so a large NTP clock step during a live question could shift remaining time slightly.

### 2. Atomic Lua Compare-and-Set (CAS) for Closing Questions & Submitting Answers
- **Decision:** `SUBMIT_ANSWER_LUA` atomically checks `status == QUESTION_OPEN`, `current_q == q_idx`, `now_ms <= deadline_ms`, and `HEXISTS answers_key player_id == 0`. `CLOSE_QUESTION_LUA` performs an atomic CAS (`QUESTION_OPEN -> QUESTION_CLOSED`) for `expected_q_idx`.
- **Why:** Timeout, `all_answered`, and `host_closed` can fire concurrently; atomic CAS ensures exactly one trigger wins (`OK`) and broadcasts `question_closed` + `leaderboard` once.

### 3. Integer Valkey Hashes + Python Leaderboard Sorting (Instead of Redis `ZSET`)
- **Decision:** Store cumulative `scores` and `times` as integer hashes updated via `HINCRBY` in Lua, and sort the leaderboard in Python (`score DESC, total_time_ms ASC, nickname ASC`).
- **Why:** `ZSET` float scores break ties lexicographically by member string rather than by cumulative answer time. Sorting <=50 players in Python from exact integers avoids float precision bugs.

### 4. Cumulative Time Tie-Break (Correct Answers Only) & Minimal `answer_ack`
- **Decision:** `times` accumulates `elapsed_ms` only when `is_correct == true`, and `answer_ack` returns `{"type": "answer_ack", "accepted": true}` only.
- **Why:** Fast wrong guesses should not win tie-breaks, and hiding correctness/points until `question_closed` prevents early answer leakage.

### 5. HMAC-SHA256 Token Hashing (`TOKEN_HASH_SECRET`)
- **Decision:** Tokens are 32 random bytes hashed with `HMAC-SHA256(TOKEN_HASH_SECRET, token)` before storage in Valkey. The app refuses to start without a 32+ char `TOKEN_HASH_SECRET`.
- **Why:** Protects stored tokens against snapshot/memory exposure; tokens never appear in URLs or logs.

### 6. WebSocket `Origin` Check & Explicit CORS Allow-List
- **Decision:** Validate `Origin` against `CORS_ORIGINS` before `accept()`, rejecting missing `Origin` unless `ALLOW_MISSING_ORIGIN=true`. Wildcard `*` is forbidden.
- **Why:** Protects browser clients from cross-site WebSocket hijacking. Non-browser clients can spoof `Origin`, so room tokens remain the real authentication boundary.

### 7. NFKC + `casefold()` Nickname Normalization
- **Decision:** Nicknames are NFKC-normalized, trimmed (1–20 chars), checked against control/zero-width characters, and deduplicated via `casefold()`.
- **Why:** Blocks visually identical spoofing (`Ａｌｉｃｅ` or zero-width characters).

### 8. Latency-Fairness Limitation (Server-Side Scoring)
- **Decision:** Score speed bonus uses Valkey receive time; client timestamps are ignored.
- **Limitation:** Players on slower network paths lose slightly more remaining time than low-RTT players; accepted trade-off for cheat resistance.

### 9. Non-Blocking Broadcasts With Per-Socket Send Timeout
- **Decision:** `GameCoordinator._broadcast` sends concurrently with `WS_SEND_TIMEOUT_SECONDS` per socket and drops stalled clients (`1001`).
- **Why:** A single hung consumer must never delay frames for the rest of the room.

---

## Step 2 Decisions

### 10. Player Disconnect Policy: Lobby Eviction vs Active-Game Retention
- **Decision:**
  - In `LOBBY`, a player who disconnects and does not return within `RECONNECT_GRACE_SECONDS` (`60s`) is atomically removed from `players`, `nicknames`, `tokens`, `scores`, and `times`; reconnecting afterward yields `UNAUTHORIZED` prompting them to rejoin.
  - Once the game has started (`QUESTION_OPEN` / `QUESTION_CLOSED`), disconnected players keep their player record and earned score until the room finishes and may reconnect with their token at any time before `FINISHED`. Disconnected players do not block `all_answered` (requiring `len(connected_players) > 0` so a transient drop of everyone does not auto-forfeit a question).
- **Why:** In `LOBBY`, evicting idle ghosts frees slots and nicknames before start. Mid-game, deleting a player after 60s would corrupt historical scores on the leaderboard or lock out someone recovering from a brief network outage.

### 11. Duplicate Socket Replacement (`4002`) & Identity-Guarded Cleanup
- **Decision:** Registering a second socket for the same `(room_code, role, player_id)` atomically replaces the old socket under `_state_lock`, updates Valkey with `conn_delta=0`, sends `SESSION_REPLACED`, and closes the old socket with code `4002`. `unregister_connection` checks `self._by_identity.get(ident) is client` before marking disconnected.
- **Why:** Prevents tab-refresh races where the old socket's `finally` block runs slightly after the new socket connected and falsely marks the user disconnected or triggers a grace timer.

### 12. Startup Restart Recovery & Atomic `host_left` CAS
- **Decision:** On startup, `scan_rooms_for_recovery()` resets stale `ws_conn_count` / `host_connected` flags left behind by a `SIGKILL` crash, closes any `QUESTION_OPEN` room whose `q_deadline_ms <= now_ms` immediately via atomic `CLOSE_QUESTION_LUA` CAS, re-arms timers for remaining deadlines, and arms host grace timers for recovered active rooms. Ending a room due to host timeout uses `HOST_LEFT_END_LUA` CAS checking `host_connected == "0"` and elapsed grace.
- **Why:** Guarantees a close or `host_left` end happens at most once even if a server crashes mid-question or a host reconnects at the exact millisecond the grace window expires.

### 13. Atomic Lua Cleanup Re-Check
- **Decision:** `CLEANUP_ROOM_LUA` re-checks `status == FINISHED` past `FINISHED_ROOM_RETENTION_SECONDS` (`600s`) or `ws_conn_count == 0` and idle past `ABANDONED_ROOM_IDLE_SECONDS` (`1800s`) inside Lua using Valkey `TIME` before deleting every base key, every `q:{i}:answers` key, and removing the code from `rooms:active`.
- **Why:** Eliminates TOCTOU races where a user reconnects right between a Python eligibility check and key deletion, and ensures zero leaked keys remain in Valkey.

### 14. Domain-Separated IP Hashing, `--no-proxy-headers`, and Fail-Closed Valkey Policy
- **Decision:**
  - Client IPs are hashed with `HMAC-SHA256` using a domain-separated key (`IP_HASH_SECRET` or an HMAC-derived subkey from `TOKEN_HASH_SECRET`) with a short TTL on rate-limit keys. Raw IPs are never stored or logged.
  - `extract_client_ip` only honours `X-Forwarded-For` (walking right-to-left skipping trusted hops) when `TRUST_PROXY_HEADERS=true` **and** the immediate TCP peer is in `TRUSTED_PROXY_CIDRS`. Uvicorn must run with `--no-proxy-headers` (`proxy_headers=False`) so it does not rewrite `scope["client"]` before our check.
  - When Valkey is unavailable during rate-limited HTTP requests or WS registration, endpoints **fail closed** (`503 SERVICE_UNAVAILABLE` / WS `1013`).
- **Why:** Domain separation isolates token keys from IP hashes; `--no-proxy-headers` closes Uvicorn's default localhost `X-Forwarded-For` trust bypass; failing closed prevents unthrottled room creation/joining during a Valkey outage.
