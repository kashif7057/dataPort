"""Email rendering: every notification links to the app and carries no extract data."""
import ssl
import uuid
from unittest.mock import ANY, patch

import pytest

from app.core.config import Settings
from app.services.mailer import render, send


def _set_required_settings_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://test")
    monkeypatch.setenv("READER_DATABASE_URL", "postgresql://reader")
    monkeypatch.setenv("JWT_SECRET", "j" * 40)
    monkeypatch.setenv("PII_HMAC_KEY", "p" * 40)
    monkeypatch.setenv("SMTP_HOST", "localhost")
    monkeypatch.setenv("SMTP_PORT", "1025")
    monkeypatch.setenv("SMTP_USERNAME", "")
    monkeypatch.setenv("SMTP_PASSWORD", "")
    monkeypatch.setenv("SMTP_USE_TLS", "false")
    monkeypatch.setenv("SMTP_USE_SSL", "false")


S = Settings(database_url="x", jwt_secret="x" * 40, app_base_url="http://localhost:5173")
REQ = {"request_no": 42, "request_id": uuid.uuid4(), "dataset_name": "Vendor Invoices", "requester_name": "Asha Nair",
       "row_count": 1234, "expires_text": "29 Nov 2026, 18:00", "approval_reasons": ["More than 50,000 rows"],
       "rejection_note": "Add a date range", "error_message": "timeout"}


@pytest.mark.parametrize("kind", ["completed", "failed", "approval_needed", "approved", "rejected"])
def test_render(kind):
    subject, text, html = render(kind, S, REQ)
    assert "DP-000042" in subject
    assert "http://localhost:5173/" in text and "http://localhost:5173/" in html
    assert "<script" not in html


def test_html_escapes_user_text():
    subject, text, html = render("rejected", S, {**REQ, "rejection_note": "<img src=x onerror=alert(1)>"})
    assert "<img" not in html and "&lt;img" in html


def test_send_uses_starttls_and_authentication():
    settings = Settings(database_url="x", jwt_secret="x" * 40, smtp_host="smtp.example.com", smtp_port=587,
                        smtp_username="mailer", smtp_password="secret", smtp_use_tls=True)
    with patch("app.services.mailer.smtplib.SMTP") as smtp_class:
        smtp = smtp_class.return_value.__enter__.return_value
        send(settings, ["user@example.com"], "Subject", "Text", "<p>HTML</p>")

    smtp_class.assert_called_once_with("smtp.example.com", 587, timeout=15)
    smtp.starttls.assert_called_once()
    assert isinstance(smtp.starttls.call_args.kwargs["context"], ssl.SSLContext)
    smtp.login.assert_called_once_with("mailer", "secret")
    smtp.send_message.assert_called_once()


def test_send_uses_implicit_ssl():
    settings = Settings(database_url="x", jwt_secret="x" * 40, smtp_host="smtp.example.com", smtp_port=465,
                        smtp_username="mailer", smtp_password="secret", smtp_use_ssl=True)
    with patch("app.services.mailer.smtplib.SMTP_SSL") as smtp_ssl_class:
        smtp = smtp_ssl_class.return_value.__enter__.return_value
        send(settings, ["user@example.com"], "Subject", "Text", "<p>HTML</p>")

    smtp_ssl_class.assert_called_once_with("smtp.example.com", 465, timeout=15, context=ANY)
    smtp.starttls.assert_not_called()
    smtp.login.assert_called_once_with("mailer", "secret")
    smtp.send_message.assert_called_once()


def test_send_keeps_mailpit_plain_smtp_without_auth():
    with patch("app.services.mailer.smtplib.SMTP") as smtp_class:
        smtp = smtp_class.return_value.__enter__.return_value
        send(S, ["user@example.com"], "Subject", "Text", "<p>HTML</p>")

    smtp_class.assert_called_once_with("localhost", 1025, timeout=15)
    smtp.starttls.assert_not_called()
    smtp.login.assert_not_called()
    smtp.send_message.assert_called_once()


def test_smtp_environment_settings(monkeypatch):
    from app.core.config import get_settings

    _set_required_settings_env(monkeypatch)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USERNAME", "mailer")
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setenv("SMTP_USE_TLS", "true")
    monkeypatch.setenv("SMTP_USE_SSL", "false")
    get_settings.cache_clear()
    try:
        settings = get_settings()
    finally:
        get_settings.cache_clear()

    assert settings.smtp_host == "smtp.example.com"
    assert settings.smtp_port == 587
    assert settings.smtp_username == "mailer"
    assert settings.smtp_password == "secret"
    assert settings.smtp_use_tls
    assert not settings.smtp_use_ssl


@pytest.mark.parametrize(
    ("smtp_env", "message"),
    [
        ({"SMTP_USE_TLS": "perhaps"}, "SMTP_USE_TLS must be a boolean"),
        ({"SMTP_USE_TLS": "true", "SMTP_USE_SSL": "true"}, "Set only one"),
        ({"SMTP_USERNAME": "mailer"}, "Set both SMTP_USERNAME and SMTP_PASSWORD"),
    ],
)
def test_invalid_smtp_environment_fails_fast(monkeypatch, smtp_env, message):
    from app.core.config import get_settings

    _set_required_settings_env(monkeypatch)
    for key, value in smtp_env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match=message):
            get_settings()
    finally:
        get_settings.cache_clear()
