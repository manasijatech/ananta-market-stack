from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import date, datetime, time, timedelta, timezone

from common.datetime_compat import UTC
import pyotp
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.schemas.broker import (
    BrokerSessionStatusOut,
    SessionGrowwIn,
    SessionStartOut,
    SessionUpstoxRequestOut,
    SessionZerodhaRefreshOut,
)
from broker.angel import auth as angel_auth
from broker.arrow import auth as arrow_auth
from broker.crypto import decrypt_value, encrypt_value
from broker.dhan import auth as dhan_auth
from broker.groww import auth as groww_auth
from broker.indmoney import auth as indmoney_auth
from broker.kotak import auth as kotak_auth
from broker.upstox import auth as upstox_auth
from broker.zerodha import auth as zerodha_auth
from db.models import BrokerAccount, BrokerNotification, UpstoxCredentials
from db.session import SessionLocal

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
MAINTENANCE_TIME_IST = time(hour=6, minute=30)
INSTRUMENT_SYNC_TIME_IST = time(hour=8, minute=30)
_last_maintenance_date: date | None = None
_last_instrument_sync_date: date | None = None
_settings = get_settings()


def _now_utc() -> datetime:
    return datetime.now(tz=UTC)


def _today_ist() -> date:
    return datetime.now(tz=IST).date()


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _is_active(expires_at: datetime | None) -> bool:
    normalized = _as_utc(expires_at)
    return normalized is None or normalized > _now_utc()


def _totp(secret: str) -> str:
    return pyotp.TOTP(secret).now()


def _next_groww_expiry_utc(now: datetime | None = None) -> datetime:
    base = now or _now_utc()
    now_ist = base.astimezone(IST)
    expiry_ist = now_ist.replace(hour=6, minute=0, second=0, microsecond=0)
    if now_ist >= expiry_ist:
        expiry_ist = expiry_ist + timedelta(days=1)
    return expiry_ist.astimezone(UTC)


def _public_app_url(path: str) -> str | None:
    base = (
        _settings.market_stack_public_app_url
        or _settings.next_public_app_url
        or _settings.app_public_base_url
        or ""
    ).rstrip("/")
    if not base:
        return None
    return f"{base}{path}"


def _set_session_state(
    acc: BrokerAccount,
    *,
    status: str,
    expires_at: datetime | None,
    error: str | None = None,
) -> None:
    acc.session_status = status
    acc.session_expires_at = expires_at
    acc.last_error = error


SESSION_NOTIFICATION_KINDS = ("session_action_required", "session_refresh_failed")


def _session_action_message(acc: BrokerAccount, detail: str | None = None) -> str:
    broker_label = acc.broker_code.capitalize()
    messages = {
        "zerodha": "Zerodha login is not complete. Open the broker account and click Login with Zerodha to activate this session.",
        "arrow": "Arrow login is not complete. Open the broker account and click Login with Arrow to activate this 24-hour session.",
        "upstox": "Upstox login is not complete. Open the broker account and click Login with Upstox to activate this session.",
        "dhan": "Dhan login is not complete. Open the broker account and click Login with Dhan to activate this session.",
        "angel": "Angel One session is not active. Open the broker account and enter client code, PIN, and TOTP to activate it.",
        "groww": "Groww session is not active. Open the broker account and run automatic refresh, or use the manual Groww fallback.",
        "indmoney": "INDmoney token is not active. Open the broker account to generate a token with TOTP or paste a fresh access token.",
        "kotak": "Kotak Neo session is not active. Open the broker account and enter mobile number, TOTP, and MPIN to activate it.",
    }
    base = messages.get(acc.broker_code, f"{broker_label} session is not active. Open the broker account to activate it.")
    if detail and "service is unavailable" in detail.lower():
        return f"{base} Broker service is temporarily unavailable; try again in a moment."
    return base


def mark_session_healthy(
    db: Session,
    acc: BrokerAccount,
    *,
    verified_at: datetime | None = None,
) -> None:
    """Record a successful broker session and retire stale session warnings."""
    acc.last_verified_at = (verified_at or _now_utc()).replace(tzinfo=None)
    acc.last_error = None
    if not acc.session_status or acc.session_status in {"pending", "action_required", "automation_ready"}:
        acc.session_status = "active"
    db.execute(
        update(BrokerNotification)
        .where(
            BrokerNotification.user_id == acc.user_id,
            BrokerNotification.account_id == acc.id,
            BrokerNotification.kind.in_(SESSION_NOTIFICATION_KINDS),
            BrokerNotification.is_read.is_(False),
        )
        .values(is_read=True)
    )


def _create_notification_once_per_day(
    db: Session,
    *,
    user_id: str,
    account_id: str | None,
    broker_code: str | None,
    kind: str,
    title: str,
    message: str,
    level: str = "info",
) -> None:
    unresolved_q = select(BrokerNotification).where(
        BrokerNotification.user_id == user_id,
        BrokerNotification.account_id == account_id,
        BrokerNotification.kind == kind,
        BrokerNotification.is_read.is_(False),
    )
    if broker_code is not None:
        unresolved_q = unresolved_q.where(BrokerNotification.broker_code == broker_code)
    if db.scalars(unresolved_q).first():
        return

    day_start = datetime.combine(_today_ist(), time.min, tzinfo=IST).astimezone(UTC)
    day_end = day_start + timedelta(days=1)
    q = select(BrokerNotification).where(
        BrokerNotification.user_id == user_id,
        BrokerNotification.account_id == account_id,
        BrokerNotification.kind == kind,
        BrokerNotification.created_at >= day_start,
        BrokerNotification.created_at < day_end,
    )
    if db.scalars(q).first():
        return
    db.add(
        BrokerNotification(
            id=str(uuid.uuid4()),
            user_id=user_id,
            account_id=account_id,
            broker_code=broker_code,
            kind=kind,
            title=title,
            message=message,
            level=level,
        )
    )


