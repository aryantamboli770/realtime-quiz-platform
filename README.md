# Project 08: Real-Time Multiplayer Quiz Platform (Step 2 — Resilience, Recovery & Hardening)

FastAPI + WebSocket real-time multiplayer quiz backend powered by **Valkey 8** (`redis.asyncio`), with WebSocket reconnection, restart recovery, atomic room cleanup, IP/socket abuse limits, and concurrency/load verification.

> **Single-Worker Note:** Step 2 continues to run as a **single Uvicorn worker** (`--workers 1`), because live WebSocket connections and deadline/grace timers live in process memory (with startup recovery restoring open Valkey timers after a restart).

---

## Project Layout

```text
.
├── docker-compose.yml          # Local Valkey 8 service (127.0.0.1:6380 by default)
├── PROJECT_RULES.md            # Project constraints, stack, and 3-step roadmap
├── README.md                   # Setup, run instructions, close codes, and limitations
├── docs/
│   └── DECISIONS.md            # Architectural rationale & trade-offs
├── scripts/
│   ├── smoke_game.py           # 3-player happy-path WS smoke script
│   ├── chaos_game.py           # Mid-game disconnect/reconnect chaos script
│   └── load_test.py            # N-rooms x M-players concurrent load benchmark
└── backend/
    ├── .env.example            # Environment template (copy to backend/.env)
    ├── pytest.ini              # Pytest configuration
    ├── requirements.txt        # Pinned runtime dependencies
    ├── requirements-dev.txt    # Pinned runtime + test/audit dependencies
    ├── app/
    │   ├── main.py             # FastAPI app factory, lifespan startup recovery & cleanup
    │   ├── core/               # Settings, errors, logging, security, Valkey client
    │   ├── models/             # Pydantic v2 schemas & WS protocol models
    │   ├── services/           # Lua scripts, scoring, room service, game coordinator
    │   ├── routers/            # HTTP endpoints (/api/health, /api/rooms)
    │   └── ws/                 # WebSocket endpoint (/ws/rooms/{code})
    └── tests/                  # Unit, integration, recovery, abuse, and concurrency tests
```

---

## Quick Start (Fresh Developer Setup)

