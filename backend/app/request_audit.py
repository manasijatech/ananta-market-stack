"""Security request receipts without URL values, credentials or request bodies."""
import json
import logging
from datetime import datetime, timezone
from time import monotonic

logger = logging.getLogger("app.request_audit")
logger.setLevel(logging.INFO)
logger.propagate = False
if not logger.handlers:
    logger.addHandler(logging.StreamHandler())


class RequestAuditMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/v1/"):
            await self.app(scope, receive, send)
            return
        started = monotonic()

        async def audit_send(message):
            if message["type"] == "http.response.start":
                route = getattr(scope.get("route"), "path", None)
                actor = scope.get("state", {}).get("verified_member_id")
                logger.info("%s", json.dumps({
                    "at": datetime.now(timezone.utc).isoformat(),
                    "method": scope["method"],
                    "route": route or "[unmatched]",
                    "actor": actor,
                    "status": message["status"],
                    "ms": round((monotonic() - started) * 1000),
                }, separators=(",", ":")))
            await send(message)

        await self.app(scope, receive, audit_send)