def list_notifications(db: Session, user_id: str) -> list[BrokerNotification]:
    active_accounts = list(
        db.scalars(
            select(BrokerAccount).where(
                BrokerAccount.user_id == user_id,
                BrokerAccount.is_active.is_(True),
                BrokerAccount.session_status == "active",
            )
        ).all()
    )
    for acc in active_accounts:
        if _is_active(acc.session_expires_at):
            mark_session_healthy(db, acc, verified_at=acc.last_verified_at)
            db.add(acc)
    if active_accounts:
        db.commit()
    q = (
        select(BrokerNotification)
        .where(BrokerNotification.user_id == user_id)
        .order_by(BrokerNotification.created_at.desc())
    )
    return list(db.scalars(q).all())


def mark_notification_read(db: Session, user_id: str, notification_id: str) -> BrokerNotification | None:
    row = db.get(BrokerNotification, notification_id)
    if not row or row.user_id != user_id:
        return None
    row.is_read = True
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_broker_session_status(acc: BrokerAccount) -> BrokerSessionStatusOut:
    code = acc.broker_code
    if code == "arrow":
        row = acc.arrow
        if not row:
            raise ValueError("missing arrow credentials")
        access_token = decrypt_value(row.access_token_cipher)
        can_auto = bool(row.login_user_id_cipher and row.login_password_cipher and row.totp_secret_cipher)
        return BrokerSessionStatusOut(
            broker=code,
            account_id=acc.id,
            session_active=bool(access_token) and _is_active(row.access_token_expires_at),
            automation_supported=True,
            automation_enabled=can_auto,
            automation_mode=acc.automation_mode,
            login_url=arrow_auth.login_url(decrypt_value(row.app_id_cipher)),
            has_access_token=bool(access_token),
            token_generated_at=row.access_token_generated_at,
            token_expires_at=row.access_token_expires_at,
            fields_required=[] if can_auto else ["request_token"],
            guidance=(
                "Arrow access tokens last 24 hours. Use the official redirect and submit its "
                "request-token, or use opt-in encrypted user/password/TOTP automation. Static IP "
                "and callback URL registration are required in the Arrow developer portal."
            ),
        )
    if code == "zerodha":
        row = acc.zerodha
        if not row:
            raise ValueError("missing zerodha credentials")
        api_key = decrypt_value(row.api_key_cipher)
        access_token = decrypt_value(row.access_token_cipher)
        generated_at = row.access_token_generated_at
        expires_at = zerodha_auth.session_expiry_utc(generated_at) if generated_at else None
        active = bool(access_token) and zerodha_auth.is_session_active(generated_at)
        return BrokerSessionStatusOut(
            broker=code,
            account_id=acc.id,
            session_active=active,
            automation_supported=True,
            automation_enabled=acc.automation_enabled,
            automation_mode=acc.automation_mode,
            login_url=zerodha_auth.build_login_url(api_key, state=acc.id),
            has_access_token=bool(access_token),
            token_generated_at=generated_at,
            token_expires_at=expires_at,
            fields_required=[] if acc.automation_enabled else ["request_token"],
            guidance=(
                "Official flow: use the Zerodha login URL, capture the request_token from the "
                "redirect, then call POST /sessions/zerodha. Optional experimental automation "
                "can use stored user_id + password + TOTP secret to obtain the request_token "
                "through Zerodha's web login endpoints."
            ),
        )

    if code == "upstox":
        row = acc.upstox
        if not row:
            raise ValueError("missing upstox credentials")
        api_key = decrypt_value(row.api_key_cipher)
        redirect_uri = decrypt_value(row.redirect_uri_cipher)
        access_token = decrypt_value(row.access_token_cipher)
        generated_at = row.access_token_generated_at
        return BrokerSessionStatusOut(
            broker=code,
            account_id=acc.id,
            session_active=bool(access_token),
            automation_supported=True,
            automation_enabled=acc.automation_enabled,
            automation_mode=acc.automation_mode,
            login_url=upstox_auth.build_login_url(
                api_key=api_key,
                redirect_uri=redirect_uri,
                state=acc.id,
            ),
            has_access_token=bool(access_token),
            token_generated_at=generated_at,
            token_expires_at=acc.session_expires_at,
            fields_required=["authorization_code"],
            guidance=(
                "Upstox uses OAuth 2.0 and requires the user to log in on upstox.com. "
                "Use the login_url, capture the authorization code from the redirect, "
                "then call POST /sessions/upstox. Upstox also supports an official "
                "semi-automated token-request flow that delivers the token to a configured "
                "notifier webhook after the user approves it in Upstox."
            ),
        )

    if code == "dhan":
        row = acc.dhan
        if not row:
            raise ValueError("missing dhan credentials")
        access_token = decrypt_value(row.access_token_cipher)
        can_auto = bool(row.pin_cipher and row.totp_secret_cipher)
        guidance = (
            "Use Login with Dhan from the broker account page. Ananta opens Dhan consent login, "
            "reads tokenId when Dhan redirects to the registered frontend URL, and activates the "
            "session automatically through POST /sessions/dhan. Manual fallback is only needed if "
            "automatic callback completion fails. Official automation is available if client_id, "
            "pin, and totp_secret are stored."
        )
        return BrokerSessionStatusOut(
            broker=code,
            account_id=acc.id,
            session_active=bool(access_token) and _is_active(row.access_token_expires_at),
            automation_supported=True,
            automation_enabled=acc.automation_enabled,
            automation_mode=acc.automation_mode,
            has_access_token=bool(access_token),
            token_generated_at=row.access_token_generated_at,
            token_expires_at=row.access_token_expires_at,
            fields_required=["token_id"] if not can_auto else [],
            guidance=guidance,
        )

    if code == "angel":
        row = acc.angel
        if not row:
            raise ValueError("missing angel credentials")
        jwt_token = decrypt_value(row.jwt_token_cipher)
        return BrokerSessionStatusOut(
            broker=code,
            account_id=acc.id,
            session_active=bool(jwt_token) and _is_active(acc.session_expires_at),
            automation_supported=True,
            automation_enabled=acc.automation_enabled,
            automation_mode=acc.automation_mode,
            has_access_token=bool(jwt_token),
            token_generated_at=row.jwt_token_generated_at,
            token_expires_at=acc.session_expires_at,
            fields_required=["client_code", "pin", "totp"] if not row.totp_secret_cipher else [],
            guidance=(
                "SmartAPI sessions require login-based token regeneration. Manual refresh uses "
                "POST /sessions/angel. If pin and totp_secret are stored, the backend can "
                "attempt daily automated regeneration."
            ),
        )

    if code == "groww":
        row = acc.groww
        if not row:
            raise ValueError("missing groww credentials")
        access_token = decrypt_value(row.access_token_cipher)
        api_key = decrypt_value(row.api_key_cipher).strip()
        api_secret = decrypt_value(row.api_secret_cipher).strip()
        has_approval_flow = bool(api_key and api_secret)
        has_totp_flow = bool(row.totp_token_cipher and row.totp_secret_cipher)
        if has_totp_flow:
            guidance = (
                "Groww TOTP mode is configured. The backend can refresh using totp_token + "
                "totp_secret (manual or automated)."
            )
        elif has_approval_flow:
            guidance = (
                "Groww approval mode is configured. The backend can refresh access tokens "
                "using api_key + api_secret."
            )
        else:
            guidance = (
                "Groww session is manual right now. Configure either api_key + api_secret "
                "(approval mode) or totp_token + totp_secret (TOTP mode) for automated refresh."
            )
        return BrokerSessionStatusOut(
            broker=code,
            account_id=acc.id,
            session_active=bool(access_token) and _is_active(row.access_token_expires_at),
            automation_supported=True,
            automation_enabled=has_totp_flow or has_approval_flow,
            automation_mode=acc.automation_mode,
            has_access_token=bool(access_token),
            token_generated_at=row.access_token_generated_at,
            token_expires_at=row.access_token_expires_at,
            fields_required=[]
            if (has_totp_flow or has_approval_flow)
            else ["access_token or api_key+api_secret or totp_token+totp_secret"],
            guidance=guidance,
        )

    if code == "indmoney":
        row = acc.indmoney
        if not row:
            raise ValueError("missing indmoney credentials")
        access_token = decrypt_value(row.access_token_cipher)
        has_totp = bool(row.client_id_cipher and row.mpin_cipher and row.totp_secret_cipher)
        return BrokerSessionStatusOut(
            broker=code,
            account_id=acc.id,
            session_active=bool(access_token) and _is_active(row.access_token_expires_at),
            automation_supported=True,
            automation_enabled=has_totp,
            automation_mode=acc.automation_mode,
            has_access_token=bool(access_token),
            token_generated_at=row.access_token_generated_at,
            token_expires_at=row.access_token_expires_at,
            fields_required=[] if has_totp else ["access_token or client_id+mpin+totp_secret"],
            guidance=(
                "INDmoney TOTP automation is configured. Ananta generates one token per day and reuses it; "
                "do not run token generation concurrently from another machine."
                if has_totp
                else "INDmoney needs a portal access token, or Client ID, MPIN, and TOTP secret for daily automation."
            ),
        )

    if code == "kotak":
        row = acc.kotak
        if not row:
            raise ValueError("missing kotak credentials")
        has_session = bool(row.session_bundle_cipher and decrypt_value(row.session_bundle_cipher))
        return BrokerSessionStatusOut(
            broker=code,
            account_id=acc.id,
            session_active=has_session and _is_active(acc.session_expires_at),
            automation_supported=True,
            automation_enabled=acc.automation_enabled,
            automation_mode=acc.automation_mode,
            has_access_token=has_session,
            token_generated_at=row.session_bundle_generated_at,
            token_expires_at=acc.session_expires_at,
            fields_required=["mobile_number", "totp", "mpin"] if not row.totp_secret_cipher else [],
            guidance=(
                "Kotak Neo needs the portal consumer token plus a TOTP + MPIN trade session. "
                "Manual refresh uses POST /sessions/kotak. If mobile_number, mpin, and "
                "totp_secret are stored, the backend can rebuild the session automatically."
            ),
        )

    raise ValueError(f"unsupported broker {code}")


