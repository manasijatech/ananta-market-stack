"""Validate member assertions issued by the trusted frontend."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time

from starlette.requests import HTTPConnection

SECRET_ENV = "ANANTA_BACKEND_IDENTITY_SECRET"
FIELDS = (
    "x-user-id", "x-user-email", "x-user-name", "x-workspace-id",
    "x-market-stack-session", "x-identity-forwarded-for",
)
TIMESTAMP = "x-identity-timestamp"
SIGNATURE = "x-identity-signature"


def identity_signature(secret: str, headers, timestamp: str, method: str, target: str) -> str:
    fields = ["v1", timestamp, method.upper(), target, *(headers.get(key, "") for key in FIELDS)]
    message = json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def verified_member_request(request: HTTPConnection) -> bool:
    headers = request.headers
    secret = os.getenv(SECRET_ENV, "")
    if len(secret) < 32 or not headers.get("x-user-id", "").strip():
        return False
    if any(len(headers.getlist(key)) > 1 for key in (*FIELDS, TIMESTAMP, SIGNATURE)):
        return False
    timestamp = headers.get(TIMESTAMP, "")
    signature = headers.get(SIGNATURE, "")
    if not re.fullmatch(r"[0-9]{10}", timestamp) or abs(time.time() - int(timestamp)) > 60:
        return False
    if not re.fullmatch(r"[0-9a-f]{64}", signature):
        return False
    raw_path = request.scope.get("raw_path")
    if raw_path is None:
        return False
    query = request.scope.get("query_string", b"")
    target = (raw_path + (b"?" + query if query else b"")).decode("latin-1")
    expected = identity_signature(secret, headers, timestamp, request.scope["method"], target)
    return hmac.compare_digest(signature, expected)
