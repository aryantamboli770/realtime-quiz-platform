# Project 08: Real-Time Multiplayer Quiz Platform (Step 1 — Core Engine)

FastAPI + WebSocket real-time multiplayer quiz backend powered by **Valkey 8** (`redis.asyncio`).

> **Step 1 Note:** Step 1 supports a **single Uvicorn worker only** (`--workers 1`), because live WebSocket connections and question close timers live in process memory.

---

## Project Layout

```text
.
├── docker-compose.yml          # Local Valkey 8 service (127.0.0.1:6380 by default)
├── PROJECT_RULES.md            # Project constraints, stack, and 3-step roadmap
├── README.md                   # Setup and run instructions
├── docs/
│   └── DECISIONS.md            # Architectural rationale & trade-offs
└── backend/
    ├── .env.example            # Environment template (copy to backend/.env)
    ├── pytest.ini              # Pytest configuration
    ├── requirements.txt        # Pinned runtime dependencies
    ├── requirements-dev.txt    # Pinned runtime + test/audit dependencies
    ├── app/
    │   ├── main.py             # FastAPI app factory & lifespan
    │   ├── core/               # Settings, errors, logging, security, Valkey client
    │   ├── models/             # Pydantic v2 schemas & WS protocol models
    │   ├── services/           # Lua scripts, scoring, room service, game coordinator
    │   ├── routers/            # HTTP endpoints (/api/health, /api/rooms)
    │   └── ws/                 # WebSocket endpoint (/ws/rooms/{code})
    └── tests/                  # Integration, security, scoring, and concurrency tests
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
**Important:** You must create `backend/.env` from `backend/.env.example` and generate `TOKEN_HASH_SECRET` (minimum 32 characters). The application refuses to start without it.

From the **repository root**:

```bash
cp backend/.env.example backend/.env
```

Generate a 64-character secret using `openssl`:

```bash
openssl rand -hex 32
```

Open `backend/.env` and set `TOKEN_HASH_SECRET=<paste-generated-hex-here>`.

### 4. Create Virtual Environment & Install Pinned Dependencies
From the **repository root**:

```bash
uv venv --python 3.12 backend/.venv
uv pip install --python backend/.venv/bin/python -r backend/requirements-dev.txt
```

### 5. Run the Backend Server
From the **`backend/`** directory (single worker only in Step 1):

```bash
cd backend
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Verify health:

```bash
curl -s http://127.0.0.1:8000/api/health
```

Expected output:

```json
{"status":"ok","valkey":"ok"}
```

### 6. Quick `curl` & Smoke-Game Check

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

Run the 3-player end-to-end WebSocket smoke script from the **repository root** against the running server:

```bash
backend/.venv/bin/python scripts/smoke_game.py --base-url http://127.0.0.1:8000
```

---

## Running Tests & Security Audit

Ensure Valkey 8 is running (`docker compose up -d --wait` from repo root). Tests use `VALKEY_TEST_URL` (default `redis://127.0.0.1:6380/1`) with an isolated per-test key prefix.

From **`backend/`**:

```bash
.venv/bin/pytest -v
```

Run dependency vulnerability audit from **`backend/`**:

```bash
.venv/bin/pip-audit -r requirements-dev.txt
```

---

## API & WebSocket Summary

### HTTP Endpoints
- `GET /api/health` — Checks Valkey `PING`.
- `POST /api/rooms` — Host creates a room with `{title, questions[]}` (`1–50` questions, `2–6` options, `5–120s` limit); returns `{code, host_token, status, question_count}`.
- `POST /api/rooms/{code}/join` — Player joins a `LOBBY` room with `{nickname}`; returns `{code, player_id, nickname, player_token, status}`.
- `GET /api/rooms/{code}` — Public room status `{exists, code, status, player_count}`.

### WebSocket `/ws/rooms/{code}`
- Enforces `Origin` against `CORS_ORIGINS` (missing `Origin` rejected unless `ALLOW_MISSING_ORIGIN=true`).
- First frame within `5s` must be `{"type": "auth", "token": "..."}`.
- **Client messages:** `auth`, `start_game`, `next_question`, `close_question`, `end_game`, `submit_answer`.
- **Server messages:** `auth_ok`, `lobby_update`, `question` (no `correct_index`, includes display-only `remaining_ms`), `answer_ack` (`{"type":"answer_ack","accepted":true}`), `question_closed`, `leaderboard`, `game_finished`, `error`.
