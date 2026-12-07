from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.main import app
from common.backend_identity import SECRET_ENV, SIGNATURE, TIMESTAMP, identity_signature

pytestmark = pytest.mark.raw_identity
FIXTURE_KEY = "f" * 40


def test_public_and_protected_http_surfaces(monkeypatch):
    monkeypatch.setenv(SECRET_ENV, FIXTURE_KEY)
    client = TestClient(app)
    assert client.get("/api/v1/features").status_code == 200
    assert client.get("/api/v1/rbac/me").status_code == 401
    assert client.get("/api/v1/users/member").status_code == 401
    assert client.get("/api/v1/alert-runtime/condition-registry").status_code == 401


def test_verifies_exact_route_and_rejects_stale_assertions(monkeypatch):
    monkeypatch.setenv(SECRET_ENV, FIXTURE_KEY)
    client = TestClient(app)
    path = "/api/v1/alert-runtime/condition-registry"
    headers = {"x-user-id": "synthetic-member"}
    timestamp = str(int(time.time()))
    signed = {
        **headers,
        TIMESTAMP: timestamp,
        SIGNATURE: identity_signature(FIXTURE_KEY, headers, timestamp, "GET", path),
    }
    assert client.get(path, headers=signed).status_code == 200
    assert client.get(path + "?lang=other", headers=signed).status_code == 401
    timestamp = str(int(time.time()) - 120)
    signed.update({
        TIMESTAMP: timestamp,
        SIGNATURE: identity_signature(FIXTURE_KEY, headers, timestamp, "GET", path),
    })
    assert client.get(path, headers=signed).status_code == 401


def test_member_stream_ticket_is_consumed_once(monkeypatch):
    from starlette.websockets import WebSocketDisconnect
    from app.services import stream_tickets

    class Store(dict):
        def set(self, key, value, **kwargs):
            self[key] = value
            return True

        def getdel(self, key):
            return self.pop(key, None)

    store = Store()
    monkeypatch.setattr(stream_tickets, "_redis_client", lambda: store)
    ticket = stream_tickets.issue_stream_ticket("data:one", "fixture")["ticket"]
    client = TestClient(app)
    with client.websocket_connect("/api/v1/alpha/ws") as connection:
        connection.send_json({"ticket": ticket})
        with pytest.raises(WebSocketDisconnect) as closed:
            connection.receive_json()
        assert closed.value.code == 1008
    assert len(store) == 1
    import asyncio

    class Socket:
        async def accept(self):
            pass

        async def receive_json(self):
            return {"ticket": ticket}

        async def close(self, code):
            assert code == 1008

    assert asyncio.run(stream_tickets.authenticate_stream(Socket(), "data:one")) == "fixture"
    assert asyncio.run(stream_tickets.authenticate_stream(Socket(), "data:one")) is None
