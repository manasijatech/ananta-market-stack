"""Verify the Better Auth session before resolving a desktop alert link."""

from __future__ import annotations

import math
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session


def _expiration(value: object) -> float:
    if isinstance(value, (float, int)):
        # Better Auth's SQLite adapter stores dates in epoch milliseconds.
        return value / 1000
    if isinstance(value, str):
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return date.replace(tzinfo=date.tzinfo or timezone.utc).timestamp()
    raise ValueError("Invalid session expiration")


def alert_link_member(db: Session, token: str) -> str | None:
    if not token or len(token) > 512:
        return None
    configured_path = os.environ.get("AUTH_DATABASE_PATH")
    database_url = db.get_bind().engine.url
    path = configured_path or (database_url.database if database_url.get_backend_name() == "sqlite" else None)
    if not path or path == ":memory:":
        return None
    try:
        auth_db = Path(path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(auth_db, uri=True, timeout=2.0)) as connection:
            row = connection.execute(
                'SELECT "userId", "expiresAt" FROM "session" WHERE "token" = ?',
                (token,),
            ).fetchone()
        if not row or not isinstance(row[0], str):
            return None
        expiry = _expiration(row[1])
        if math.isfinite(expiry) and expiry > datetime.now(timezone.utc).timestamp():
            return row[0]
    except (sqlite3.Error, ValueError, OverflowError, OSError):
        # Fail closed when the auth database cannot establish a live session.
        return None
    return None