def refresh_dhan_session(db: Session, acc: BrokerAccount) -> tuple[bool, str]:
    row = acc.dhan
    if not row:
        return False, "missing dhan credentials"
    now = _now_utc()
    access_token = decrypt_value(row.access_token_cipher)

    can_generate_with_totp = bool(row.pin_cipher and row.totp_secret_cipher)
    if can_generate_with_totp:
        payload, err = dhan_auth.generate_access_token_with_totp(
            client_id=decrypt_value(row.client_id_cipher),
            pin=decrypt_value(row.pin_cipher),
            totp=_totp(decrypt_value(row.totp_secret_cipher)),
        )
        if err or not payload:
            return False, err or "failed"
        row.access_token_cipher = encrypt_value(payload["access_token"])
        row.access_token_generated_at = now
        row.access_token_expires_at = dhan_auth.parse_expiry(payload.get("expiry_time")) or dhan_auth.default_expiry_from_now()
        acc.automation_enabled = True
        acc.automation_mode = "dhan_totp"
        _set_session_state(acc, status="active", expires_at=row.access_token_expires_at, error=None)
        mark_session_healthy(db, acc, verified_at=now)
    elif access_token and _is_active(row.access_token_expires_at):
        # Dhan's RenewToken endpoint is only valid for tokens generated directly
        # from Dhan Web. Consent-flow tokenIds do not carry their origin in our
        # credential model, so preserve a still-valid consent token instead of
        # calling an incompatible renewal endpoint and marking it invalid.
        _set_session_state(acc, status="active", expires_at=row.access_token_expires_at, error=None)
        mark_session_healthy(db, acc, verified_at=acc.last_verified_at or now)
    else:
        return False, "Dhan access token expired; use Login with Dhan or store PIN + TOTP for automatic generation"

    db.add(row)
    db.add(acc)
    db.commit()
    return True, ""


