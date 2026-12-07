"""Tests for per-IP rate limits, trusted proxy CIDR checks, caps, and WS abuse disconnect."""

import asyncio
import json

import pytest
import websockets
from websockets.exceptions import ConnectionClosed, InvalidStatus

from app.core.security import extract_client_ip
from app.core.valkey import create_valkey_client
from tests.conftest import TEST_ORIGIN, sample_quiz


async def test_http_rate_limits_return_429_retry_after_and_store_no_raw_ips(
    server_factory,
) -> None:
    async with server_factory(
        RATE_LIMIT_CREATE_MAX=2,
        RATE_LIMIT_CREATE_WINDOW_SECONDS=3600,
        RATE_LIMIT_JOIN_MAX=3,
        RATE_LIMIT_JOIN_WINDOW_SECONDS=60,
    ) as ctx:
        http = ctx["http"]
        settings = ctx["settings"]

        # Create 2 rooms allowed, 3rd rejected with 429 + Retry-After
        r1 = await http.post("/api/rooms", json=sample_quiz())
        assert r1.status_code == 201
        r2 = await http.post("/api/rooms", json=sample_quiz())
        assert r2.status_code == 201
        r3 = await http.post("/api/rooms", json=sample_quiz())
        assert r3.status_code == 429
        assert r3.json()["error"]["code"] == "RATE_LIMITED"
        assert int(r3.headers["retry-after"]) >= 1

        code = r1.json()["code"]
        # Join 3 times allowed, 4th rejected with 429 + Retry-After
        for i in range(3):
            jr = await http.post(f"/api/rooms/{code}/join", json={"nickname": f"Player{i}"})
            assert jr.status_code == 200
        jr4 = await http.post(f"/api/rooms/{code}/join", json={"nickname": "Player3"})
        assert jr4.status_code == 429
        assert jr4.json()["error"]["code"] == "RATE_LIMITED"
        assert int(jr4.headers["retry-after"]) >= 1

        # Verify no raw IP ("127.0.0.1") exists in any Valkey key or rate-limit TTL is set
        valkey = create_valkey_client(settings.VALKEY_URL)
        try:
            all_keys = [k async for k in valkey.scan_iter(match=f"{settings.VALKEY_KEY_PREFIX}*")]
            assert all("127.0.0.1" not in k for k in all_keys)
            rl_keys = [k for k in all_keys if ":rl:" in k]
            assert len(rl_keys) == 2
            for rk in rl_keys:
                assert await valkey.ttl(rk) > 0
        finally:
            await valkey.aclose()


def test_trusted_proxy_cidr_ip_extraction_spoofed_vs_trusted() -> None:
    # 1. TRUST_PROXY_HEADERS=false -> always ignore X-Forwarded-For even from localhost
    assert (
        extract_client_ip(
            headers={"x-forwarded-for": "203.0.113.99"},
            peer_host="127.0.0.1",
            trust_proxy_headers=False,
            trusted_proxy_cidrs=["127.0.0.1/32"],
        )
        == "127.0.0.1"
    )

    # 2. TRUST_PROXY_HEADERS=true, immediate peer NOT in TRUSTED_PROXY_CIDRS -> ignore spoofed header
    assert (
        extract_client_ip(
            headers={"x-forwarded-for": "203.0.113.99"},
            peer_host="198.51.100.10",
            trust_proxy_headers=True,
            trusted_proxy_cidrs=["127.0.0.1/32"],
        )
        == "198.51.100.10"
    )

    # 3. TRUST_PROXY_HEADERS=true, immediate peer IS in TRUSTED_PROXY_CIDRS -> honour right-most untrusted hop
    assert (
        extract_client_ip(
            headers={"x-forwarded-for": "1.1.1.1, 198.51.100.42, 10.0.0.5"},
            peer_host="127.0.0.1",
            trust_proxy_headers=True,
            trusted_proxy_cidrs=["127.0.0.1/32", "10.0.0.0/8"],
        )
        == "198.51.100.42"
    )


