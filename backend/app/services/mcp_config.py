from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.schemas.system_config import (
    McpConnectorReadinessOut,
    McpOAuthStartOut,
    McpServerConfigOut,
    McpServerConfigUpdateIn,
)
from app.services import rbac
from broker.crypto import decrypt_value_or_none, encrypt_value
from db.models import User, UserMcpServerConfig

MCP_CLIENT_NAME = "Ananta Market Stack Broker Chat"
MCP_CLIENT_VERSION = "0.1.0"
DEFAULT_MCP_SCOPE = ""


@dataclass(frozen=True)
class McpConnectionConfig:
    id: str
    name: str | None
    url: str
    transport: str
    headers: dict[str, str]
    timeout_seconds: int
    inventory: dict[str, Any]


@dataclass(frozen=True)
class OAuthClientCredentials:
    client_id: str
    client_secret: str


def _now() -> datetime:
    return datetime.utcnow()


def _ensure_user(db: Session, user_id: str) -> User:
    user = db.get(User, user_id)
    if user:
        return user
    user = User(id=user_id, display_name=None)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _api_key_hint(api_key: str) -> str | None:
    cleaned = api_key.strip()
    if not cleaned:
        return None
    return ("*" * 8) + (cleaned[-4:] if len(cleaned) >= 4 else cleaned)


def _json_loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def _json_dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), default=str)


def describe_exception(exc: BaseException) -> str:
    leaves = _exception_leaf_messages(exc)
    if not leaves:
        return str(exc) or exc.__class__.__name__
    unique: list[str] = []
    for message in leaves:
        if message not in unique:
            unique.append(message)
    return "; ".join(unique)


def _exception_leaf_messages(exc: BaseException) -> list[str]:
    if isinstance(exc, BaseExceptionGroup):
        messages: list[str] = []
        for child in exc.exceptions:
            messages.extend(_exception_leaf_messages(child))
        return messages
    text = str(exc).strip()
    return [f"{exc.__class__.__name__}: {text}" if text else exc.__class__.__name__]