def refresh_arrow_session(db: Session, acc: BrokerAccount) -> tuple[bool, str]:
    row = acc.arrow
    if not row:
        return False, "missing Arrow credentials"
    current_token = decrypt_value(row.access_token_cipher)
    if current_token and _is_active(row.access_token_expires_at):
        _set_session_state(acc, status="active", expires_at=row.access_token_expires_at, error=None)
        mark_session_healthy(db, acc, verified_at=acc.last_verified_at or _now_utc())
        db.add(acc)
        db.commit()
        return True, ""
    if not (row.login_user_id_cipher and row.login_password_cipher and row.totp_secret_cipher):
        return False, "Arrow access token expired; complete Login with Arrow"
    payload, err = arrow_auth.auto_login(
        app_id=decrypt_value(row.app_id_cipher),
        app_secret=decrypt_value(row.app_secret_cipher),
        user_id=decrypt_value(row.login_user_id_cipher),
        password=decrypt_value(row.login_password_cipher),
        totp=_totp(decrypt_value(row.totp_secret_cipher)),
    )
    if err or not payload:
        return False, err or "Arrow automated login failed"
    now = _now_utc()
    expires_at = arrow_auth.token_expiry(now)
    row.access_token_cipher = encrypt_value(payload["access_token"])
    row.session_user_id_cipher = encrypt_value(payload["user_id"]) if payload.get("user_id") else None
    row.access_token_generated_at = now
    row.access_token_expires_at = expires_at
    _set_session_state(acc, status="active", expires_at=expires_at, error=None)
    mark_session_healthy(db, acc, verified_at=now)
    db.add(row)
    db.add(acc)
    db.commit()
    return True, ""


def refresh_zerodha_session_experimental(db: Session, acc: BrokerAccount) -> tuple[SessionZerodhaRefreshOut | None, str | None]:
    row = acc.zerodha
    if not row or not row.login_user_id_cipher or not row.login_password_cipher or not row.totp_secret_cipher:
        return None, "experimental Zerodha automation needs login_user_id, login_password, and totp_secret"
    try:
        totp_value = zerodha_auth.generate_totp(decrypt_value(row.totp_secret_cipher))
    except Exception as exc:
        return None, f"invalid zerodha totp_secret: {exc}"
    request_token, err = zerodha_auth.fetch_request_token_with_web_login(
        api_key=decrypt_value(row.api_key_cipher),
        user_id=decrypt_value(row.login_user_id_cipher),
        password=decrypt_value(row.login_password_cipher),
        totp_value=totp_value,
    )
    if err or not request_token:
        return None, err or "failed to get request_token"
    ok, err = __import__("app.services.broker_accounts", fromlist=["apply_zerodha_session"]).apply_zerodha_session(
        db, acc, request_token
    )
    if not ok:
        return None, err or "failed to exchange request_token"
    refreshed = db.get(BrokerAccount, acc.id)
    if not refreshed or not refreshed.zerodha or not refreshed.zerodha.access_token_generated_at:
        return None, "session exchange did not persist correctly"
    generated_at = refreshed.zerodha.access_token_generated_at
    return SessionZerodhaRefreshOut(
        request_token=request_token,
        access_token_generated_at=generated_at,
        access_token_expires_at=zerodha_auth.session_expiry_utc(generated_at),
        guidance=(
            "This flow is experimental and relies on Zerodha web-login endpoints rather than "
            "the official Kite Connect redirect flow."
        ),
    ), None


UPSTOX_APPROVAL_WINDOW = timedelta(minutes=10)