async def test_spoofed_xff_header_cannot_bypass_http_or_ws_limits(server_factory) -> None:
    async with server_factory(
        TRUST_PROXY_HEADERS=False,
        RATE_LIMIT_CREATE_MAX=1,
        MAX_SOCKETS_PER_IP=1,
    ) as ctx:
        http = ctx["http"]
        ws_base = ctx["ws_base_url"]

        r1 = await http.post(
            "/api/rooms",
            json=sample_quiz(),
            headers={"X-Forwarded-For": "203.0.113.1"},
        )
        assert r1.status_code == 201
        # Different spoofed X-Forwarded-For still hits the same 127.0.0.1 limit
        r2 = await http.post(
            "/api/rooms",
            json=sample_quiz(),
            headers={"X-Forwarded-For": "203.0.113.2"},
        )
        assert r2.status_code == 429

        code = r1.json()["code"]
        p1 = (
            await http.post(f"/api/rooms/{code}/join", json={"nickname": "Alice"})
        ).json()

        # First WS socket succeeds; second WS from same IP (even with spoofed XFF) rejected by MAX_SOCKETS_PER_IP=1
        async with websockets.connect(
            f"{ws_base}/ws/rooms/{code}",
            origin=TEST_ORIGIN,
            additional_headers={"X-Forwarded-For": "203.0.113.10"},
        ) as ws1:
            await ws1.send(json.dumps({"type": "auth", "token": r1.json()["host_token"]}))
            assert json.loads(await ws1.recv())["type"] == "auth_ok"

            with pytest.raises((InvalidStatus, ConnectionClosed)):
                async with websockets.connect(
                    f"{ws_base}/ws/rooms/{code}",
                    origin=TEST_ORIGIN,
                    additional_headers={"X-Forwarded-For": "203.0.113.20"},
                ):
                    pass

        # Wait for server to process ws1's TCP close, then IP slot is released so p1 can connect
        coordinator = ctx["app"].state.coordinator
        for _ in range(50):
            if not coordinator._ip_socket_counts:
                break
            await asyncio.sleep(0.01)

        async with websockets.connect(
            f"{ws_base}/ws/rooms/{code}", origin=TEST_ORIGIN
        ) as ws_p1:
            await ws_p1.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
            assert json.loads(await ws_p1.recv())["type"] == "auth_ok"


async def test_trusted_proxy_xff_separates_rate_limits(server_factory) -> None:
    async with server_factory(
        TRUST_PROXY_HEADERS=True,
        TRUSTED_PROXY_CIDRS=["127.0.0.1/32"],
        RATE_LIMIT_CREATE_MAX=1,
    ) as ctx:
        http = ctx["http"]
        r1 = await http.post(
            "/api/rooms",
            json=sample_quiz(),
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert r1.status_code == 201
        r2 = await http.post(
            "/api/rooms",
            json=sample_quiz(),
            headers={"X-Forwarded-For": "203.0.113.11"},
        )
        assert r2.status_code == 201


async def test_max_open_rooms_max_connections_per_room_and_valkey_down_fail_closed(
    server_factory,
) -> None:
    async with server_factory(
        MAX_OPEN_ROOMS=2,
        MAX_CONNECTIONS_PER_ROOM=2,
    ) as ctx:
        http = ctx["http"]
        ws_base = ctx["ws_base_url"]

        r1 = (await http.post("/api/rooms", json=sample_quiz())).json()
        r2 = (await http.post("/api/rooms", json=sample_quiz())).json()
        r3 = await http.post("/api/rooms", json=sample_quiz())
        assert r3.status_code == 503
        assert r3.json()["error"]["code"] == "CAPACITY_EXCEEDED"

        code = r1["code"]
        p1 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "A"})).json()
        p2 = (await http.post(f"/api/rooms/{code}/join", json={"nickname": "B"})).json()

        async with (
            websockets.connect(f"{ws_base}/ws/rooms/{code}", origin=TEST_ORIGIN) as ws_h,
            websockets.connect(f"{ws_base}/ws/rooms/{code}", origin=TEST_ORIGIN) as ws_p1,
            websockets.connect(f"{ws_base}/ws/rooms/{code}", origin=TEST_ORIGIN) as ws_p2,
        ):
            await ws_h.send(json.dumps({"type": "auth", "token": r1["host_token"]}))
            assert json.loads(await ws_h.recv())["type"] == "auth_ok"
            await ws_p1.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
            assert json.loads(await ws_p1.recv())["type"] == "auth_ok"

            # 3rd connection exceeds MAX_CONNECTIONS_PER_ROOM=2
            await ws_p2.send(json.dumps({"type": "auth", "token": p2["player_token"]}))
            err = json.loads(await ws_p2.recv())
            assert err["error"]["code"] == "ROOM_CONNECTION_LIMIT"
            with pytest.raises(ConnectionClosed) as exc_info:
                await ws_p2.recv()
            assert exc_info.value.rcvd.code == 1008

        assert r2["code"]

        # Runtime Valkey outage -> fail closed with 503 SERVICE_UNAVAILABLE
        from app.core.valkey import create_valkey_client as _create_client
        from app.services.room_service import RoomService

        dead_valkey = _create_client("redis://127.0.0.1:6399/0")
        try:
            ctx["app"].state.room_service = RoomService(
                valkey=dead_valkey, settings=ctx["settings"]
            )
            resp = await http.post("/api/rooms", json=sample_quiz())
            assert resp.status_code == 503
            assert resp.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
        finally:
            await dead_valkey.aclose()


