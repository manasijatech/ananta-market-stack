from __future__ import annotations

import secrets
import time

import pytest
from starlette.testclient import TestClient

from app import deps
from common.backend_identity import SECRET_ENV, SIGNATURE, TIMESTAMP, identity_signature


@pytest.fixture(autouse=True)
def test_frontend_identity(request, monkeypatch):
    """Existing route fixtures represent synthetic members arriving via Next."""
    if request.node.get_closest_marker("raw_identity"):
        return
    secret = secrets.token_hex(32)
    monkeypatch.setenv(SECRET_ENV, secret)
    monkeypatch.setattr(deps, "auth_user_by_id", lambda _db, user_id: (user_id, f"{user_id}@example.test"))
    original = TestClient.send

    def send(client, outgoing, **kwargs):
        if outgoing.headers.get("x-user-id"):
            stamp = str(int(time.time()))
            outgoing.headers[TIMESTAMP] = stamp
            outgoing.headers[SIGNATURE] = identity_signature(
                secret, outgoing.headers, stamp, outgoing.method, outgoing.url.raw_path.decode("latin-1")
            )
        return original(client, outgoing, **kwargs)

    monkeypatch.setattr(TestClient, "send", send)


def pytest_configure(config):
    config.addinivalue_line("markers", "raw_identity: exercise the trust boundary without a synthetic trusted frontend")