### 1. Prerequisites
- Python **3.12** (and [`uv`](https://docs.astral.sh/uv/) or `venv` + `pip`)
- Docker & Docker Compose (for local Valkey 8)
- `openssl` (for secret generation)

### 2. Start Valkey 8
From the **repository root** (defaults to `127.0.0.1:6380` so ports `5432`, `6379`, and `8080` remain untouched):

```bash
docker compose up -d --wait
```

### 3. Create `backend/.env` and Generate Secrets
**Important:** You must create `backend/.env` from `backend/.env.example` and generate `TOKEN_HASH_SECRET` (minimum 32 characters). The application refuses to start without it. You may optionally generate a separate `IP_HASH_SECRET` as well (otherwise a domain-separated subkey derived from `TOKEN_HASH_SECRET` is used).

From the **repository root**:

```bash
cp backend/.env.example backend/.env
openssl rand -hex 32   # paste into TOKEN_HASH_SECRET in backend/.env
openssl rand -hex 32   # optional: paste into IP_HASH_SECRET in backend/.env
```

### 4. Create Virtual Environment & Install Pinned Dependencies
From the **repository root**:

```bash
uv venv --python 3.12 backend/.venv
uv pip install --python backend/.venv/bin/python -r backend/requirements-dev.txt
```

### 5. Run the Backend Server
From the **`backend/`** directory (`--workers 1` and `--no-proxy-headers` so Uvicorn does not override peer IPs before `TRUST_PROXY_HEADERS` / `TRUSTED_PROXY_CIDRS` validation):

```bash
cd backend
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1 --no-proxy-headers
```

Verify health:

```bash
curl -s http://127.0.0.1:8000/api/health
```

Expected output:

```json
{"status":"ok","valkey":"ok"}
```

### 6. Quick `curl`, Smoke, Chaos & Load Checks

Create a room (`POST /api/rooms`):

```bash
curl -s -X POST http://127.0.0.1:8000/api/rooms \
  -H "Content-Type: application/json" \
  -d '{
    "title": "Sample Quiz",
    "questions": [
      {
        "text": "What is 2 + 2?",
        "options": ["3", "4", "5"],
        "correct_index": 1,
        "time_limit_sec": 20
      }
    ]
  }'
```

Join a room (`POST /api/rooms/{code}/join`, replacing `ABCDEF` with the returned `code`):

```bash
curl -s -X POST http://127.0.0.1:8000/api/rooms/ABCDEF/join \
  -H "Content-Type: application/json" \
  -d '{"nickname": "Alice"}'
```

From the **repository root** against the running server:

```bash
# Happy-path 3-player game
backend/.venv/bin/python scripts/smoke_game.py --base-url http://127.0.0.1:8000

# Mid-game disconnect/reconnect chaos game
backend/.venv/bin/python scripts/chaos_game.py --base-url http://127.0.0.1:8000

# Multi-room concurrent load test (same-machine benchmark)
backend/.venv/bin/python scripts/load_test.py --rooms 5 --players 10 --questions 3 --base-url http://127.0.0.1:8000
```

---

## Running Tests & Security Audit

Ensure Valkey 8 is running (`docker compose up -d --wait` from repo root). Tests use `VALKEY_TEST_URL` (default `redis://127.0.0.1:6380/1`) with an isolated per-test key prefix.

From **`backend/`**:

```bash
.venv/bin/pytest -v
.venv/bin/pip-audit -r requirements-dev.txt
```

---

## API & WebSocket Protocol Reference

### HTTP Endpoints
- `GET /api/health` — Checks Valkey `PING`.
- `POST /api/rooms` — Host creates a room (`1–50` questions, `2–6` options, `5–120s` limit); returns `{code, host_token, status, question_count}`. Rate-limited per hashed client IP (`429` + `Retry-After`) and capped by `MAX_OPEN_ROOMS` (`503 CAPACITY_EXCEEDED`).
- `POST /api/rooms/{code}/join` — Player joins a `LOBBY` room with `{nickname}`; returns `{code, player_id, nickname, player_token, status}`. Rate-limited per hashed client IP (`429` + `Retry-After`).
- `GET /api/rooms/{code}` — Public room status `{exists, code, status, player_count}`.

### WebSocket `/ws/rooms/{code}`
- **Origin & IP caps:** Enforces `Origin` against `CORS_ORIGINS` (missing `Origin` rejected unless `ALLOW_MISSING_ORIGIN=true`). Enforces `MAX_SOCKETS_PER_IP` and `MAX_CONNECTIONS_PER_ROOM`.
- **Auth & sync:** First frame within `WS_AUTH_TIMEOUT_SECONDS` (`5s`) must be `{"type": "auth", "token": "..."}`. Server sends `auth_ok`, `lobby_update` (if `LOBBY`) or `question` (if `QUESTION_OPEN`), and `state_sync` (full current state: `status`, `host_connected`, `players`, `current_question` with `remaining_ms` and no `correct_index` when open, `correct_index` only when `QUESTION_CLOSED`, `has_answered`, `leaderboard`).
- **Client messages:** `auth`, `start_game`, `next_question`, `close_question`, `end_game`, `submit_answer`.
- **Server messages:** `auth_ok`, `lobby_update`, `presence_update`, `state_sync`, `question`, `answer_ack` (`{"type":"answer_ack","accepted":true}`), `question_closed`, `leaderboard`, `game_finished` (`completed` / `host_ended` / `host_left`), `error`.

### WebSocket Close Codes (Expected Frontend Behavior)

| Close Code | Trigger / Meaning | Expected Frontend Behavior |
| :--- | :--- | :--- |
| `1001` | Slow/stuck socket dropped on `WS_SEND_TIMEOUT_SECONDS`, or server shutting down | Attempt automatic reconnect with exponential backoff using stored token. |
| `1008` | Policy rejection: disallowed/missing `Origin`, `MAX_SOCKETS_PER_IP`, or `MAX_CONNECTIONS_PER_ROOM` exceeded | Do **not** tight-loop reconnect; display connection rejected/busy message. |
| `1013` | Backing Valkey store unavailable during WS handshake/registration | Retry with exponential backoff and show temporary service unavailable notice. |
| `4001` | `AUTH_TIMEOUT`, `AUTH_REQUIRED`, malformed auth payload, or `UNAUTHORIZED` (invalid token or evicted lobby player) | Stop reconnecting with that token; prompt user to rejoin (`POST /api/rooms/{code}/join`) if still in lobby. |
| `4002` | `SESSION_REPLACED`: another socket authenticated with the same token | Do **not** auto-reconnect (prevents tab ping-pong); inform user session moved to newer tab. |
| `4004` | `ROOM_NOT_FOUND`: room does not exist or expired/cleaned up | Stop reconnecting and return user to the join/home screen. |
| `4008` | Rate-limit abuse disconnect after exceeding `WS_RATE_LIMIT_MAX_VIOLATIONS` | Stop auto-reconnecting and warn user about message rate limit. |

---

## Configuration Notes & Known Limitations

- **Classroom / Shared NAT IP:** A classroom or school behind a single public IP shares the same per-IP limits. Raise these variables in `backend/.env` for classroom deployments:
  - `RATE_LIMIT_CREATE_MAX` (default `20` per `RATE_LIMIT_CREATE_WINDOW_SECONDS=3600`)
  - `RATE_LIMIT_JOIN_MAX` (default `120` per `RATE_LIMIT_JOIN_WINDOW_SECONDS=60`)
  - `MAX_SOCKETS_PER_IP` (default `100`)
- **Reverse Proxies:** `X-Forwarded-For` is ignored unless `TRUST_PROXY_HEADERS=true` **and** the immediate TCP peer IP falls inside `TRUSTED_PROXY_CIDRS` (for both HTTP and WebSocket handshakes).
- **Valkey Outage Behavior:** Rate-limited HTTP endpoints (`POST /api/rooms`, `POST /api/rooms/{code}/join`) and WebSocket registration **fail closed** (`503 SERVICE_UNAVAILABLE` / WS `1013`) if Valkey is unreachable, rather than bypassing rate limits or accepting unpersisted state.
- **Single Worker & Latency Fairness:** Live sockets and close/grace timers reside in one Uvicorn worker process (startup recovery re-arms timers after crashes). Scoring uses Valkey `TIME` on server receipt, so lower-latency clients retain a small speed-bonus advantage.