def _validate_headers(headers: dict[str, str]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for key, value in headers.items():
        name = str(key).strip()
        text = str(value).strip()
        if not name or not text:
            continue
        if "\n" in name or "\r" in name or "\n" in text or "\r" in text:
            raise ValueError("MCP headers cannot contain newline characters.")
        cleaned[name] = text
    return cleaned


def _validate_url(url: str, *, required: bool) -> str:
    cleaned = url.strip()
    if not cleaned:
        if required:
            raise ValueError("MCP server URL is required when MCP is enabled.")
        return ""
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("MCP server URL must be an absolute http or https URL.")
    return cleaned


def _decrypt_or_empty(value: str | None) -> str:
    return decrypt_value_or_none(value) or ""


def _has_valid_oauth_token(row: UserMcpServerConfig) -> bool:
    if not row.oauth_access_token_cipher:
        return False
    if row.oauth_token_expires_at and row.oauth_token_expires_at <= _now() + timedelta(seconds=30):
        return False
    return True


def _inventory_summary(inventory: dict[str, Any]) -> dict[str, Any]:
    return {
        "tools": inventory.get("tools", []),
        "prompts": inventory.get("prompts", []),
        "resources": inventory.get("resources", []),
        "errors": inventory.get("errors", {}),
    }


def config_to_schema(row: UserMcpServerConfig | None) -> McpServerConfigOut:
    if row is None:
        return McpServerConfigOut()
    api_key = _decrypt_or_empty(row.api_key_cipher)
    oauth_authenticated = _has_valid_oauth_token(row)
    return McpServerConfigOut(
        id=row.id,
        is_enabled=bool(row.is_enabled),
        use_by_default=bool(row.use_by_default),
        name=row.name,
        url=row.url or "",
        transport=row.transport if row.transport in {"streamable_http", "sse"} else "streamable_http",
        auth_mode="oauth" if oauth_authenticated or not api_key else "api_key",
        has_api_key=bool(api_key),
        api_key_hint=_api_key_hint(api_key) if api_key else None,
        api_key_header_name=row.api_key_header_name or "Authorization",
        api_key_prefix=row.api_key_prefix or "Bearer",
        oauth_authenticated=oauth_authenticated,
        oauth_authorized_at=row.oauth_authorized_at,
        oauth_token_expires_at=row.oauth_token_expires_at,
        oauth_last_error=row.oauth_last_error,
        inventory=_inventory_summary(_json_loads(row.inventory_json, {})),
        inventory_checked_at=row.inventory_checked_at,
        inventory_error=row.inventory_error,
        extra_headers=_json_loads(row.extra_headers_json, {}),
        timeout_seconds=int(row.timeout_seconds or 15),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def get_mcp_server_config(db: Session, user_id: str) -> McpServerConfigOut:
    _ensure_user(db, user_id)
    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    return config_to_schema(_primary_mcp_server_row(db, owner_user_id))


def list_mcp_server_configs(db: Session, user_id: str) -> list[McpServerConfigOut]:
    _ensure_user(db, user_id)
    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    return [config_to_schema(row) for row in _mcp_server_rows(db, owner_user_id)]


def list_mcp_connector_readiness() -> list[McpConnectorReadinessOut]:
    return [
        McpConnectorReadinessOut(id="drishti", is_ready=True),
        McpConnectorReadinessOut(
            id="google-drive",
            is_ready=_preconfigured_oauth_client("https://drivemcp.googleapis.com/mcp/v1") is not None,
            reason="Google Drive needs an Ananta Google OAuth app before users can connect.",
        ),
        McpConnectorReadinessOut(
            id="slack",
            is_ready=_preconfigured_oauth_client("https://mcp.slack.com/mcp") is not None,
            reason="Slack needs an Ananta Slack OAuth app before users can connect.",
        ),
        McpConnectorReadinessOut(
            id="discord",
            is_ready=False,
            reason="Discord needs a hosted MCP endpoint before users can connect.",
        ),
        McpConnectorReadinessOut(id="notion", is_ready=True),
    ]


def _mcp_server_rows(db: Session, user_id: str) -> list[UserMcpServerConfig]:
    return list(
        db.scalars(
            select(UserMcpServerConfig)
            .where(UserMcpServerConfig.user_id == user_id)
            .order_by(UserMcpServerConfig.created_at.asc(), UserMcpServerConfig.id.asc())
        ).all()
    )


def _primary_mcp_server_row(db: Session, user_id: str) -> UserMcpServerConfig | None:
    rows = _mcp_server_rows(db, user_id)
    return rows[0] if rows else None


def _owned_mcp_server_row(db: Session, user_id: str, server_id: str) -> UserMcpServerConfig:
    row = db.get(UserMcpServerConfig, server_id)
    if row is None or row.user_id != user_id:
        raise ValueError("MCP server config not found.")
    return row


def upsert_mcp_server_config(
    db: Session,
    user_id: str,
    payload: McpServerConfigUpdateIn,
    server_id: str | None = None,
) -> McpServerConfigOut:
    _ensure_user(db, user_id)
    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    row = (
        _owned_mcp_server_row(db, owner_user_id, server_id)
        if server_id
        else _primary_mcp_server_row(db, owner_user_id)
    )
    now = _now()
    if row is None:
        row = UserMcpServerConfig(id=str(uuid.uuid4()), user_id=owner_user_id, created_at=now, updated_at=now)

    previous_url = row.url or ""
    row.is_enabled = payload.is_enabled
    row.use_by_default = payload.use_by_default
    row.name = (payload.name or "").strip() or None
    row.url = _validate_url(payload.url, required=payload.is_enabled)
    row.transport = payload.transport
    row.api_key_header_name = payload.api_key_header_name.strip() or "Authorization"
    row.api_key_prefix = payload.api_key_prefix.strip() or "Bearer"
    row.extra_headers_json = _json_dumps(_validate_headers(payload.extra_headers))
    row.timeout_seconds = int(payload.timeout_seconds)
    if payload.api_key is not None and payload.api_key.strip():
        row.api_key_cipher = encrypt_value(payload.api_key.strip())
    if row.url != previous_url:
        _clear_oauth_state(row, clear_client=True)
        row.inventory_json = "{}"
        row.inventory_checked_at = None
        row.inventory_error = None
    row.updated_at = now
    db.add(row)
    db.commit()
    db.refresh(row)
    return config_to_schema(row)


def create_mcp_server_config(
    db: Session,
    user_id: str,
    payload: McpServerConfigUpdateIn,
) -> McpServerConfigOut:
    _ensure_user(db, user_id)
    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    row = UserMcpServerConfig(id=str(uuid.uuid4()), user_id=owner_user_id, created_at=_now(), updated_at=_now())
    db.add(row)
    db.flush()
    return upsert_mcp_server_config(db, user_id, payload, server_id=row.id)


def clear_mcp_api_key(db: Session, user_id: str) -> McpServerConfigOut:
    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    row = _primary_mcp_server_row(db, owner_user_id)
    if row is None:
        return get_mcp_server_config(db, user_id)
    return clear_mcp_server_api_key(db, user_id, row.id)


def clear_mcp_server_api_key(db: Session, user_id: str, server_id: str) -> McpServerConfigOut:
    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    row = _owned_mcp_server_row(db, owner_user_id, server_id)
    row.api_key_cipher = ""
    row.updated_at = _now()
    db.add(row)
    db.commit()
    db.refresh(row)
    return config_to_schema(row)


def clear_mcp_oauth(db: Session, user_id: str) -> McpServerConfigOut:
    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    row = _primary_mcp_server_row(db, owner_user_id)
    if row is None:
        return get_mcp_server_config(db, user_id)
    return clear_mcp_server_oauth(db, user_id, row.id)


def clear_mcp_server_oauth(db: Session, user_id: str, server_id: str) -> McpServerConfigOut:
    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    row = _owned_mcp_server_row(db, owner_user_id, server_id)
    _clear_oauth_state(row, clear_client=False)
    row.updated_at = _now()
    db.add(row)
    db.commit()
    db.refresh(row)
    return config_to_schema(row)


def delete_mcp_server_config(db: Session, user_id: str) -> McpServerConfigOut:
    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    row = _primary_mcp_server_row(db, owner_user_id)
    if row is not None:
        return delete_mcp_server_config_by_id(db, user_id, row.id)
    return get_mcp_server_config(db, user_id)


def delete_mcp_server_config_by_id(db: Session, user_id: str, server_id: str) -> McpServerConfigOut:
    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    row = _owned_mcp_server_row(db, owner_user_id, server_id)
    db.delete(row)
    db.commit()
    return get_mcp_server_config(db, user_id)


def _clear_oauth_state(row: UserMcpServerConfig, *, clear_client: bool) -> None:
    row.oauth_access_token_cipher = ""
    row.oauth_refresh_token_cipher = ""
    row.oauth_token_expires_at = None
    row.oauth_state = ""
    row.oauth_code_verifier_cipher = ""
    row.oauth_redirect_uri = ""
    row.oauth_scope = ""
    row.oauth_authorized_at = None
    row.oauth_last_error = None
    if clear_client:
        row.oauth_client_id = ""
        row.oauth_client_secret_cipher = ""
        row.oauth_auth_metadata_json = "{}"


def _connection_from_row(row: UserMcpServerConfig) -> McpConnectionConfig:
    url = _validate_url(row.url or "", required=True)
    headers = _headers_for_row(row)
    inventory = _json_loads(row.inventory_json, {})
    return McpConnectionConfig(
        id=row.id,
        name=row.name,
        url=url,
        transport=row.transport if row.transport in {"streamable_http", "sse"} else "streamable_http",
        headers=headers,
        timeout_seconds=int(row.timeout_seconds or 15),
        inventory=inventory,
    )


def get_enabled_mcp_connection(db: Session, user_id: str) -> McpConnectionConfig | None:
    connections = get_enabled_mcp_connections(db, user_id)
    return connections[0] if connections else None


def resolve_mcp_server_ids(
    db: Session,
    user_id: str,
    selected_server_ids: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Return enabled MCP server ids, dropping stale selections.

    If the client still points at a deleted/replaced server id, fall back to
    enabled default servers so MCP actually connects.
    """

    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    enabled = [row for row in _mcp_server_rows(db, owner_user_id) if row.is_enabled and row.url]
    enabled_ids = {row.id for row in enabled}
    requested = [item for item in (selected_server_ids or []) if item]
    matched = [item for item in requested if item in enabled_ids]
    dropped = [item for item in requested if item not in enabled_ids]
    if matched:
        return matched, dropped
    defaults = [row.id for row in enabled if row.use_by_default] or [row.id for row in enabled]
    return defaults, dropped


def get_enabled_mcp_connections(
    db: Session,
    user_id: str,
    selected_server_ids: list[str] | None = None,
) -> list[McpConnectionConfig]:
    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    resolved_ids, _dropped = resolve_mcp_server_ids(db, user_id, selected_server_ids)
    resolved = set(resolved_ids)
    rows = [row for row in _mcp_server_rows(db, owner_user_id) if row.id in resolved]
    return [_connection_from_row(row) for row in rows]


def stale_mcp_server_ids(
    db: Session,
    user_id: str,
    selected_server_ids: list[str] | None = None,
    *,
    max_age_seconds: int = 15 * 60,
) -> list[str]:
    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    selected = {item for item in (selected_server_ids or []) if item}
    rows = [row for row in _mcp_server_rows(db, owner_user_id) if row.is_enabled and row.url]
    if selected:
        rows = [row for row in rows if row.id in selected]
    return [
        row.id
        for row in rows
        if row.inventory_checked_at is None or row.inventory_checked_at <= _now() - timedelta(seconds=max_age_seconds)
    ]


def mcp_inventory_is_stale(db: Session, user_id: str, *, max_age_seconds: int = 15 * 60) -> bool:
    return bool(stale_mcp_server_ids(db, user_id, max_age_seconds=max_age_seconds))


def _headers_for_row(row: UserMcpServerConfig) -> dict[str, str]:
    headers = _validate_headers(_json_loads(row.extra_headers_json, {}))
    if _has_valid_oauth_token(row):
        headers["Authorization"] = f"Bearer {_decrypt_or_empty(row.oauth_access_token_cipher)}"
        return headers
    api_key = _decrypt_or_empty(row.api_key_cipher)
    if api_key:
        header_name = (row.api_key_header_name or "Authorization").strip()
        prefix = (row.api_key_prefix or "Bearer").strip()
        headers[header_name] = f"{prefix} {api_key}".strip()
    return headers


def _callback_url() -> str:
    base = (get_settings().app_public_base_url or "http://localhost:8000").rstrip("/")
    return f"{base}/api/v1/system-config/mcp/oauth/callback"


def _validate_redirect_uri(redirect_uri: str | None) -> str:
    cleaned = (redirect_uri or "").strip()
    if not cleaned:
        return _callback_url()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("MCP OAuth redirect_uri must be an absolute http or https URL.")
    return cleaned


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _well_known_urls_for_resource(resource_url: str) -> list[str]:
    parsed = urlparse(resource_url)
    root = f"{parsed.scheme}://{parsed.netloc}"
    path = parsed.path.rstrip("/")
    urls = []
    if path:
        urls.append(f"{root}/.well-known/oauth-protected-resource{path}")
    urls.append(f"{root}/.well-known/oauth-protected-resource")
    return urls


def _auth_metadata_urls(issuer: str) -> list[str]:
    parsed = urlparse(issuer.rstrip("/"))
    root = f"{parsed.scheme}://{parsed.netloc}"
    path = parsed.path.strip("/")
    if path:
        return [
            f"{root}/.well-known/oauth-authorization-server/{path}",
            f"{root}/.well-known/openid-configuration/{path}",
            f"{root}/{path}/.well-known/openid-configuration",
        ]
    return [
        f"{root}/.well-known/oauth-authorization-server",
        f"{root}/.well-known/openid-configuration",
    ]


def _parse_www_authenticate(header: str) -> dict[str, str]:
    result: dict[str, str] = {}
    _, _, rest = header.partition(" ")
    for part in rest.split(","):
        key, sep, value = part.strip().partition("=")
        if not sep:
            continue
        result[key.strip()] = value.strip().strip('"')
    return result


async def _discover_protected_resource_metadata(url: str, headers: dict[str, str], timeout: int) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=float(timeout), follow_redirects=False) as client:
        try:
            response = await client.get(url, headers=headers)
            challenge = response.headers.get("WWW-Authenticate", "")
            parsed = _parse_www_authenticate(challenge)
            if parsed.get("resource_metadata"):
                meta = await client.get(parsed["resource_metadata"], headers=headers)
                meta.raise_for_status()
                payload = meta.json()
                if parsed.get("scope") and "scope" not in payload:
                    payload["scope"] = parsed["scope"]
                return payload
        except Exception:
            pass
        for metadata_url in _well_known_urls_for_resource(url):
            try:
                response = await client.get(metadata_url, headers=headers)
                if response.status_code < 400:
                    return response.json()
            except Exception:
                continue
    raise ValueError("Could not discover MCP protected resource metadata.")


async def _discover_authorization_metadata(resource_metadata: dict[str, Any], timeout: int) -> dict[str, Any]:
    issuers = resource_metadata.get("authorization_servers") or []
    if not issuers:
        raise ValueError("MCP server did not advertise authorization_servers metadata.")
    async with httpx.AsyncClient(timeout=float(timeout), follow_redirects=True) as client:
        for issuer in issuers:
            for metadata_url in _auth_metadata_urls(str(issuer)):
                try:
                    response = await client.get(metadata_url)
                    if response.status_code < 400:
                        metadata = response.json()
                        metadata.setdefault("issuer", issuer)
                        return metadata
                except Exception:
                    continue
    raise ValueError("Could not discover MCP OAuth authorization metadata.")


def _registration_auth_method(auth_metadata: dict[str, Any]) -> str:
    methods = auth_metadata.get("token_endpoint_auth_methods_supported") or []
    if not isinstance(methods, list):
        methods = []
    supported = {str(method) for method in methods}
    if "none" in supported:
        return "none"
    if "client_secret_post" in supported:
        return "client_secret_post"
    if "client_secret_basic" in supported:
        return "client_secret_basic"
    return "none"


def _scope_from_resource_metadata(resource_metadata: dict[str, Any]) -> str:
    challenged_scope = str(resource_metadata.get("scope") or "").strip()
    if challenged_scope:
        return challenged_scope
    supported_scopes = resource_metadata.get("scopes_supported") or []
    if isinstance(supported_scopes, list):
        return " ".join(str(scope).strip() for scope in supported_scopes if str(scope).strip())
    return DEFAULT_MCP_SCOPE


async def _register_oauth_client(auth_metadata: dict[str, Any], redirect_uri: str, timeout: int) -> dict[str, Any]:
    registration_endpoint = str(auth_metadata.get("registration_endpoint") or "").strip()
    if not registration_endpoint:
        raise ValueError("MCP authorization server does not support dynamic client registration.")
    payload = {
        "client_name": MCP_CLIENT_NAME,
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": _registration_auth_method(auth_metadata),
    }
    async with httpx.AsyncClient(timeout=float(timeout), follow_redirects=True) as client:
        response = await client.post(registration_endpoint, json=payload)
        response.raise_for_status()
        registered = response.json()
    if not registered.get("client_id"):
        raise ValueError("MCP authorization server did not return a client_id.")
    registered.setdefault("token_endpoint_auth_method", payload["token_endpoint_auth_method"])
    return registered


def _preconfigured_oauth_client(url: str) -> OAuthClientCredentials | None:
    hostname = urlparse(url).hostname or ""
    settings = get_settings()
    if hostname == "drivemcp.googleapis.com":
        client_id = (settings.mcp_google_drive_oauth_client_id or "").strip()
        client_secret = (settings.mcp_google_drive_oauth_client_secret or "").strip()
        if not client_id or not client_secret:
            return None
    elif hostname == "mcp.slack.com":
        client_id = (settings.mcp_slack_oauth_client_id or "").strip()
        client_secret = (settings.mcp_slack_oauth_client_secret or "").strip()
        if not client_id:
            return None
    else:
        return None
    return OAuthClientCredentials(client_id=client_id, client_secret=client_secret)


def _preconfigured_oauth_client_required_message(url: str) -> str | None:
    hostname = urlparse(url).hostname or ""
    if hostname == "drivemcp.googleapis.com":
        return (
            "Google Drive MCP requires an Ananta OAuth client configured with "
            "MCP_GOOGLE_DRIVE_OAUTH_CLIENT_ID and MCP_GOOGLE_DRIVE_OAUTH_CLIENT_SECRET."
        )
    if hostname == "mcp.slack.com":
        return "Slack MCP requires an Ananta OAuth client configured with MCP_SLACK_OAUTH_CLIENT_ID."
    return None


async def start_mcp_oauth(
    db: Session,
    user_id: str,
    redirect_uri: str | None = None,
    server_id: str | None = None,
) -> McpOAuthStartOut:
    _ensure_user(db, user_id)
    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    row = (
        _owned_mcp_server_row(db, owner_user_id, server_id)
        if server_id
        else _primary_mcp_server_row(db, owner_user_id)
    )
    if row is None or not row.url:
        raise ValueError("Save an MCP server URL before starting authentication.")
    url = _validate_url(row.url, required=True)
    headers = _validate_headers(_json_loads(row.extra_headers_json, {}))
    timeout = int(row.timeout_seconds or 15)
    redirect_uri = _validate_redirect_uri(redirect_uri)
    resource_metadata = await _discover_protected_resource_metadata(url, headers, timeout)
    auth_metadata = await _discover_authorization_metadata(resource_metadata, timeout)
    oauth_resource = str(resource_metadata.get("resource") or url).strip() or url

    client_id = row.oauth_client_id or ""
    client_secret = _decrypt_or_empty(row.oauth_client_secret_cipher)
    if not client_id or (row.oauth_redirect_uri and row.oauth_redirect_uri != redirect_uri):
        preconfigured = _preconfigured_oauth_client(url)
        if preconfigured:
            client_id = preconfigured.client_id
            client_secret = preconfigured.client_secret
            auth_metadata["_token_endpoint_auth_method"] = "client_secret_post"
        else:
            if not auth_metadata.get("registration_endpoint"):
                message = _preconfigured_oauth_client_required_message(url)
                if message:
                    raise ValueError(message)
            registered = await _register_oauth_client(auth_metadata, redirect_uri, timeout)
            client_id = str(registered.get("client_id") or "")
            client_secret = str(registered.get("client_secret") or "")
            auth_metadata["_token_endpoint_auth_method"] = str(
                registered.get("token_endpoint_auth_method") or _registration_auth_method(auth_metadata)
            )

    authorization_endpoint = str(auth_metadata.get("authorization_endpoint") or "").strip()
    if not authorization_endpoint:
        raise ValueError("MCP authorization server did not advertise an authorization_endpoint.")

    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    scope = _scope_from_resource_metadata(resource_metadata)
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": _pkce_challenge(verifier),
        "code_challenge_method": "S256",
        "resource": oauth_resource,
    }
    if scope:
        query["scope"] = scope
    authorization_url = f"{authorization_endpoint}?{urlencode(query)}"

    row.oauth_client_id = client_id
    row.oauth_client_secret_cipher = encrypt_value(client_secret) if client_secret else ""
    auth_metadata["_mcp_resource"] = oauth_resource
    row.oauth_auth_metadata_json = _json_dumps(auth_metadata)
    row.oauth_state = state
    row.oauth_code_verifier_cipher = encrypt_value(verifier)
    row.oauth_redirect_uri = redirect_uri
    row.oauth_scope = scope
    row.oauth_last_error = None
    row.updated_at = _now()
    db.add(row)
    db.commit()
    return McpOAuthStartOut(authorization_url=authorization_url, redirect_uri=redirect_uri, state=state)


async def complete_mcp_oauth(db: Session, state: str, code: str, user_id: str | None = None) -> str:
    row = db.query(UserMcpServerConfig).filter(UserMcpServerConfig.oauth_state == state).first()
    if row is None or not row.updated_at or _now() - row.updated_at > timedelta(minutes=15):
        raise ValueError("MCP OAuth state is invalid or expired.")
    if user_id is not None and row.user_id != rbac.workspace_config_owner_user_id(db, user_id):
        raise ValueError("MCP OAuth state does not belong to the current user.")
    auth_metadata = _json_loads(row.oauth_auth_metadata_json, {})
    token_endpoint = str(auth_metadata.get("token_endpoint") or "").strip()
    if not token_endpoint:
        raise ValueError("MCP OAuth token endpoint is missing.")
    verifier = _decrypt_or_empty(row.oauth_code_verifier_cipher)
    if not verifier:
        raise ValueError("MCP OAuth verifier is missing.")

    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": row.oauth_redirect_uri,
        "client_id": row.oauth_client_id,
        "code_verifier": verifier,
        "resource": str(auth_metadata.get("_mcp_resource") or row.url),
    }
    client_secret = _decrypt_or_empty(row.oauth_client_secret_cipher)
    token_auth_method = str(auth_metadata.get("_token_endpoint_auth_method") or "").strip()
    request_auth = None
    if client_secret and token_auth_method == "client_secret_basic":
        request_auth = httpx.BasicAuth(row.oauth_client_id, client_secret)
    elif client_secret:
        data["client_secret"] = client_secret
    row_id = row.id
    claimed_at = _now()
    claimed = db.execute(update(UserMcpServerConfig).where(
        UserMcpServerConfig.id == row_id,
        UserMcpServerConfig.oauth_state == state,
    ).values(oauth_state="", oauth_code_verifier_cipher="", updated_at=claimed_at))
    if claimed.rowcount != 1:
        db.rollback()
        raise ValueError("MCP OAuth state is invalid or already used.")
    db.commit()
    async with httpx.AsyncClient(timeout=float(row.timeout_seconds or 15), follow_redirects=False) as client:
        response = await client.post(token_endpoint, data=data, auth=request_auth)
        response.raise_for_status()
        payload = response.json()

    access_token = str(payload.get("access_token") or "").strip()
    if not access_token:
        raise ValueError("MCP OAuth token response did not include an access_token.")
    expires_in = payload.get("expires_in")
    expires_at = None
    if isinstance(expires_in, (int, float)) and expires_in > 0:
        expires_at = _now() + timedelta(seconds=int(expires_in))
    refresh_token = str(payload.get("refresh_token") or "").strip()
    updated = db.execute(update(UserMcpServerConfig).where(
        UserMcpServerConfig.id == row_id,
        UserMcpServerConfig.oauth_state == "",
        UserMcpServerConfig.updated_at == claimed_at,
    ).values(
        oauth_access_token_cipher=encrypt_value(access_token),
        oauth_refresh_token_cipher=encrypt_value(refresh_token) if refresh_token else "",
        oauth_token_expires_at=expires_at,
        oauth_authorized_at=_now(),
        oauth_last_error=None,
        updated_at=_now(),
    ))
    if updated.rowcount != 1:
        db.rollback()
        raise ValueError("MCP OAuth configuration changed. Restart authorization.")
    db.commit()
    return row.user_id


@asynccontextmanager
async def _mcp_session(row: UserMcpServerConfig):
    from mcp import ClientSession
    from mcp.client.sse import sse_client
    from mcp.client.streamable_http import streamablehttp_client

    headers = _headers_for_row(row)
    timeout = float(row.timeout_seconds or 15)
    if row.transport == "sse":
        async with sse_client(row.url, headers=headers, timeout=timeout, sse_read_timeout=max(timeout, 30.0)) as streams:
            async with ClientSession(*streams) as session:
                yield session
    else:
        async with streamablehttp_client(
            row.url,
            headers=headers,
            timeout=timeout,
            sse_read_timeout=max(timeout, 30.0),
        ) as (read_stream, write_stream, _get_session_id):
            async with ClientSession(read_stream, write_stream) as session:
                yield session


def _dump_model(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [_dump_model(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _dump_model(item) for key, item in value.items()}
    return value


async def refresh_mcp_inventory(db: Session, user_id: str, server_id: str | None = None) -> McpServerConfigOut:
    owner_user_id = rbac.workspace_config_owner_user_id(db, user_id)
    row = (
        _owned_mcp_server_row(db, owner_user_id, server_id)
        if server_id
        else _primary_mcp_server_row(db, owner_user_id)
    )
    if row is None:
        raise ValueError("Save an MCP server before refreshing its capabilities.")
    if not row.url:
        raise ValueError("MCP server URL is required.")
    try:
        inventory = await _fetch_mcp_inventory(row)
        row.inventory_json = _json_dumps(inventory)
        row.inventory_checked_at = _now()
        row.inventory_error = None
    except Exception as exc:
        row.inventory_checked_at = _now()
        row.inventory_error = describe_exception(exc)
    row.updated_at = _now()
    db.add(row)
    db.commit()
    db.refresh(row)
    return config_to_schema(row)


async def _fetch_mcp_inventory(row: UserMcpServerConfig) -> dict[str, Any]:
    async with _mcp_session(row) as session:
        timeout = float(row.timeout_seconds or 15)
        await asyncio.wait_for(session.initialize(), timeout=timeout)
        tools, tools_error = await _list_mcp_capability(session, method_name="list_tools", result_attr="tools", timeout=timeout)
        prompts, prompts_error = await _list_mcp_capability(
            session,
            method_name="list_prompts",
            result_attr="prompts",
            timeout=timeout,
        )
        resources, resources_error = await _list_mcp_capability(
            session,
            method_name="list_resources",
            result_attr="resources",
            timeout=timeout,
        )

        errors = {
            key: value
            for key, value in {
                "tools": tools_error,
                "prompts": prompts_error,
                "resources": resources_error,
            }.items()
            if value
        }
        inventory: dict[str, Any] = {
            "tools": tools,
            "prompts": prompts,
            "resources": resources,
        }
        if errors:
            inventory["errors"] = errors
        return inventory


async def _list_mcp_capability(
    session: Any,
    *,
    method_name: str,
    result_attr: str,
    timeout: float,
) -> tuple[list[Any], str | None]:
    try:
        result = await asyncio.wait_for(getattr(session, method_name)(), timeout=timeout)
    except Exception as exc:
        return [], describe_exception(exc)
    value = getattr(result, result_attr, [])
    dumped = _dump_model(value)
    return dumped if isinstance(dumped, list) else [], None
