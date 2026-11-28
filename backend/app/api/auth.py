"""Authentication: OAuth2 password flow issuing short-lived JWT access tokens."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm

from ..core.config import get_settings
from ..core.security import LoginThrottle, create_access_token, hash_password, needs_rehash, verify_password
from ..schemas import DomainRef, TokenResponse, UserOut
from ..services import audit
from ..services.users import get_user_by_email, update_password_hash, user_domains
from .deps import DB, AppSettings, User

router = APIRouter(prefix="/api/auth", tags=["auth"])

_settings = get_settings()
_throttle = LoginThrottle(_settings.login_max_failures, _settings.login_lockout_minutes * 60)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/login", response_model=TokenResponse, summary="Log in with email + password")
def login(form: Annotated[OAuth2PasswordRequestForm, Depends()], request: Request, conn: DB,
          settings: AppSettings) -> TokenResponse:
    """`username` is the user's email (OAuth2 form field name)."""
    email, ip = form.username.strip(), _client_ip(request)

    wait = _throttle.retry_after(email, ip)
    if wait:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            detail=f"Too many failed attempts. Try again in {wait // 60 + 1} minute(s).",
                            headers={"Retry-After": str(wait)})

    user = get_user_by_email(conn, email)
    # verify_password always does the full Argon2 work, even for unknown emails (no timing leak)
    ok = verify_password(user["password_hash"] if user else None, form.password)
    if not ok or not user["is_active"]:
        _throttle.record_failure(email, ip)
        audit.record(conn, "auth.login_failed", actor_email=email, details={"ip": ip})
        # one message for every failure: never reveal whether the email exists
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password",
                            headers={"WWW-Authenticate": "Bearer"})

    _throttle.reset(email, ip)
    if needs_rehash(user["password_hash"]):
        update_password_hash(conn, user["user_id"], hash_password(form.password))
    token, expires_in = create_access_token(settings, str(user["user_id"]), user["email"], user["role"])
    audit.record(conn, "auth.login_succeeded", actor_id=user["user_id"], actor_email=user["email"],
                 details={"ip": ip})
    return TokenResponse(access_token=token, expires_in=expires_in)


@router.get("/me", response_model=UserOut, summary="Current user and the domains they can access")
def me(user: User, conn: DB) -> UserOut:
    return UserOut(user_id=user.user_id, email=user.email, full_name=user.full_name, role=user.role,
                   domains=[DomainRef(**d) for d in user_domains(conn, user)])
