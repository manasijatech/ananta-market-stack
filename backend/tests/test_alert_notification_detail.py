"""Look up a desktop alert after its audio asset and the first inbox page are gone."""
from datetime import datetime, timedelta, timezone
import sqlite3
from contextlib import closing
from secrets import token_urlsafe
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.v1 import alert_notifications
from app.services.alerts import mark_alert_notification_read
from db.models import User, UserAlertNotification
from db.session import Base, get_db


def test_historical_alert_resolves_only_for_its_owner_with_view_permission(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    ids = [str(uuid4()) for _ in range(31)]
    with Session(engine) as db:
        db.add_all([User(id="owner"), User(id="other")])
        db.flush()
        for index, notification_id in enumerate(ids):
            db.add(UserAlertNotification(
                id=notification_id, user_id="owner", title="Price alert", message=f"Occurrence {index}",
                channels_json='["desktop_audio"]', created_at=datetime(2026, 1, 1) + timedelta(minutes=index),
            ))
        db.commit()

    def session():
        with Session(engine) as db:
            yield db

    auth_path = tmp_path / "auth.db"
    monkeypatch.setenv("AUTH_DATABASE_PATH", str(auth_path))
    tokens = {name: token_urlsafe(32) for name in ("owner", "other", "expired")}
    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    with closing(sqlite3.connect(auth_path)) as auth:
        auth.execute('CREATE TABLE "session" ("token" TEXT PRIMARY KEY, "userId" TEXT, "expiresAt" DATE)')
        auth.executemany('INSERT INTO "session" VALUES (?, ?, ?)', [
            (tokens["owner"], "owner", now + 300_000),
            (tokens["other"], "other", now + 300_000),
            (tokens["expired"], "owner", now - 300_000),
        ])
        auth.commit()
    permissions = {"alerts.view"}

    def principal(_db, user):
        return SimpleNamespace(
            user=user, membership=SimpleNamespace(status="active"),
            is_admin=False, permissions=permissions,
        )

    monkeypatch.setattr(alert_notifications, "ensure_principal", principal)
    app = FastAPI()
    app.include_router(alert_notifications.router, prefix="/alert-notifications")
    app.dependency_overrides[get_db] = session
    path = f"/alert-notifications/{ids[0]}"

    def headers(who, claimed="owner"):
        return {"X-Market-Stack-Session": tokens[who], "X-User-Id": claimed}

    with TestClient(app) as client:
        assert client.get(path).status_code == 401
        assert client.get(path, headers={"X-User-Id": "owner"}).status_code == 401
        assert client.get(path, headers=headers("expired")).status_code == 401
        report = client.get(path, headers=headers("owner"))
        assert report.status_code == 200
        assert report.json()["message"] == "Occurrence 0"
        assert report.json()["is_read"] is False
        assert client.get("/alert-notifications/unread-count").status_code == 401
        assert client.get(path, headers=headers("other")).status_code == 401
        assert client.get(path, headers=headers("other", claimed="other")).status_code == 404
        permissions.clear()
        assert client.get(path, headers=headers("owner")).status_code == 403
    with Session(engine) as db:
        marked = mark_alert_notification_read(db, "owner", ids[0])
        assert marked.id == ids[0] and marked.is_read
        assert not db.get(UserAlertNotification, ids[-1]).is_read
    engine.dispose()
