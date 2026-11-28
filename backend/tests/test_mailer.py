"""Email rendering: every notification links to the app and carries no extract data."""
import uuid

import pytest

from app.core.config import Settings
from app.services.mailer import render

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
