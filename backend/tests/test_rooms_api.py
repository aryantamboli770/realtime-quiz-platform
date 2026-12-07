"""Tests for HTTP endpoints, input validation, code collision retry, and join rules."""

import json

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import ROOM_CODE_ALPHABET
from app.core.valkey import create_valkey_client
from app.models.room import CreateRoomRequest
from app.services.room_service import RoomService
from tests.conftest import TEST_ORIGIN, make_test_settings, sample_quiz


async def test_health_endpoint_checks_valkey(live_server: dict) -> None:
    resp = await live_server["http"].get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "valkey": "ok"}


def test_config_rejects_missing_or_short_secret_and_wildcard_cors() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, TOKEN_HASH_SECRET="too-short")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, TOKEN_HASH_SECRET="x" * 32, CORS_ORIGINS=["*"])


@pytest.mark.parametrize(
    "mutator",
    [
        lambda q: q.update({"title": "   "}),
        lambda q: q.update({"title": "T" * 121}),
        lambda q: q.update({"questions": []}),
        lambda q: q.update({"questions": q["questions"] * 51}),
        lambda q: q["questions"][0].update({"text": "   "}),
        lambda q: q["questions"][0].update({"text": "Q" * 301}),
        lambda q: q["questions"][0].update({"options": ["Only one"]}),
        lambda q: q["questions"][0].update({"options": ["A", "B", "C", "D", "E", "F", "G"]}),
        lambda q: q["questions"][0].update({"options": ["Valid", "   "]}),
        lambda q: q["questions"][0].update({"options": ["Valid", "X" * 121]}),
        lambda q: q["questions"][0].update({"correct_index": 4}),
        lambda q: q["questions"][0].update({"correct_index": -1}),
        lambda q: q["questions"][0].update({"time_limit_sec": 4}),
        lambda q: q["questions"][0].update({"time_limit_sec": 121}),
    ],
)
async def test_room_creation_validation_limits(live_server: dict, mutator) -> None:
    payload = sample_quiz(num_questions=1)
    mutator(payload)
    resp = await live_server["http"].post("/api/rooms", json=payload)
    assert resp.status_code == 422
    body = resp.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert isinstance(body["error"]["message"], str)


async def test_room_code_alphabet_collision_retry_and_ttl(live_server: dict) -> None:
    settings = live_server["settings"]
    valkey = create_valkey_client(settings.VALKEY_URL)
    try:
        sequence = iter(["ABCDEF", "ABCDEF", "GHJKMN"])
        service = RoomService(
            valkey=valkey,
            settings=settings,
            code_generator=lambda: next(sequence),
        )
        req = CreateRoomRequest(**sample_quiz(num_questions=1))
        room1 = await service.create_room(req)
        assert room1.code == "ABCDEF"
        assert len(room1.host_token) >= 32

        # Second create hits "ABCDEF" collision once and retries to "GHJKMN"
        room2 = await service.create_room(req)
        assert room2.code == "GHJKMN"

        # Verify unambiguous alphabet on default generator
        default_service = RoomService(valkey=valkey, settings=settings)
        room3 = await default_service.create_room(req)
        assert len(room3.code) == 6
        assert all(ch in ROOM_CODE_ALPHABET for ch in room3.code)
        assert not any(ch in "0O1IL" for ch in room3.code)

        # Verify TTL is set and raw host_token is NOT stored in Valkey
        meta_ttl = await valkey.ttl(service.keys.room_meta(room1.code))
        tokens_ttl = await valkey.ttl(service.keys.room_tokens(room1.code))
        assert 0 < meta_ttl <= settings.ROOM_TTL_SECONDS
        assert 0 < tokens_ttl <= settings.ROOM_TTL_SECONDS
        stored_tokens = await valkey.hgetall(service.keys.room_tokens(room1.code))
        assert room1.host_token not in json.dumps(stored_tokens)

        # Exhaust retries when every attempt collides
        always_collide = RoomService(
            valkey=valkey,
            settings=settings,
            code_generator=lambda: "ABCDEF",
        )
        with pytest.raises(AppError) as exc_info:
            await always_collide.create_room(req)
        assert exc_info.value.code == "CODE_ALLOCATION_FAILED"
    finally:
        await valkey.aclose()


