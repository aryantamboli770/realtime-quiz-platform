# Project 08: Real-Time Multiplayer Quiz Platform — Project Rules

## Context & Goal
Part of a developer projects pack for students. Every component must work end to end, be secure, readable, and explainable in technical interviews. Prioritize quality, correctness, and clarity over speed or feature count.

---

## 3-Step Plan
1. **Step 1 — Core Engine (Backend Only)** *(completed)*
   - FastAPI + WebSocket real-time quiz engine backed by Valkey 8 (`redis-py` async).
   - Room creation, player join, token auth, state machine, server-side scoring, atomic answer submission, live leaderboard, and comprehensive integration tests against real Valkey.
2. **Step 2 — Resilience, Recovery & Hardening** *(completed)*
   - Reconnection, disconnect handling, restart recovery, TTL/cleanup, rate limits, concurrency and load tests.
3. **Step 3 — Frontend, Docker & Real-Device Testing** *(current)*
   - Web frontend, full Docker setup, complete documentation, and real-device end-to-end testing.

---

## Engineering Rules
- **No shortcuts:** No hardcoded secrets, TODOs, placeholders, mock features, or fake data.
- **Dependencies:** Use latest stable, maintained, pinned dependencies (`==`). No GPL/AGPL licenses. Run `pip-audit` and verify clean output.
- **Simplicity & Rationale:** No overengineering. Document the *WHY* for key architectural and trade-off decisions in `docs/DECISIONS.md`.
- **Verification:** Never claim something works or a test passed unless it was actually run after the final edit; show exact commands and outputs.
- **Test Integrity:** Never weaken, skip, or delete a test to make it pass.
- **Safety:** Ask before running destructive commands.
- **Port & Container Hygiene:** Another project on this machine uses ports `5432`, `6379`, and `8080`. Use other host ports (configurable via environment variables, e.g., `VALKEY_PORT=6380`, `APP_PORT=8000`), bind to `127.0.0.1`, and do not use a fixed `container_name` in `docker-compose.yml`.
- **Secrets Setup:** `README.md` must clearly state that `backend/.env` must be created from `backend/.env.example` and generate `TOKEN_HASH_SECRET` using `openssl rand -hex 32`.
- **Single Worker (Step 1):** Step 1 runs with a single Uvicorn worker because live WebSocket connections and close timers live in process memory.
- **Module Registration:** Register every model/module on every entry point so CLI, app, and tests never crash due to unimported/unregistered models.

---

## Tech Stack
- **Language / Runtime:** Python 3.12
- **API / ASGI:** FastAPI, Uvicorn
- **Validation / Config:** Pydantic v2 + `pydantic-settings`
- **Data Store:** Valkey 8 via `redis-py` (`redis.asyncio`) — `docker-compose.yml` for local Valkey only. No Postgres, no user accounts.
- **Testing & Audit:** `pytest`, `pytest-asyncio`, `httpx`, `websockets`, `pip-audit`

---

## Project Structure
```text
.
├── .gitignore
├── PROJECT_RULES.md
├── README.md
├── docker-compose.yml
├── docs/
│   └── DECISIONS.md
└── backend/
    ├── .env.example
    ├── requirements.txt
    ├── requirements-dev.txt
    ├── app/
    │   ├── main.py
    │   ├── core/
    │   ├── models/
    │   ├── services/
    │   ├── routers/
    │   └── ws/
    └── tests/
```

---

## Core Domain & Security Requirements (Step 1)
- **Quiz & Room Creation:** Title + 1–50 questions; question text max 300 chars; 2–6 options (max 120 chars each); exactly 1 correct option; time limit 5–120s.
- **Room Codes:** 6 chars from an unambiguous alphabet (`23456789ABCDEFGHJKMNPQRSTUVWXYZ`, excluding `0/O/1/I/L`), generated with `secrets`, claimed atomically (`SET NX`), retried on collision.
- **Auth & Tokens:** Host receives `host_token`; players join with unique trimmed nickname (1–20 chars, no control characters) and receive `player_token`. Tokens are 32+ random bytes; only cryptographic hashes (SHA-256 / HMAC) are stored; tokens never appear in URLs or logs.
- **Lobby & State Machine:** Max 50 players per room (configurable). Joining closes once game starts. Kicking is out of scope. State machine: `LOBBY -> QUESTION_OPEN -> QUESTION_CLOSED -> ... -> FINISHED`. Only host can start, advance, close early, or end early.
- **Gameplay & Scoring:** Question closes when server deadline passes, all connected players answer, or host closes it. Correct answer is never sent to players before `QUESTION_CLOSED`. Score = `round(500 + 500 * (remaining_time / time_limit))` for correct answers (using server monotonic receive time), `0` otherwise. Client timestamps/scores ignored. Atomic one-answer-per-player-per-question enforcement. Leaderboard ranked by score DESC, cumulative answer time ASC, nickname ASC, derived from the same atomically updated data.
- **Security & Privacy:** WebSocket `Origin` header checked against env allow-list; explicit CORS allow-list (never `*`). Cross-room and privilege boundaries enforced. Consistent error payload `{"error": {"code", "message"}}` with no stack traces or Valkey internals. Collect only nickname; do not store IPs.