def request_upstox_access_token(db: Session, acc: BrokerAccount) -> tuple[SessionUpstoxRequestOut | None, str | None]:
    row = acc.upstox
    if not row or not row.session_user_id_cipher:
        return None, "Link this account through Upstox OAuth before requesting approval."
    started = _now_utc()
    if (pending := _as_utc(row.token_request_expires_at)) and pending > started:
        return None, "An Upstox approval is already pending."
    payload, err = upstox_auth.request_access_token(
        api_key=decrypt_value(row.api_key_cipher),
        api_secret=decrypt_value(row.api_secret_cipher),
    )
    if err or not payload:
        return None, err or "Upstox did not confirm the request."
    expiry = upstox_auth.provider_timestamp(payload.get("token_request_expires_at"))
    if not expiry or expiry <= _now_utc():
        return None, "Upstox did not return an active approval expiry."
    row.token_request_expires_at = min(expiry, started + UPSTOX_APPROVAL_WINDOW)
    deadline = row.token_request_expires_at
    db.commit()
    return SessionUpstoxRequestOut(
        account_id=acc.id,
        token_request_expires_at=deadline,
        notifier_url=_public_app_url("/api/broker-callbacks/upstox/notifier") or payload.get("notifier_url"),
        guidance="Approve the request in Upstox before the displayed expiry.",
    ), None


def consume_upstox_notifier(db: Session, payload: dict) -> BrokerAccount | None:
    if not isinstance(payload, dict) or payload.get("message_type") != "access_token" or payload.get("token_type") != "Bearer":
        return None
    client_id, user_id, token = (payload.get(field) for field in ("client_id", "user_id", "access_token"))
    if not all(isinstance(value, str) and value and value.isascii() and value.isprintable() and " " not in value
               for value in (client_id, user_id, token)):
        return None
    issued = upstox_auth.provider_timestamp(payload.get("issued_at"))
    expiry = upstox_auth.provider_timestamp(payload.get("expires_at"))
    now = _now_utc()
    if issued is None or expiry is None or not now - UPSTOX_APPROVAL_WINDOW <= issued <= now < expiry:
        return None
    creds = UpstoxCredentials
    candidates = db.scalars(select(creds).where(creds.token_request_expires_at > now)).all()
    matches = [
        row for row in candidates if row.session_user_id_cipher
        and decrypt_value(row.api_key_cipher) == client_id
        and decrypt_value(row.session_user_id_cipher) == user_id
    ]
    if len(matches) != 1:
        return None
    row = matches[0]
    account_id, deadline, previous = row.account_id, row.token_request_expires_at, row.access_token_generated_at
    api_key_cipher, user_cipher = row.api_key_cipher, row.session_user_id_cipher
    age = _as_utc(previous)
    if (age and issued <= age) or (row.access_token_cipher and decrypt_value(row.access_token_cipher) == token):
        return None
    db.rollback()
    if upstox_auth.profile_identity(token) != user_id:
        return None
    now = _now_utc()
    if expiry <= now:
        return None
    updated = db.execute(update(creds).where(
        creds.account_id == account_id, creds.token_request_expires_at == deadline,
        creds.token_request_expires_at > now, creds.access_token_generated_at == previous,
        creds.api_key_cipher == api_key_cipher, creds.session_user_id_cipher == user_cipher,
    ).values(
        access_token_cipher=encrypt_value(token), access_token_generated_at=issued,
        token_request_expires_at=None, extended_token_cipher=None,
    ))
    if updated.rowcount != 1:
        db.rollback()
        return None
    account = db.get(BrokerAccount, account_id)
    if account is None:
        db.rollback()
        return None
    _set_session_state(account, status="active", expires_at=expiry, error=None)
    mark_session_healthy(db, account, verified_at=now)
    db.commit()
    return account


def start_dhan_consent(acc: BrokerAccount) -> SessionStartOut:
    row = acc.dhan
    if not row:
        raise ValueError("missing dhan credentials")
    consent_app_id, err = dhan_auth.generate_consent(
        app_id=decrypt_value(row.app_id_cipher),
        app_secret=decrypt_value(row.app_secret_cipher),
        client_id=decrypt_value(row.client_id_cipher),
    )
    if err or not consent_app_id:
        raise ValueError(err or "failed to generate Dhan consent")
    return SessionStartOut(
        account_id=acc.id,
        broker="dhan",
        login_url=dhan_auth.build_consent_login_url(consent_app_id),
        state=consent_app_id,
        guidance=(
            "Open the login_url in the browser and complete Dhan login and 2FA. Dhan will "
            "redirect tokenId to the frontend URL registered for this API key, and Ananta "
            "will consume it automatically."
        ),
    )


def refresh_angel_session(db: Session, acc: BrokerAccount) -> tuple[bool, str]:
    row = acc.angel
    if not row or not row.pin_cipher or not row.totp_secret_cipher:
        return False, "angel automation needs pin and totp_secret"
    jwt_t, feed, err = angel_auth.login(
        api_key=decrypt_value(row.api_key_cipher),
        client_code=decrypt_value(row.client_code_cipher),
        pin=decrypt_value(row.pin_cipher),
        totp=_totp(decrypt_value(row.totp_secret_cipher)),
    )
    if err or not jwt_t:
        return False, err or "failed"
    now = _now_utc()
    row.jwt_token_cipher = encrypt_value(jwt_t)
    row.feed_token_cipher = encrypt_value(feed) if feed else None
    row.jwt_token_generated_at = now
    expires_at = now + timedelta(hours=24)
    _set_session_state(acc, status="active", expires_at=expires_at, error=None)
    mark_session_healthy(db, acc, verified_at=now)
    db.add(row)
    db.add(acc)
    db.commit()
    return True, ""


