"""Read the auth account used during member bootstrap."""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

_LOOKUP = 'SELECT name, email FROM "user" WHERE id = :user_id'


def auth_user_by_id(db: Session, user_id: str) -> tuple[str, str] | None:
    row = _read_auth(db, _LOOKUP, user_id)
    return (row[0], row[1]) if row else None


def auth_mfa_state(db: Session, user_id: str) -> tuple[bool, bool]:
    row = _read_auth(db, 'SELECT "twoFactorEnabled", "twoFactorRecoveryConfirmed" FROM "user" WHERE id = :user_id', user_id)
    return (bool(row[0]), bool(row[1])) if row else (False, False)


def _read_auth(db: Session, query: str, user_id: str):
    auth_path = os.getenv("AUTH_DATABASE_PATH")
    if auth_path:
        try:
            with closing(sqlite3.connect(Path(auth_path).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                return conn.execute(query, {"user_id": user_id}).fetchone()
        except (sqlite3.Error, OSError, ValueError):
            return None
    try:
        with db.begin_nested():
            return db.execute(text(query), {"user_id": user_id}).first()
    except OperationalError:
        return None
