"""Deterministic export of stored workspace access-administration receipts."""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import AuditEvent

MAX_AUDIT_EXPORT_EVENTS = 10_000


def workspace_audit_export(db: Session, workspace_id: str) -> dict:
    rows = db.scalars(select(AuditEvent).where(
        AuditEvent.workspace_id == workspace_id
    ).order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(MAX_AUDIT_EXPORT_EVENTS + 1)).all()
    truncated = len(rows) > MAX_AUDIT_EXPORT_EVENTS
    previous = "0" * 64
    events = []
    for row in reversed(rows[:MAX_AUDIT_EXPORT_EVENTS]):
        # This export intentionally excludes unbounded audit metadata.
        event = {
            "id": row.id, "at": row.created_at.isoformat(), "actor": row.actor_user_id,
            "action": row.action, "resource_type": row.resource_type, "resource_id": row.resource_id,
            "previous_hash": previous,
        }
        previous = hashlib.sha256(json.dumps(event, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        events.append({**event, "hash": previous})
    return {"workspace_id": workspace_id, "version": 1, "truncated": truncated, "head_hash": previous, "events": events}