def refresh_groww_session(
    db: Session,
    acc: BrokerAccount,
    body: SessionGrowwIn | None = None,
) -> tuple[bool, str]:
    row = acc.groww
    if not row:
        return False, "missing groww credentials"
    approval_api_key = decrypt_value(row.api_key_cipher).strip()
    approval_api_secret = decrypt_value(row.api_secret_cipher).strip()

    token: str | None = None
    err: str | None = None
    if body and body.access_token:
        token = body.access_token.strip()
    elif body and body.totp:
        if not row.totp_token_cipher:
            return False, "missing stored Groww totp_token"
        token, err = groww_auth.access_token_from_totp(
            totp_token=decrypt_value(row.totp_token_cipher),
            totp=body.totp.strip(),
        )
    elif acc.automation_enabled and row.totp_token_cipher and row.totp_secret_cipher:
        token, err = groww_auth.access_token_from_totp(
            totp_token=decrypt_value(row.totp_token_cipher),
            totp=_totp(decrypt_value(row.totp_secret_cipher)),
        )
    elif approval_api_key and approval_api_secret:
        token, err = groww_auth.refresh_access_token(
            api_key=approval_api_key,
            api_secret=approval_api_secret,
        )
    if err or not token:
        return False, err or "failed"

    now = _now_utc()
    expires_at = _next_groww_expiry_utc(now)
    row.access_token_cipher = encrypt_value(token)
    row.access_token_generated_at = now
    row.access_token_expires_at = expires_at
    _set_session_state(acc, status="active", expires_at=expires_at, error=None)
    mark_session_healthy(db, acc, verified_at=now)
    db.add(row)
    db.add(acc)
    db.commit()
    return True, ""


def refresh_kotak_session(db: Session, acc: BrokerAccount) -> tuple[bool, str]:
    row = acc.kotak
    if not row or not row.mobile_number_cipher or not row.mpin_cipher or not row.totp_secret_cipher:
        return False, "kotak automation needs mobile_number, mpin, and totp_secret"
    bundle, err = kotak_auth.totp_mpin_session(
        ucc=decrypt_value(row.ucc_cipher),
        portal_access_token=decrypt_value(row.portal_access_token_cipher),
        mobile_number=decrypt_value(row.mobile_number_cipher),
        totp=_totp(decrypt_value(row.totp_secret_cipher)),
        mpin=decrypt_value(row.mpin_cipher),
    )
    if err or not bundle:
        return False, err or "failed"
    now = _now_utc()
    row.session_bundle_cipher = encrypt_value(bundle)
    row.session_bundle_generated_at = now
    expires_at = now + timedelta(hours=24)
    _set_session_state(acc, status="active", expires_at=expires_at, error=None)
    mark_session_healthy(db, acc, verified_at=now)
    db.add(row)
    db.add(acc)
    db.commit()
    return True, ""


def update_indmoney_access_token(db: Session, acc: BrokerAccount, access_token: str) -> tuple[bool, str]:
    row = acc.indmoney
    if not row:
        return False, "missing indmoney credentials"
    now = _now_utc()
    expires_at = now + timedelta(hours=24)
    row.access_token_cipher = encrypt_value(access_token)
    row.access_token_generated_at = now
    row.access_token_expires_at = expires_at
    _set_session_state(acc, status="active", expires_at=expires_at, error=None)
    mark_session_healthy(db, acc, verified_at=now)
    db.add(row)
    db.add(acc)
    db.commit()
    return True, ""


def refresh_indmoney_session(db: Session, acc: BrokerAccount, totp: str | None = None) -> tuple[bool, str]:
    row = acc.indmoney
    if not row or not row.client_id_cipher or not row.mpin_cipher or not row.totp_secret_cipher:
        return False, "INDmoney TOTP automation needs client_id, mpin, and totp_secret"
    try:
        totp_value = (totp or _totp(decrypt_value(row.totp_secret_cipher))).strip()
    except Exception as exc:
        return False, f"invalid INDmoney totp_secret: {exc}"
    if len(totp_value) != 6 or not totp_value.isdigit():
        return False, "INDmoney TOTP must be a current 6-digit code"
    token, err = indmoney_auth.generate_access_token(
        client_id=decrypt_value(row.client_id_cipher),
        mpin=decrypt_value(row.mpin_cipher),
        totp=totp_value,
    )
    if err or not token:
        return False, err or "INDmoney token generation failed"
    return update_indmoney_access_token(db, acc, token)


