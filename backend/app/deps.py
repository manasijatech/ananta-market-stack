from __future__ import annotations

import os

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.services.rbac import Principal, ensure_principal, require_active_member
from common.backend_identity import verified_member_request
from db.auth_read import auth_mfa_state, auth_user_by_id
from db.models import User
from db.session import get_db


def verified_member_id(request: Request) -> str:
    if not verified_member_request(request):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    actor = request.headers["x-user-id"]
    request.state.verified_member_id = actor
    return actor


def _resolve_user(
    db: Session = Depends(get_db),
    user_id: str = Depends(verified_member_id),
) -> User:
    user = db.get(User, user_id)
    if user is not None:
        return user
    auth_user = auth_user_by_id(db, user_id)
    if auth_user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    display_name, email = auth_user
    user = User(id=user_id, display_name=display_name, email=email)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        user = db.get(User, user_id)
        if user:
            return user
        raise
    db.refresh(user)
    return user


def get_principal_for_setup(
    db: Session = Depends(get_db),
    user: User = Depends(_resolve_user),
) -> Principal:
    return ensure_principal(db, user)


def mfa_setup_required(db: Session, principal: Principal) -> bool:
    policy = os.getenv("AUTH_MFA_MINIMUM_POLICY", "off").strip().lower()
    enabled, confirmed = auth_mfa_state(db, principal.user.id)
    required = policy not in {"off", "admins"} or (policy == "admins" and principal.is_admin)
    return (required or enabled) and not (enabled and confirmed)


def get_current_principal(
    principal: Principal = Depends(get_principal_for_setup),
    db: Session = Depends(get_db),
) -> Principal:
    require_active_member(principal)
    if mfa_setup_required(db, principal):
        raise HTTPException(status_code=403, detail="two_factor_setup_required")
    return principal


def get_current_user(principal: Principal = Depends(get_current_principal)) -> User:
    return principal.user
