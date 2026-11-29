"""Shared FastAPI dependencies: database connection, current user, role checks."""
from __future__ import annotations

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from psycopg import Connection

from ..core.config import Settings, get_settings
from ..core.db import get_conn
from ..core.security import TokenError, decode_access_token
from ..services.users import CurrentUser, load_current_user

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")

DB = Annotated[Connection, Depends(get_conn)]
AppSettings = Annotated[Settings, Depends(get_settings)]

_UNAUTHORIZED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Not authenticated",
    headers={"WWW-Authenticate": "Bearer"},
)


def get_current_user(token: Annotated[str, Depends(oauth2_scheme)], conn: DB,
                     settings: AppSettings) -> CurrentUser:
    try:
        claims = decode_access_token(settings, token)
    except TokenError as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail=str(e),
                            headers={"WWW-Authenticate": "Bearer"}) from e
    try:
        user_id = UUID(claims["sub"])
    except ValueError:
        raise _UNAUTHORIZED from None
    user = load_current_user(conn, user_id)
    if user is None:                      # deleted or deactivated since the token was issued
        raise _UNAUTHORIZED
    return user


User = Annotated[CurrentUser, Depends(get_current_user)]


def require_role(*roles: str) -> Callable[[CurrentUser], CurrentUser]:
    def check(user: User) -> CurrentUser:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Insufficient role")
        return user
    return check


def require_data_user(user: User) -> CurrentUser:
    """Business data (previews, extracts, assistant) is for analysts and approvers only.
    Platform admins manage metadata and access; they never read the data itself."""
    if user.role not in ("analyst", "approver"):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            detail="Platform admins manage the catalog and cannot query business data")
    return user


DataUser = Annotated[CurrentUser, Depends(require_data_user)]
