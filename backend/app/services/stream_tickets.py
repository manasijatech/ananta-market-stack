"""Short-lived, single-use credentials for member WebSocket handshakes."""
from __future__ import annotations

import asyncio
import hashlib
import secrets

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from redis.exceptions import RedisError

from broker.core.redis_cache import _redis_client

TICKET_TTL_SECONDS = 60
HANDSHAKE_TIMEOUT_SECONDS = 5


def _key(scope: str, ticket: str) -> str:
    digest = hashlib.sha256(ticket.encode()).hexdigest()
    return f"market-stack:stream-ticket:{scope}:{digest}"


def issue_stream_ticket(scope: str, user_id: str) -> dict[str, str]:
    client = _redis_client()
    if client is not None:
        ticket = secrets.token_urlsafe(32)
        try:
            if client.set(_key(scope, ticket), user_id, ex=TICKET_TTL_SECONDS, nx=True):
                return {"ticket": ticket}
        except RedisError:
            pass
    raise HTTPException(503, "Live stream admission is unavailable.")


async def authenticate_stream(websocket: WebSocket, scope: str) -> str | None:
    """Accept the upgrade to read one ticket frame before exposing any data."""
    await websocket.accept()
    try:
        message = await asyncio.wait_for(websocket.receive_json(), HANDSHAKE_TIMEOUT_SECONDS)
        ticket = message.get("ticket") if isinstance(message, dict) else None
        client = _redis_client()
        if client is None:
            await websocket.close(code=1011)
            return None
        if isinstance(ticket, str) and 0 < len(ticket) <= 128:
            identity = await asyncio.to_thread(client.getdel, _key(scope, ticket))
            if identity:
                return identity.decode() if isinstance(identity, bytes) else identity
    except WebSocketDisconnect:
        return None
    except RedisError:
        await websocket.close(code=1011)
        return None
    except (asyncio.TimeoutError, ValueError, KeyError):
        pass
    await websocket.close(code=1008)
    return None