async def test_join_validation_duplicates_full_room_and_unknown_room(server_factory) -> None:
    async with server_factory(MAX_PLAYERS_PER_ROOM=2) as ctx:
        http = ctx["http"]
        settings = ctx["settings"]

        # Unknown room on join and public GET
        unknown_public = await http.get("/api/rooms/ZZZZZZ")
        assert unknown_public.status_code == 200
        assert unknown_public.json() == {
            "exists": False,
            "code": "ZZZZZZ",
            "status": None,
            "player_count": 0,
        }
        unknown_join = await http.post("/api/rooms/ZZZZZZ/join", json={"nickname": "Alice"})
        assert unknown_join.status_code == 404
        assert unknown_join.json()["error"]["code"] == "ROOM_NOT_FOUND"

        # Create room
        created = (await http.post("/api/rooms", json=sample_quiz())).json()
        code = created["code"]

        # Invalid nicknames: blank, >20 chars, control chars, zero-width chars
        for bad_nick in ["   ", "A" * 21, "bad\nname", "bad\x00name", "bad\u200bname", "\ufeff"]:
            bad_resp = await http.post(f"/api/rooms/{code}/join", json={"nickname": bad_nick})
            assert bad_resp.status_code == 422
            assert bad_resp.json()["error"]["code"] == "INVALID_NICKNAME"

        # Join player 1
        j1 = await http.post(f"/api/rooms/{code}/join", json={"nickname": "  Alice  "})
        assert j1.status_code == 200
        j1_data = j1.json()
        assert j1_data["nickname"] == "Alice"
        assert len(j1_data["player_token"]) >= 32

        # Duplicate via casefold + NFKC normalization
        dup_case = await http.post(f"/api/rooms/{code}/join", json={"nickname": "alice"})
        assert dup_case.status_code == 409
        assert dup_case.json()["error"]["code"] == "NICKNAME_TAKEN"

        dup_nfkc = await http.post(f"/api/rooms/{code}/join", json={"nickname": "Ａｌｉｃｅ"})
        assert dup_nfkc.status_code == 409
        assert dup_nfkc.json()["error"]["code"] == "NICKNAME_TAKEN"

        # Join player 2 -> fills room (max 2)
        j2 = await http.post(f"/api/rooms/{code}/join", json={"nickname": "Bob"})
        assert j2.status_code == 200

        # Room full
        j3 = await http.post(f"/api/rooms/{code}/join", json={"nickname": "Charlie"})
        assert j3.status_code == 409
        assert j3.json()["error"]["code"] == "ROOM_FULL"

        # Public info shows only safe fields
        pub = await http.get(f"/api/rooms/{code}")
        assert pub.status_code == 200
        assert pub.json() == {
            "exists": True,
            "code": code,
            "status": "LOBBY",
            "player_count": 2,
        }

        # Confirm raw player_token is not stored in Valkey
        valkey = create_valkey_client(settings.VALKEY_URL)
        try:
            players_dump = json.dumps(await valkey.hgetall(f"{settings.VALKEY_KEY_PREFIX}room:{code}:players"))
            tokens_dump = json.dumps(await valkey.hgetall(f"{settings.VALKEY_KEY_PREFIX}room:{code}:tokens"))
            assert j1_data["player_token"] not in players_dump
            assert j1_data["player_token"] not in tokens_dump
        finally:
            await valkey.aclose()


async def test_join_rejected_after_game_starts(live_server: dict) -> None:
    import websockets

    http = live_server["http"]
    ws_base = live_server["ws_base_url"]
    room = (await http.post("/api/rooms", json=sample_quiz())).json()
    code = room["code"]
    p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})).json()

    async with websockets.connect(f"{ws_base}/ws/rooms/{code}", origin=TEST_ORIGIN) as host_ws:
        await host_ws.send(json.dumps({"type": "auth", "token": room["host_token"]}))
        assert json.loads(await host_ws.recv())["type"] == "auth_ok"
        assert json.loads(await host_ws.recv())["type"] == "lobby_update"
        assert json.loads(await host_ws.recv())["type"] == "state_sync"

        await host_ws.send(json.dumps({"type": "start_game"}))
        assert json.loads(await host_ws.recv())["type"] == "question"

        late_join = await http.post(f"/api/rooms/{code}/join", json={"nickname": "LatePlayer"})
        assert late_join.status_code == 409
        assert late_join.json()["error"]["code"] == "GAME_ALREADY_STARTED"

        # Cleanly end game
        await host_ws.send(json.dumps({"type": "end_game"}))
        assert json.loads(await host_ws.recv())["type"] == "game_finished"
        assert p1["player_token"]