async def test_ws_abuse_rate_limit_disconnects_with_4008(server_factory) -> None:
    async with server_factory(
        WS_RATE_LIMIT_MAX_MESSAGES=2,
        WS_RATE_LIMIT_WINDOW_SECONDS=10.0,
        WS_RATE_LIMIT_MAX_VIOLATIONS=2,
    ) as ctx:
        http = ctx["http"]
        ws_base = ctx["ws_base_url"]
        room = (await http.post("/api/rooms", json=sample_quiz())).json()
        p1 = (
            await http.post(f"/api/rooms/{room['code']}/join", json={"nickname": "Spammer"})
        ).json()

        async with websockets.connect(
            f"{ws_base}/ws/rooms/{room['code']}", origin=TEST_ORIGIN
        ) as ws:
            await ws.send(json.dumps({"type": "auth", "token": p1["player_token"]}))
            assert json.loads(await ws.recv())["type"] == "auth_ok"
            assert json.loads(await ws.recv())["type"] == "lobby_update"
            assert json.loads(await ws.recv())["type"] == "state_sync"

            # 2 allowed messages
            await ws.send(json.dumps({"type": "unknown_1"}))
            assert json.loads(await ws.recv())["error"]["code"] == "UNKNOWN_MESSAGE_TYPE"
            await ws.send(json.dumps({"type": "unknown_2"}))
            assert json.loads(await ws.recv())["error"]["code"] == "UNKNOWN_MESSAGE_TYPE"

            # Violation 1 -> RATE_LIMITED warning
            await ws.send(json.dumps({"type": "unknown_3"}))
            assert json.loads(await ws.recv())["error"]["code"] == "RATE_LIMITED"

            # Violation 2 -> RATE_LIMITED then close 4008
            await ws.send(json.dumps({"type": "unknown_4"}))
            assert json.loads(await ws.recv())["error"]["code"] == "RATE_LIMITED"
            with pytest.raises(ConnectionClosed) as exc_info:
                await ws.recv()
            assert exc_info.value.rcvd is not None
            assert exc_info.value.rcvd.code == 4008


async def test_ws_close_codes_4004_room_not_found_and_1013_valkey_down(
    server_factory,
) -> None:
    async with server_factory() as ctx:
        ws_base = ctx["ws_base_url"]

        # 4004: room does not exist
        async with websockets.connect(
            f"{ws_base}/ws/rooms/NOPE99", origin=TEST_ORIGIN
        ) as ws:
            await ws.send(json.dumps({"type": "auth", "token": "some-token"}))
            err = json.loads(await ws.recv())
            assert err["error"]["code"] == "ROOM_NOT_FOUND"
            with pytest.raises(ConnectionClosed) as exc_info:
                await ws.recv()
            assert exc_info.value.rcvd is not None
            assert exc_info.value.rcvd.code == 4004

        # 1013: Valkey unavailable during WS auth
        from app.core.valkey import create_valkey_client as _create_client
        from app.services.room_service import RoomService

        dead_valkey = _create_client("redis://127.0.0.1:6399/0")
        try:
            ctx["app"].state.room_service = RoomService(
                valkey=dead_valkey, settings=ctx["settings"]
            )
            async with websockets.connect(
                f"{ws_base}/ws/rooms/NOPE99", origin=TEST_ORIGIN
            ) as ws:
                await ws.send(json.dumps({"type": "auth", "token": "some-token"}))
                err = json.loads(await ws.recv())
                assert err["error"]["code"] == "SERVICE_UNAVAILABLE"
                with pytest.raises(ConnectionClosed) as exc_info:
                    await ws.recv()
                assert exc_info.value.rcvd is not None
                assert exc_info.value.rcvd.code == 1013
        finally:
            await dead_valkey.aclose()