def process_account_maintenance(db: Session, acc: BrokerAccount) -> None:
    code = acc.broker_code
    if code == "arrow":
        status = get_broker_session_status(acc)
        if status.session_active:
            mark_session_healthy(db, acc, verified_at=acc.last_verified_at)
            db.add(acc)
            db.commit()
            return
        ok, msg = refresh_arrow_session(db, acc)
        if ok:
            return
        user_message = _session_action_message(acc, msg)
        _set_session_state(acc, status="action_required", expires_at=status.token_expires_at, error=user_message)
        _create_notification_once_per_day(
            db,
            user_id=acc.user_id,
            account_id=acc.id,
            broker_code=code,
            kind="session_refresh_failed" if acc.automation_enabled else "session_action_required",
            title=f"{acc.label}: Arrow login required",
            message=user_message,
            level="warning",
        )
        db.add(acc)
        db.commit()
        return
    if code == "zerodha":
        status = get_broker_session_status(acc)
        if not status.session_active and acc.automation_enabled:
            refreshed, err = refresh_zerodha_session_experimental(db, acc)
            if refreshed is not None:
                return
            user_message = _session_action_message(acc, err or status.guidance)
            _set_session_state(acc, status="action_required", expires_at=status.token_expires_at, error=user_message)
            _create_notification_once_per_day(
                db,
                user_id=acc.user_id,
                account_id=acc.id,
                broker_code=code,
                kind="session_refresh_failed",
                title=f"{acc.label}: Zerodha experimental refresh failed",
                message=user_message,
                level="warning",
            )
        elif not status.session_active:
            user_message = _session_action_message(acc, status.guidance)
            _set_session_state(acc, status="action_required", expires_at=status.token_expires_at, error=user_message)
            _create_notification_once_per_day(
                db,
                user_id=acc.user_id,
                account_id=acc.id,
                broker_code=code,
                kind="session_action_required",
                title=f"{acc.label}: Zerodha login required",
                message=user_message,
                level="warning",
            )
        db.add(acc)
        db.commit()
        return

    if code == "upstox":
        status = get_broker_session_status(acc)
        if not status.session_active:
            user_message = _session_action_message(acc, status.guidance)
            _set_session_state(acc, status="action_required", expires_at=status.token_expires_at, error=user_message)
            _create_notification_once_per_day(
                db,
                user_id=acc.user_id,
                account_id=acc.id,
                broker_code=code,
                kind="session_action_required",
                title=f"{acc.label}: Upstox login required",
                message=user_message,
                level="warning",
            )
        db.add(acc)
        db.commit()
        return

    if code == "indmoney":
        status = get_broker_session_status(acc)
        if acc.automation_enabled and not status.session_active and acc.session_status != "action_required":
            ok, msg = refresh_indmoney_session(db, acc)
            if ok:
                return
            status = get_broker_session_status(acc)
            detail = msg
        else:
            detail = status.guidance
        if not status.session_active:
            user_message = _session_action_message(acc, detail)
            _set_session_state(acc, status="action_required", expires_at=status.token_expires_at, error=user_message)
            _create_notification_once_per_day(
                db,
                user_id=acc.user_id,
                account_id=acc.id,
                broker_code=code,
                kind="session_action_required",
                title=f"{acc.label}: INDmoney session update required",
                message=user_message,
                level="warning",
            )
        db.add(acc)
        db.commit()
        return

    if code == "dhan":
        status = get_broker_session_status(acc)
        ok, msg = refresh_dhan_session(db, acc)
        if ok:
            return
        if status.session_active:
            # A transient TOTP generation failure must not invalidate the token
            # that is still accepted by Dhan. The five-minute retry pass below
            # will try again while it approaches expiry.
            acc.last_error = None
            acc.session_status = "active"
            db.add(acc)
            db.commit()
            return
        user_message = _session_action_message(acc, msg)
        _set_session_state(acc, status="action_required", expires_at=acc.session_expires_at, error=user_message)
        _create_notification_once_per_day(
            db,
            user_id=acc.user_id,
            account_id=acc.id,
            broker_code=code,
            kind="session_refresh_failed",
            title=f"{acc.label}: Dhan session refresh failed",
            message=user_message,
            level="warning",
        )
        db.add(acc)
        db.commit()
        return

    refreshers = {
        "angel": refresh_angel_session,
        "groww": lambda inner_db, inner_acc: refresh_groww_session(inner_db, inner_acc, None),
        "kotak": refresh_kotak_session,
    }
    refresher = refreshers.get(code)
    if refresher is None:
        return
    ok, msg = refresher(db, acc)
    if not ok:
        user_message = _session_action_message(acc, msg)
        _set_session_state(acc, status="action_required", expires_at=acc.session_expires_at, error=user_message)
        _create_notification_once_per_day(
            db,
            user_id=acc.user_id,
            account_id=acc.id,
            broker_code=code,
            kind="session_refresh_failed",
            title=f"{acc.label}: {code} session refresh failed",
            message=user_message,
            level="warning",
        )
        db.add(acc)
        db.commit()


def run_expiring_dhan_maintenance_once() -> None:
    """Retry official Dhan TOTP generation near expiry without waiting a day."""
    db = SessionLocal()
    try:
        accounts = list(
            db.scalars(
                select(BrokerAccount).where(
                    BrokerAccount.is_active.is_(True),
                    BrokerAccount.broker_code == "dhan",
                )
            ).all()
        )
        retry_before = _now_utc() + timedelta(hours=4)
        for acc in accounts:
            status = get_broker_session_status(acc)
            can_generate_with_totp = not status.fields_required
            if not acc.automation_enabled and not can_generate_with_totp:
                continue
            expires_at = _as_utc(status.token_expires_at)
            if not status.session_active or expires_at is None or expires_at <= retry_before:
                process_account_maintenance(db, acc)
    finally:
        db.close()


def run_expiring_arrow_maintenance_once() -> None:
    """Refresh or notify for Arrow's rolling 24-hour tokens between daily passes."""
    db = SessionLocal()
    try:
        accounts = list(
            db.scalars(
                select(BrokerAccount).where(
                    BrokerAccount.is_active.is_(True),
                    BrokerAccount.broker_code == "arrow",
                )
            ).all()
        )
        retry_before = _now_utc() + timedelta(hours=1)
        for acc in accounts:
            status = get_broker_session_status(acc)
            expires_at = _as_utc(status.token_expires_at)
            if not status.session_active or expires_at is None or expires_at <= retry_before:
                process_account_maintenance(db, acc)
    finally:
        db.close()


