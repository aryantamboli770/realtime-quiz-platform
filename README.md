# Quizzy — Real-Time Multiplayer Quiz Platform

> **Branding Notice:** `"Quizzy"` is a placeholder project name with original branding, colors, and shapes. Check trademark and domain availability before commercial use or distribution.

A full-stack, real-time multiplayer classroom and team quiz platform built with **FastAPI**, **Valkey 8** (`redis.asyncio`), **React 19**, **TypeScript**, **Tailwind CSS**, and **Docker**.

---

## Table of Contents
- [Features & Known Limitations](#features--known-limitations)
- [Tech Stack & Why](#tech-stack--why)
- [Architecture](#architecture)
- [Valkey Key Schema](#valkey-key-schema)
- [HTTP API Reference](#http-api-reference)
- [WebSocket Protocol & Close Codes](#websocket-protocol--close-codes)
- [Environment Variables](#environment-variables)
- [Local Development Setup](#local-development-setup)
- [Docker Compose Deployment](#docker-compose-deployment)
- [Phone Testing on LAN (with Security Notes)](#phone-testing-on-lan-with-security-notes)
- [Testing & Security Audits](#testing--security-audits)
- [Core Engineering Concepts](#core-engineering-concepts)
- [Troubleshooting](#troubleshooting)
- [Interview Questions & Answers (12)](#interview-questions--answers)
- [Learner Challenges (3)](#learner-challenges)
- [Dependency Licenses](#dependency-licenses)

---

## Features & Known Limitations

### Features
- **Host Builder & Live Controls:** 1–50 questions, 2–6 options per question, 5–120s timer, question reordering, `sessionStorage` draft auto-save, QR code + copyable join link (no tokens in URLs), live player connected/disconnected list, live `answer_progress` counter, early close, end early, and top-3 podium.
- **Mobile-First Accessible Player UI:** ≥56px tappable buttons with letter label + high-contrast color + distinct geometric shape (Circle, Triangle, Diamond, Square, Star, Hexagon), light/dark themes, `prefers-reduced-motion` support, polite `aria-live` announcements without per-second timer chatter, double-tap lock-in, and refresh-safe `sessionStorage` reconnection.
- **Server-Authoritative Engine:** Valkey `TIME` inside atomic Lua scripts enforces deadlines and calculates speed-bonus scoring (`500 + round(500 * remaining / limit)`). Duplicate submissions, late answers, and client-sent scores/timestamps are rejected or ignored.
- **Resilience & Hardening:** Reconnect `state_sync`, duplicate-token replacement (`4002`), host grace timer with atomic `host_left` CAS, startup `SIGKILL` recovery, atomic room cleanup with zero key leaks, CIDR-verified proxy IP extraction, per-IP rate limits (`429` + `Retry-After`), and WebSocket abuse disconnect (`4008`).

### Known Limitations
- **Single Uvicorn Worker (`--workers 1`):** Live WebSocket connections, per-IP socket counts, and active close/grace timers live in process memory. Horizontal multi-worker scaling requires adding Valkey Pub/Sub and distributed lock/timer coordination.
- **Latency Fairness:** Scoring uses server receipt time (`Valkey TIME`). Players on lower-latency connections have a small speed-bonus advantage over higher-RTT players.
- **Docker Desktop for Mac Single Gateway IP:** External LAN/host traffic reaches Nginx inside Docker Desktop's Linux VM with `$remote_addr` set to the VM gateway IP, so all phones share one rate-limit/socket bucket unless limits are raised.
- **Origin Header Scope:** Checking `Origin` blocks cross-site WebSocket hijacking in browsers; non-browser scripts can omit or spoof `Origin`, so room tokens remain the authentication boundary.
- **Kicking Out of Scope:** Hosts cannot kick individual players.

---

## Tech Stack & Why

| Layer | Choice | Why |
| :--- | :--- | :--- |
| Backend API & WS | **Python 3.12 + FastAPI + Uvicorn** | Clean async WebSockets, Pydantic v2 validation, crisp interview readability. |
| Authoritative Store | **Valkey 8 + `redis.asyncio` + Lua** | Sub-millisecond atomic state transitions, built-in `TIME` clock, TTL safety, zero SQL ORM complexity. |
| Frontend | **React 19 + Vite 8 + TypeScript + Tailwind v4** | Fast multi-stage static build, strict typed WS envelopes, responsive accessible UI. |
| Edge Proxy | **Nginx (`nginx:alpine`)** | Serves static SPA, terminates `/api` and `/ws` upgrades, overwrites `X-Forwarded-For` with `$remote_addr`. |
| Icons & QR | **`lucide-react` + `qrcode.react`** | Tree-shakable permissive (ISC) icons and client-side SVG QR generation. |
| Testing | **`pytest` + `httpx` + `websockets` + `vitest` + `@playwright/test`** | Real Valkey integration tests, mocked WS UI unit tests, and 4-context browser E2E. |

---

## Architecture

```mermaid
flowchart LR
    Browser["Host & Player Browsers / Phones"] -->|"HTTP /api & WS /ws"| Nginx["Nginx (frontend container :80)"]
    Nginx -->|"Overwrites X-Forwarded-For=$remote_addr, passes Origin"| FastAPI["FastAPI + Uvicorn (--workers 1 --no-proxy-headers)"]
    FastAPI -->|"Atomic Lua Scripts + Valkey TIME"| Valkey["Valkey 8 (internal quizzy_net)"]
    FastAPI -.->|"In-memory sockets & asyncio timers"| FastAPI
```

---

## Valkey Key Schema

All keys use `VALKEY_KEY_PREFIX` (default `quiz:`; tests use isolated `quiz_test:<uuid>:`).

| Key Pattern | Type | Purpose |
| :--- | :--- | :--- |
| `{prefix}rooms:active` | Set | Active/tracked room codes for `MAX_OPEN_ROOMS` and cleanup scans |
| `{prefix}rl:{scope}:{ip_hash}` | String | Atomic per-IP rate-limit counter (`create_room` / `join_room`) with short TTL |
| `{prefix}room:{code}:claim` | String | `SET NX EX` atomic lock claiming the 6-char room code |
| `{prefix}room:{code}:meta` | Hash | `title`, `status`, `host_token_hash`, `current_q`, `question_count`, `max_players`, `created_at_ms`, `last_activity_ms`, `finished_at_ms`, `q_opened_at_ms`, `q_deadline_ms`, `host_connected`, `host_disconnected_at_ms`, `ws_conn_count` |
| `{prefix}room:{code}:quiz` | String (JSON) | Serialized quiz questions, options, `correct_index`, and `time_limit_sec` |
| `{prefix}room:{code}:players` | Hash | `{player_id} -> JSON({player_id, nickname, norm_nickname, token_hash, joined_at_ms, connected, disconnected_at_ms})` |
| `{prefix}room:{code}:nicknames` | Set | `casefold(NFKC(nickname))` set ensuring unique nicknames |
| `{prefix}room:{code}:tokens` | Hash | `{hmac_token_hash} -> JSON({role, player_id})` |
| `{prefix}room:{code}:scores` | Hash | `{player_id} -> int` cumulative score (atomic `HINCRBY` in Lua) |
| `{prefix}room:{code}:times` | Hash | `{player_id} -> int` cumulative **correct-answer** elapsed ms (tie-breaker) |
| `{prefix}room:{code}:q:{idx}:answers` | Hash | `{player_id} -> JSON({option_index, points, elapsed_ms, is_correct, answered_at_ms})` |

---

## HTTP API Reference

All errors return a uniform envelope `{"error": {"code": "...", "message": "..."}}` with zero stack traces or Valkey internals.

- **`GET /api/health`** — Pings Valkey; returns `200 {"status": "ok", "valkey": "ok"}` or `503 SERVICE_UNAVAILABLE`.
- **`POST /api/rooms`** — Creates a room (`title` 1–120 chars; `1–50` questions, text 1–300 chars, `2–6` options 1–120 chars, `correct_index`, `time_limit_sec` 5–120s). Returns `201 {code, host_token, status, question_count}`. Rate-limited (`429` + `Retry-After`) and capped (`503 CAPACITY_EXCEEDED`).
- **`POST /api/rooms/{code}/join`** — Joins a `LOBBY` room with `{nickname}` (NFKC 1–20 chars, no control/invisible chars). Returns `200 {code, player_id, nickname, player_token, status}`. Errors: `404 ROOM_NOT_FOUND`, `409 GAME_ALREADY_STARTED`, `409 ROOM_FULL`, `409 NICKNAME_TAKEN`, `422 INVALID_NICKNAME`, `429 RATE_LIMITED`.
- **`GET /api/rooms/{code}`** — Public info only: `200 {exists, code, status, player_count}`.

---

## WebSocket Protocol & Close Codes

Endpoint: `/ws/rooms/{code}`

- **Handshake:** Validates `Origin` against `CORS_ORIGINS` (missing `Origin` rejected unless `ALLOW_MISSING_ORIGIN=true`). First frame within `WS_AUTH_TIMEOUT_SECONDS` (`5s`) must be `{"type": "auth", "token": "..."}`.
- **Client → Server:** `auth`, `start_game`, `next_question`, `close_question`, `end_game`, `submit_answer` (`question_index`, `option_index`; extra `score`/`timestamp` ignored).
- **Server → Client:**
  - `auth_ok`: `{role, room_code, status, player_id, nickname}`
  - `lobby_update`: `{player_count, host_connected, players}`
  - `presence_update`: `{host_connected, players}`
  - `state_sync`: `{room_code, status, host_connected, players, current_question_index, total_questions, current_question, correct_index, has_answered, answered_count, leaderboard}` (`correct_index` is `null` unless `QUESTION_CLOSED`; `answered_count` is `0` for non-hosts)
  - `question`: `{question_index, total_questions, text, options, time_limit_sec, remaining_ms}` *(no `correct_index`)*
  - `answer_ack`: `{"type": "answer_ack", "accepted": true}` *(to submitting player)*
  - `answer_progress`: `{"type": "answer_progress", "question_index", "answered_count", "total_players"}` *(sent to host only; never reveals option or correctness)*
  - `question_closed`: `{question_index, reason, correct_index, player_results}`
  - `leaderboard`: `{entries}`
  - `game_finished`: `{reason: "completed" | "host_ended" | "host_left", leaderboard}`
  - `error`: `{error: {code, message}}`

### Close Codes (Derived From Backend Source & Tested End-to-End)

| Code | Meaning / Trigger | Backend Location(s) | Test Proving It Against Real Backend | Frontend Auto-Reconnect & Token Behavior |
| :--- | :--- | :--- | :--- | :--- |
| `1001` | Slow/stalled socket dropped on `WS_SEND_TIMEOUT_SECONDS` | `backend/app/services/game_coordinator.py:548` | `test_slow_client_does_not_block_other_clients` (`StuckWebSocket` triggers `_drop_client` with `code == 1001` on real backend/Valkey) | Reconnects with exponential backoff + jitter; **keeps** stored token. |
| `1008` | Invalid/missing `Origin` (pre-accept HTTP `403`), `MAX_SOCKETS_PER_IP` (pre-accept HTTP `403`), or `MAX_CONNECTIONS_PER_ROOM` (`ROOM_CONNECTION_LIMIT`, post-accept WS `1008`) | `backend/app/ws/room_ws.py:122`, `134`, `204` | `test_max_open_rooms_max_connections_per_room_and_valkey_down_fail_closed` (`rcvd.code == 1008`), `test_origin_enforcement_and_allow_missing_origin`, `test_spoofed_xff_header_cannot_bypass_http_or_ws_limits` | Stops auto-reconnect; **keeps** stored token; shows policy/capacity error with manual retry. |
| `1013` | `RedisError` (`SERVICE_UNAVAILABLE` during auth or connection registration) | `backend/app/ws/room_ws.py:188`, `210` | `test_ws_close_codes_4004_room_not_found_and_1013_valkey_down` (`rcvd.code == 1013`) | Reconnects with slower backoff (`>= 2000ms` base) + jitter; **keeps** stored token. |
| `4001` | `AUTH_TIMEOUT`, invalid/malformed auth frame (`MALFORMED_MESSAGE`), `AUTH_REQUIRED`, or `UNAUTHORIZED` (bad/cross-room token or lobby eviction) | `backend/app/ws/room_ws.py:152`, `158`, `165`, `172`, `181-182` | `test_ws_auth_timeout_wrong_token_and_cross_room_token` (`rcvd.code == 4001` on timeout, malformed JSON, `AUTH_REQUIRED`, wrong & cross-room tokens) | Clears token & stops auto-reconnect **only** on `UNAUTHORIZED` / `AUTH_REQUIRED` / `MALFORMED_MESSAGE`; on `AUTH_TIMEOUT`, **keeps** token and auto-reconnects. |
| `4002` | `SESSION_REPLACED` (same token opened from a newer socket/tab) | `backend/app/services/game_coordinator.py:540` | `test_duplicate_socket_replaces_old_with_4002_without_false_disconnect` (`rcvd.code == 4002`) | Does **not** auto-reconnect (prevents tab ping-pong); **keeps** stored token; informs user session moved. |
| `4004` | `ROOM_NOT_FOUND` (room does not exist or expired) | `backend/app/ws/room_ws.py:181-182` | `test_ws_close_codes_4004_room_not_found_and_1013_valkey_down` (`rcvd.code == 4004`) | Clears stored token, stops auto-reconnect, shows room-not-found UI. |
| `4008` | `RATE_LIMITED` abuse cutoff (`WS_RATE_LIMIT_MAX_VIOLATIONS`) | `backend/app/ws/room_ws.py:259` | `test_ws_abuse_rate_limit_disconnects_with_4008` (`rcvd.code == 4008`) | Does **not** auto-reconnect; **keeps** stored token; displays rate-limit notice. |

---

## Environment Variables

Environment configuration is split into two files because Docker Compose interpolates `${...}` from `.env` next to `docker-compose.yml`, while `backend/.env` supplies application settings and secrets via `env_file` (and `pydantic-settings` locally).

### Root `.env` (Docker Compose Interpolation, from `.env.example`)
Optional for local defaults (`cp .env.example .env` when customizing host bind, port, or subnet):

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `BIND_HOST` | `127.0.0.1` | Host IP bound by Nginx (`frontend`); set `0.0.0.0` for LAN demos |
| `FRONTEND_PORT` | `3000` | Host port published by Nginx (`frontend`) |
| `COMPOSE_SUBNET` | `172.30.240.0/28` | Fixed narrow Compose bridge subnet |

*(Note: `docker-compose.dev.yml` also reads optional `VALKEY_PORT`, default `6380`, if set in root `.env`.)*

### `backend/.env` (Application Settings & Secrets, from `backend/.env.example`)
Required: copy `backend/.env.example` to `backend/.env` and generate `TOKEN_HASH_SECRET` (`openssl rand -hex 32`).

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `TOKEN_HASH_SECRET` | *(required, ≥32 chars)* | HMAC-SHA256 secret for room/player token hashing (`openssl rand -hex 32`) |
| `IP_HASH_SECRET` | *(optional, ≥32 chars)* | Separate secret for IP hashing (defaults to domain-separated subkey from `TOKEN_HASH_SECRET`) |
| `VALKEY_PORT` | `6380` | Host port reference for local Valkey dev config (avoids `6379`) |
| `VALKEY_URL` / `VALKEY_TEST_URL` | `redis://127.0.0.1:6380/0` & `/1` | Valkey DBs for runtime & tests |
| `VALKEY_KEY_PREFIX` | `quiz:` | Key namespace prefix |
| `APP_HOST` / `APP_PORT` | `127.0.0.1` / `8000` | Local Uvicorn bind address & port (avoids `8080`) |
| `CORS_ORIGINS` | `["http://127.0.0.1:3000","http://localhost:3000"]` | Explicit HTTP CORS & WebSocket `Origin` allow-list (never `*`) |
| `ALLOW_MISSING_ORIGIN` | `false` | Rejects missing `Origin` unless `true` |
| `TRUST_PROXY_HEADERS` / `TRUSTED_PROXY_CIDRS` | `false` / `["127.0.0.1/32","::1/128"]` | Honours `X-Forwarded-For` only when `true` AND peer is inside CIDRs (`docker-compose.yml` sets `true` + `COMPOSE_SUBNET`) |
| `MAX_PLAYERS_PER_ROOM` / `ROOM_TTL_SECONDS` | `50` / `21600` | Lobby capacity & 6h key safety TTL |
| `RECONNECT_GRACE_SECONDS` | `60.0` | Host disconnect grace & LOBBY player eviction grace |
| `FINISHED_ROOM_RETENTION_SECONDS` / `ABANDONED_ROOM_IDLE_SECONDS` / `CLEANUP_INTERVAL_SECONDS` | `600` / `1800` / `30.0` | Cleanup retention/idle windows & scan interval |
| `RATE_LIMIT_CREATE_MAX` / `RATE_LIMIT_CREATE_WINDOW_SECONDS` | `20` / `3600` | Room creations per hashed IP per window |
| `RATE_LIMIT_JOIN_MAX` / `RATE_LIMIT_JOIN_WINDOW_SECONDS` | `120` / `60` | Join requests per hashed IP per window |
| `MAX_OPEN_ROOMS` / `MAX_CONNECTIONS_PER_ROOM` / `MAX_SOCKETS_PER_IP` | `200` / `100` / `100` | Global room cap, per-room WS cap, per-IP WS cap |
| `WS_AUTH_TIMEOUT_SECONDS` / `WS_MAX_MESSAGE_BYTES` | `5.0` / `4096` | Auth handshake timeout & max WS frame size |
| `WS_RATE_LIMIT_MAX_MESSAGES` / `WS_RATE_LIMIT_WINDOW_SECONDS` / `WS_RATE_LIMIT_MAX_VIOLATIONS` | `15` / `5.0` / `3` | Per-socket sliding window & `4008` abuse cutoff |
| `WS_SEND_TIMEOUT_SECONDS` | `2.0` | Per-socket broadcast timeout (`1001` drop on stall) |

---

## Local Development Setup

### 1. Create `backend/.env` (Required) and Root `.env` (Optional)
From the **repository root**:
```bash
cp backend/.env.example backend/.env
openssl rand -hex 32   # paste into TOKEN_HASH_SECRET in backend/.env

# Optional: only if overriding BIND_HOST, FRONTEND_PORT, or COMPOSE_SUBNET for Docker Compose
cp .env.example .env
```

### 2. Start Local Valkey (Dev Override)
Because `docker-compose.yml` does **not** publish Valkey or the backend to the host, use `docker-compose.dev.yml` when running `pytest` or `uvicorn` directly on your host:
```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --wait valkey
```

### 3. Install Backend & Frontend Dependencies
From the **repository root**:
```bash
uv venv --python 3.12 backend/.venv
uv pip install --python backend/.venv/bin/python -r backend/requirements-dev.txt
cd frontend && npm ci && cd ..
```

### 4. Run Backend + Frontend Dev Servers
Terminal 1 (`backend/`):
```bash
cd backend
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1 --no-proxy-headers
```
Terminal 2 (`frontend/`):
```bash
cd frontend
npm run dev
```
Open `http://localhost:3000`.

### 5. Quick `curl`, Smoke, Chaos & Load Scripts
```bash
# Health check
curl -s http://127.0.0.1:8000/api/health

# Create room
curl -s -X POST http://127.0.0.1:8000/api/rooms \
  -H "Content-Type: application/json" \
  -d '{"title":"Sample Quiz","questions":[{"text":"2+2?","options":["3","4"],"correct_index":1,"time_limit_sec":20}]}'

# Join room (replace ABCDEF)
curl -s -X POST http://127.0.0.1:8000/api/rooms/ABCDEF/join \
  -H "Content-Type: application/json" \
  -d '{"nickname":"Alice"}'

# Scripts against running backend (repo root)
backend/.venv/bin/python scripts/smoke_game.py --base-url http://127.0.0.1:8000
backend/.venv/bin/python scripts/chaos_game.py --base-url http://127.0.0.1:8000
backend/.venv/bin/python scripts/load_test.py --rooms 5 --players 10 --questions 3 --base-url http://127.0.0.1:8000
```

---

## Docker Compose Deployment

`docker-compose.yml` starts `valkey` (with healthcheck), `backend` (`depends_on: valkey: condition: service_healthy`), and `frontend` (Nginx). Only `frontend` is published to `${BIND_HOST:-127.0.0.1}:${FRONTEND_PORT:-3000}:80`; `valkey` and `backend` stay private on `${COMPOSE_SUBNET:-172.30.240.0/28}`.

From the **repository root** (after creating `backend/.env` with `TOKEN_HASH_SECRET`, and optionally copying `.env.example` to `.env` if customizing `BIND_HOST`, `FRONTEND_PORT`, or `COMPOSE_SUBNET`):
```bash
docker compose up -d --build
```
Verify:
```bash
curl -s http://127.0.0.1:3000/api/health
```
Open `http://localhost:3000` (or `http://127.0.0.1:3000`).

---

## Phone Testing on LAN (with Security Notes)

1. Find your machine's LAN IP (e.g. `192.168.1.42`).
2. Create or update **root `.env`** (`cp .env.example .env`) so Docker Compose binds Nginx on all interfaces:
   ```env
   BIND_HOST=0.0.0.0
   ```
3. Update **`backend/.env`** so FastAPI accepts the LAN Origin:
   ```env
   CORS_ORIGINS=["http://127.0.0.1:3000","http://localhost:3000","http://192.168.1.42:3000"]
   ```
   *(Classroom / Docker Desktop for Mac note: On Docker Desktop for Mac, all phones arrive at Nginx from the VM gateway IP, so Nginx sets `X-Forwarded-For` to that single IP. Raise `RATE_LIMIT_CREATE_MAX`, `RATE_LIMIT_JOIN_MAX`, and `MAX_SOCKETS_PER_IP` in `backend/.env` to accommodate a full classroom.)*
4. Rebuild/restart the stack (`docker compose up -d --build`) and allow incoming TCP on port `3000` in your OS firewall for your local Wi-Fi network only.
5. Open `http://192.168.1.42:3000` on your laptop, create a room, and scan the QR code from phones on the same Wi-Fi.
6. **Security warning:** Plain HTTP/WS (`http://` / `ws://`) is for **local/LAN demos only**. Never expose this stack to the public internet without terminating **TLS (`https://` / `wss://`)** in front of Nginx. When done, set `BIND_HOST=127.0.0.1` in root `.env` (or remove root `.env`) and restart.

---

## Testing & Security Audits

```bash
# 1. Backend tests (requires local Valkey on 127.0.0.1:6380 via docker-compose.dev.yml)
cd backend && .venv/bin/pytest -v

# 2. Backend dependency vulnerability audit
cd backend && .venv/bin/pip-audit -r requirements-dev.txt

# 3. Frontend unit & component tests (Vitest + Testing Library)
cd frontend && npm test

# 4. Frontend production typecheck + build + audit
cd frontend && npm run build && npm audit

# 5. Optional Playwright 1-host 3-player browser E2E (one-time ~192 MB Chromium download)
#    Uses an isolated VALKEY_KEY_PREFIX and cleans up after itself.
cd frontend && npx playwright install chromium && npm run test:e2e
```

---

## Core Engineering Concepts
- **Race Conditions & Atomic Operations:** Concurrent answer submissions, simultaneous question closes (`timeout`, `all_answered`, `host_closed`), `host_left` vs reconnect, and room cleanup all execute as single-threaded Valkey Lua scripts (`EVAL` / `EVALSHA`) using Valkey `TIME`. Exactly one CAS caller wins; losers receive `NOOP`.
- **Server-Authoritative State:** Question timers, answer deadlines (`now_ms <= deadline_ms`), scoring, and tie-breaks live solely on the server. Clients receive `remaining_ms` for display only and never see `correct_index` before `QUESTION_CLOSED`.
- **Reconnection & `state_sync`:** Tokens in `sessionStorage` let players/hosts survive page reloads and transient drops. Upon re-authenticating, `state_sync` hydrates exact status, remaining time, whether the player already answered, and resets the client's stale-question guard.

---

## Troubleshooting
- **App refuses to start (`TOKEN_HASH_SECRET`):** Copy `backend/.env.example` to `backend/.env` and set a ≥32-char secret from `openssl rand -hex 32`.
- **WebSocket closes immediately with `1008`:** Check that the browser URL origin (`http://localhost:3000`, `http://127.0.0.1:3000`, or LAN origin) is listed in `CORS_ORIGINS` in `backend/.env`.
- **`429 Too Many Requests` in a classroom or Docker for Mac:** Multiple devices share one NAT/gateway IP; raise `RATE_LIMIT_JOIN_MAX` and `MAX_SOCKETS_PER_IP` in `backend/.env`.
- **`pytest` connection refused on `127.0.0.1:6380`:** Start Valkey with `docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --wait valkey`.

---

## Interview Questions & Answers

1. **Why use Valkey Lua scripts instead of Python `asyncio.Lock` + multiple Redis calls?**
   An in-process lock wouldn't make multi-key Valkey updates atomic across a crash or external clients; Lua executes atomically inside Valkey's single-threaded event loop, checking `status`, `deadline_ms`, and `HEXISTS` together with `HSET`/`HINCRBY`.
2. **Why use Valkey `TIME` inside Lua instead of `time.monotonic()` in Python?**
   `time.monotonic()` is process-local and vanishes on `SIGKILL` or restart. Valkey `TIME` gives one shared clock across scripts and survives server restarts.
3. **Why not use a Redis `ZSET` for the leaderboard?**
   `ZSET` breaks equal float scores lexicographically by member name rather than cumulative answer time. With `MAX_PLAYERS_PER_ROOM=50`, sorting exact integer hashes in Python avoids float precision issues and keeps tie-breaking (`score DESC, correct_time_ms ASC, nickname ASC`) exact.
4. **How do you prevent duplicate question-close broadcasts when timeout, `all_answered`, and `host_closed` fire at once?**
   `CLOSE_QUESTION_LUA` performs an atomic compare-and-set (`QUESTION_OPEN -> QUESTION_CLOSED`). Only the caller receiving `"OK"` broadcasts `question_closed` and `leaderboard`.
5. **What happens if the FastAPI server receives `SIGKILL` mid-question?**
   On startup, `scan_rooms_for_recovery()` resets stale `ws_conn_count`/`host_connected` flags, closes any question whose Valkey `q_deadline_ms` passed during downtime, and re-arms asyncio close timers for remaining open questions.
6. **Why overwrite `X-Forwarded-For` with `$remote_addr` in Nginx AND check `TRUSTED_PROXY_CIDRS` in FastAPI?**
   Using `$proxy_add_x_forwarded_for` preserves client-spoofed headers; overwriting with `$remote_addr` strips them at Nginx, while `TRUSTED_PROXY_CIDRS` ensures FastAPI ignores forwarded headers if accessed directly.
7. **Why run Uvicorn with `--no-proxy-headers`?**
   Uvicorn enables `ProxyHeadersMiddleware` for `127.0.0.1` by default, which rewrites `request.client.host` from `X-Forwarded-For` before FastAPI runs; `--no-proxy-headers` keeps our `TRUST_PROXY_HEADERS` + CIDR logic authoritative.
8. **Why store tokens in `sessionStorage` instead of `localStorage` or URL query parameters?**
   Tokens in URLs leak into browser history, referrer headers, and logs. `sessionStorage` survives page refreshes in one tab, clears on tab close, and avoids cross-tab replacement fights (`4002`).
9. **When do you clear a stored token on WebSocket close vs keep it?**
   Only on definite invalid-token (`4001` with `UNAUTHORIZED`) or `4004` (`ROOM_NOT_FOUND`). On `AUTH_TIMEOUT`, `1006`, `1001`, or `1013`, we keep the token so backoff reconnects succeed.
10. **How do you stop one slow WebSocket client from stalling an entire room broadcast?**
    `GameCoordinator._broadcast` sends concurrently via `asyncio.gather` with `WS_SEND_TIMEOUT_SECONDS` per socket and drops stalled sockets with close code `1001`.
11. **Why NFKC-normalize and `casefold()` nicknames while blocking zero-width characters?**
    Prevents homoglyph/full-width duplicates (`Alice` vs `Ａｌｉｃｅ`) and invisible spoofing (`Alice\u200b`).
12. **What breaks if you scale this Step 2/3 backend to `--workers 4` without further changes?**
    WebSocket connection registries and deadline/grace `asyncio.Task`s live in process memory, so broadcasts and timers would be split across workers. You would add Valkey Pub/Sub for room fan-out and distributed leader/timer coordination.

---

## Learner Challenges
1. **Multi-Worker Fan-Out:** Add Valkey Pub/Sub (`PUBLISH` / `SUBSCRIBE`) in `GameCoordinator` so `--workers 2+` can broadcast across workers without dropping cross-worker clients.
2. **Per-Question Option Distribution Chart:** Track anonymized per-option counts (`option_counts: list[int]`) in `QuestionClosedMessage` (revealed **only** after `QUESTION_CLOSED`) and render a bar chart on the Host reveal screen.
3. **Host Live Question Skip / Timer Extension:** Add an authenticated host WS command `extend_time` (`+10s`) that atomically updates `q_deadline_ms` in Valkey and re-schedules the coordinator timer + broadcasts updated `remaining_ms`.

---

## Dependency Licenses

### Backend (`backend/requirements.txt` & `backend/requirements-dev.txt`)
- `fastapi==0.165.2` (MIT)
- `pydantic==2.14.4` (MIT)
- `pydantic-settings==2.16.4` (MIT)
- `redis==8.2.0` (MIT)
- `uvicorn[standard]==0.55.0` (BSD-3-Clause)
- `httpx==0.29.0` (BSD-3-Clause)
- `pip-audit==2.10.1` (Apache-2.0)
- `pytest==9.2.0` (MIT)
- `pytest-asyncio==1.5.0` (Apache-2.0)
- `websockets==17.4` (BSD-3-Clause)

### Frontend (`frontend/package.json`)
- `react@19.3.1`, `react-dom@19.3.1` (MIT)
- `lucide-react@1.88.0` (ISC)
- `qrcode.react@4.2.0` (ISC)
- `@tailwindcss/vite@4.3.5`, `tailwindcss@4.3.5` (MIT)
- `@vitejs/plugin-react@6.3.1` (MIT; pulls in `vite@8.4.1`, MIT)
- `typescript@7.0.2` (Apache-2.0)
- `@types/react@19.3.3`, `@types/react-dom@19.3.0` (MIT)
- `vitest@5.1.2`, `@testing-library/react@16.3.3`, `@testing-library/jest-dom@8.0.0`, `@testing-library/user-event@14.6.14`, `jsdom@31.0.1` (MIT)
- `@playwright/test@1.65.2` (Apache-2.0)

### Containers
- `valkey/valkey:8-alpine` (Valkey: BSD-3-Clause)
- `python:3.12-slim` (PSF)
- `node:22-alpine` (build stage only, MIT) / `nginx:alpine` (2-clause BSD)
