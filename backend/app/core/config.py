"""Application settings, read once from the environment (.env)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BACKEND_DIR.parent / ".env")
load_dotenv(BACKEND_DIR / ".env")


def _require(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} is not set. Add it to .env (see .env.example).")
    return value


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise RuntimeError(f"{name} must be a boolean (true/false).")


@dataclass(frozen=True)
class Settings:
    database_url: str
    jwt_secret: str
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60
    jwt_issuer: str = "dataport"
    jwt_audience: str = "dataport-web"
    cors_origins: list[str] = field(default_factory=lambda: ["http://localhost:5173"])
    login_max_failures: int = 5             # per email + IP ...
    login_lockout_minutes: int = 15         # ... within this window
    db_pool_max: int = 10
    reader_database_url: str = ""           # dataport_reader role: runs previews and extracts
    pii_hmac_key: str = ""                  # secret for HMAC masking of PII
    approval_row_threshold: int = 50_000    # more rows than this -> needs an approver
    approval_scan_threshold: int = 250_000  # summaries: more rows READ than this -> needs an approver
    chat_rate_limit: int = 30               # assistant messages per user ...
    chat_rate_window_s: int = 600           # ... per this many seconds (protects the LLM bill)
    preview_rows: int = 20
    preview_timeout_ms: int = 8_000
    checkpoint_database_url: str = ""        # LangGraph checkpoints (direct, non-pooled connection)
    smtp_host: str = "localhost"              # Mailpit locally
    smtp_port: int = 1025
    smtp_username: str = field(default="", repr=False)
    smtp_password: str = field(default="", repr=False)
    smtp_use_tls: bool = False                # STARTTLS, typically port 587
    smtp_use_ssl: bool = False                # Implicit TLS, typically port 465
    mail_from: str = "DataPort <no-reply@dataport.local>"
    app_base_url: str = "http://localhost:5173"
    export_dir: str = ""
    download_ttl_hours: int = 24
    max_active_requests: int = 5              # per user: pending + queued + running


@lru_cache
def get_settings() -> Settings:
    secret = _require("JWT_SECRET")
    if len(secret) < 32:
        raise RuntimeError("JWT_SECRET must be at least 32 characters.")
    pii_key = _require("PII_HMAC_KEY")
    if len(pii_key) < 32:
        raise RuntimeError("PII_HMAC_KEY must be at least 32 characters.")
    smtp_username = os.getenv("SMTP_USERNAME", "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD", "")
    smtp_use_tls = _env_bool("SMTP_USE_TLS")
    smtp_use_ssl = _env_bool("SMTP_USE_SSL")
    if smtp_use_tls and smtp_use_ssl:
        raise RuntimeError("Set only one of SMTP_USE_TLS or SMTP_USE_SSL.")
    if bool(smtp_username) != bool(smtp_password):
        raise RuntimeError("Set both SMTP_USERNAME and SMTP_PASSWORD, or leave both empty.")
    return Settings(
        database_url=_require("DATABASE_URL"),
        reader_database_url=_require("READER_DATABASE_URL"),
        pii_hmac_key=pii_key,
        approval_row_threshold=int(os.getenv("APPROVAL_ROW_THRESHOLD", "50000")),
        approval_scan_threshold=int(os.getenv("APPROVAL_SCAN_THRESHOLD", "250000")),
        chat_rate_limit=int(os.getenv("CHAT_RATE_LIMIT", "30")),
        chat_rate_window_s=int(os.getenv("CHAT_RATE_WINDOW_SECONDS", "600")),
        checkpoint_database_url=os.getenv("DATABASE_URL_DIRECT") or _require("DATABASE_URL"),
        smtp_host=os.getenv("SMTP_HOST") or "localhost",
        smtp_port=int(os.getenv("SMTP_PORT") or "1025"),
        smtp_username=smtp_username,
        smtp_password=smtp_password,
        smtp_use_tls=smtp_use_tls,
        smtp_use_ssl=smtp_use_ssl,
        mail_from=os.getenv("MAIL_FROM") or "DataPort <no-reply@dataport.local>",
        app_base_url=os.getenv("APP_BASE_URL", "http://localhost:5173").rstrip("/"),
        export_dir=os.getenv("EXPORT_DIR") or str(BACKEND_DIR / "exports"),
        download_ttl_hours=int(os.getenv("DOWNLOAD_TTL_HOURS", "24")),
        jwt_secret=secret,
        jwt_expire_minutes=int(os.getenv("JWT_EXPIRE_MINUTES", "60")),
        cors_origins=[o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()],
    )