def run_expiring_indmoney_maintenance_once() -> None:
    """Renew INDmoney TOTP tokens before their 24-hour expiry.

    This runs frequently so a token first issued after the daily pass is still
    renewed before it expires. A failure becomes action-required rather than
    being retried on every maintenance loop, protecting the provider's TOTP
    lockout budget.
    """
    db = SessionLocal()
    try:
        accounts = list(
            db.scalars(
                select(BrokerAccount).where(
                    BrokerAccount.is_active.is_(True),
                    BrokerAccount.broker_code == "indmoney",
                    BrokerAccount.automation_enabled.is_(True),
                )
            ).all()
        )
        retry_before = _now_utc() + timedelta(hours=1)
        for acc in accounts:
            if acc.session_status == "action_required":
                continue
            status = get_broker_session_status(acc)
            expires_at = _as_utc(status.token_expires_at)
            if not status.session_active or expires_at is None or expires_at <= retry_before:
                # The INDstocks API allows only one generation per 60 seconds;
                # only issue near expiry, then persist the new 24-hour token.
                ok, message = refresh_indmoney_session(db, acc)
                if not ok:
                    user_message = _session_action_message(acc, message)
                    _set_session_state(acc, status="action_required", expires_at=status.token_expires_at, error=user_message)
                    _create_notification_once_per_day(
                        db,
                        user_id=acc.user_id,
                        account_id=acc.id,
                        broker_code="indmoney",
                        kind="session_refresh_failed",
                        title=f"{acc.label}: INDmoney session refresh failed",
                        message=user_message,
                        level="warning",
                    )
                    db.add(acc)
                    db.commit()
    finally:
        db.close()


def run_daily_maintenance_once() -> None:
    global _last_maintenance_date
    now_ist = datetime.now(tz=IST)
    if now_ist.time() < MAINTENANCE_TIME_IST:
        return
    # Session refresh costs a broker round trip and can trip an action-required
    # notification. On a holiday the session still needs renewing, so this pass
    # deliberately keeps running; only the instrument pass is market-bound.
    if _last_maintenance_date == now_ist.date():
        return
    db = SessionLocal()
    try:
        accounts = list(db.scalars(select(BrokerAccount).where(BrokerAccount.is_active.is_(True))).all())
        for acc in accounts:
            process_account_maintenance(db, acc)
        _last_maintenance_date = now_ist.date()
    finally:
        db.close()


def run_daily_instrument_sync_once() -> None:
    global _last_instrument_sync_date
    now_ist = datetime.now(tz=IST)
    if now_ist.time() < INSTRUMENT_SYNC_TIME_IST:
        return
    if _last_instrument_sync_date == now_ist.date():
        return
    from app.services.market_calendar import is_trading_day

    if not is_trading_day(now_ist.date()):
        # No new master is published on a holiday; mark the day done so the
        # loop does not retry it every five minutes.
        _last_instrument_sync_date = now_ist.date()
        logger.info("Instrument sync skipped: market holiday (%s)", now_ist.date().isoformat())
        return
    from app.services import broker_data

    db = SessionLocal()
    try:
        from broker.core.instrument_store import latest_sync_run

        accounts = list(db.scalars(select(BrokerAccount).where(BrokerAccount.is_active.is_(True))).all())
        processed_brokers: set[str] = set()
        for acc in accounts:
            if acc.broker_code in processed_brokers:
                continue
            processed_brokers.add(acc.broker_code)
            if acc.broker_code == "arrow":
                last_run = latest_sync_run(db, "arrow")
                if last_run and last_run.status in {"completed", "preserved"} and last_run.started_at:
                    started_at = last_run.started_at.replace(tzinfo=UTC).astimezone(IST)
                    if started_at.date() == now_ist.date():
                        continue
            result = broker_data.sync_instruments_to_csv(db, acc)
            if result.sync_status not in {"completed", "preserved"}:
                _create_notification_once_per_day(
                    db,
                    user_id=acc.user_id,
                    account_id=acc.id,
                    broker_code=acc.broker_code,
                    kind="instrument_sync_failed",
                    title=f"{acc.label}: instrument sync failed",
                    message=result.error or "instrument sync failed",
                    level="warning",
                )
        _last_instrument_sync_date = now_ist.date()
    finally:
        db.close()


def run_user_maintenance(db: Session, user_id: str) -> int:
    accounts = list(
        db.scalars(
            select(BrokerAccount).where(
                BrokerAccount.user_id == user_id,
                BrokerAccount.is_active.is_(True),
            )
        ).all()
    )
    for acc in accounts:
        process_account_maintenance(db, acc)
    return len(accounts)


async def maintenance_loop(stop_event: asyncio.Event) -> None:
    initial_cycle = True
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=30)
        return
    except asyncio.TimeoutError:
        pass
    while not stop_event.is_set():
        try:
            from app.services import system_maintenance

            system_maintenance.run_scheduled_maintenance_once()
        except Exception:
            pass
        try:
            from app.services.deployment_updates import run_deployment_update_check_once

            run_deployment_update_check_once(force=initial_cycle)
        except Exception:
            pass
        try:
            run_daily_maintenance_once()
        except Exception:
            pass
        try:
            run_expiring_dhan_maintenance_once()
        except Exception:
            pass
        try:
            run_expiring_arrow_maintenance_once()
        except Exception:
            pass
        try:
            run_expiring_indmoney_maintenance_once()
        except Exception:
            pass
        try:
            run_daily_instrument_sync_once()
        except Exception:
            pass
        if initial_cycle:
            try:
                from app.services.instrument_sync_jobs import run_startup_instrument_sync_pass

                run_startup_instrument_sync_pass()
            except Exception:
                pass
        try:
            from app.services import broker_data_preferences

            broker_data_preferences.run_holdings_refresh_cycle(force=False)
        except Exception:
            pass
        initial_cycle = False
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=300)
        except asyncio.TimeoutError:
            continue
