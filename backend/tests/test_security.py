"""Unit tests for tokens, password hashing and the login throttle (no database needed)."""
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.core.config import Settings
from app.core.security import LoginThrottle, TokenError, create_access_token, decode_access_token

SETTINGS = Settings(database_url="postgresql://unused", jwt_secret="x" * 48)


def test_token_roundtrip():
    token, expires_in = create_access_token(SETTINGS, "user-1", "a@b.c", "analyst")
    claims = decode_access_token(SETTINGS, token)
    assert claims["sub"] == "user-1" and claims["role"] == "analyst"
    assert expires_in == SETTINGS.jwt_expire_minutes * 60


def test_expired_token_rejected():
    past = datetime.now(timezone.utc) - timedelta(hours=2)
    token, _ = create_access_token(SETTINGS, "user-1", "a@b.c", "analyst", now=past)
    with pytest.raises(TokenError, match="expired"):
        decode_access_token(SETTINGS, token)


def test_wrong_secret_rejected():
    token, _ = create_access_token(SETTINGS, "user-1", "a@b.c", "analyst")
    other = Settings(database_url="x", jwt_secret="y" * 48)
    with pytest.raises(TokenError):
        decode_access_token(other, token)


def test_alg_none_rejected():
    """Classic JWT attack: strip the signature and claim alg=none."""
    claims = decode_access_token(SETTINGS, create_access_token(SETTINGS, "u", "a@b.c", "admin")[0])
    forged = jwt.encode(claims, key=None, algorithm="none")
    with pytest.raises(TokenError):
        decode_access_token(SETTINGS, forged)


def test_tampered_role_rejected():
    token, _ = create_access_token(SETTINGS, "u", "a@b.c", "analyst")
    header, payload, sig = token.split(".")
    claims = jwt.decode(token, options={"verify_signature": False})
    claims["role"] = "admin"
    forged_payload = jwt.encode(claims, "attacker-key-" + "z" * 40, algorithm="HS256").split(".")[1]
    with pytest.raises(TokenError):
        decode_access_token(SETTINGS, f"{header}.{forged_payload}.{sig}")


def test_wrong_audience_rejected():
    token = jwt.encode({"sub": "u", "iss": "dataport", "aud": "some-other-app",
                        "iat": 1, "exp": 4_000_000_000}, SETTINGS.jwt_secret, algorithm="HS256")
    with pytest.raises(TokenError):
        decode_access_token(SETTINGS, token)


def test_throttle_locks_after_max_failures_and_resets():
    t = LoginThrottle(max_failures=3, window_seconds=900)
    for _ in range(3):
        assert t.retry_after("A@x.com", "1.1.1.1") == 0
        t.record_failure("a@x.com", "1.1.1.1")
    assert t.retry_after("a@x.com", "1.1.1.1") > 0          # locked (email is case-insensitive)
    assert t.retry_after("a@x.com", "2.2.2.2") == 0          # other IP unaffected
    t.reset("a@x.com", "1.1.1.1")
    assert t.retry_after("a@x.com", "1.1.1.1") == 0


def test_password_hashing():
    pytest.importorskip("argon2")
    from app.core.security import hash_password, verify_password

    h = hash_password("correct horse battery")
    assert h.startswith("$argon2id$")
    assert verify_password(h, "correct horse battery")
    assert not verify_password(h, "wrong")
    assert not verify_password(None, "anything")             # unknown user
