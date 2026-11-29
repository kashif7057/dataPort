"""Phase 5: submit -> approve/reject -> worker -> download, against Neon.
The worker test runs the real worker once (COPY as dataport_reader). Emails need Mailpit;
without it they simply stay queued for retry, which doesn't affect these tests."""
import csv
import io

import pytest

pytest.importorskip("fastapi")

from .test_api import admin, analyst, client, login, south  # noqa: E402,F401

SMALL = {"spec": {"dataset": "invoices", "select": ["invoice_number", "vendors.contact_phone", "total_amount", "status"],
                  "joins": ["vendors"],
                  "filters": [{"column": "status", "op": "eq", "values": ["disputed"]},
                              {"column": "total_amount", "op": "gte", "values": ["3 lakh"]}]},
         "nl_query": "big disputed invoices"}
BIG = {"spec": {"dataset": "gl_entries", "select": ["entry_date", "account_name", "debit", "credit"]}}


@pytest.fixture(scope="module")
def approver(client):
    return login(client, "approver@dataport.local")


@pytest.fixture(autouse=True)
def clean_slate(client, analyst):
    """Cancel leftovers from earlier runs so the 5-active-requests limit never trips."""
    for r in client.get("/api/requests", headers=analyst).json():
        if r["status"] in ("pending_approval", "queued"):
            client.post(f"/api/requests/{r['request_id']}/cancel", headers=analyst)
    yield


def submit(client, headers, body):
    r = client.post("/api/requests", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def test_small_request_is_queued_and_listed(client, analyst):
    r = submit(client, analyst, SMALL)
    assert r["status"] == "queued" and not r["needs_approval"] and r["reference"].startswith("DP-")
    assert r["request_id"] in {x["request_id"] for x in client.get("/api/requests", headers=analyst).json()}
    assert client.get(f"/api/requests/{r['request_id']}/download", headers=analyst).status_code == 409


def test_big_request_needs_approval_and_separation_of_duties(client, analyst, approver, admin):
    r = submit(client, analyst, BIG)
    assert r["status"] == "pending_approval" and any("More than" in x for x in r["approval_reasons"])
    assert r["request_id"] in {x["request_id"] for x in client.get("/api/approvals", headers=approver).json()}
    assert client.get("/api/approvals", headers=analyst).json() == []
    assert client.post(f"/api/requests/{r['request_id']}/approve", json={}, headers=analyst).status_code == 403

    ok = client.post(f"/api/requests/{r['request_id']}/approve", json={"note": "month end"}, headers=approver)
    assert ok.status_code == 200 and ok.json()["status"] == "queued" and ok.json()["approver_name"] == "Meera Pillai"
    assert client.post(f"/api/requests/{r['request_id']}/approve", json={}, headers=approver).status_code == 409
    assert client.post(f"/api/requests/{r['request_id']}/approve", json={}, headers=admin).status_code in (403, 404)
    assert client.get("/api/approvals", headers=admin).json() == []

    hist = client.get(f"/api/requests/{r['request_id']}", headers=analyst).json()["events"]
    # a worker running alongside the tests may already have picked the job up
    assert [e["to_status"] for e in hist][:2] == ["pending_approval", "queued"]
    client.post(f"/api/requests/{r['request_id']}/cancel", headers=analyst)


def test_reject_needs_a_note(client, analyst, approver):
    r = submit(client, analyst, BIG)
    assert client.post(f"/api/requests/{r['request_id']}/reject", json={"note": ""}, headers=approver).status_code == 422
    rj = client.post(f"/api/requests/{r['request_id']}/reject", json={"note": "Add a date range"}, headers=approver).json()
    assert rj["status"] == "rejected" and rj["rejection_note"] == "Add a date range"


def test_requests_are_private(client, analyst, south):
    r = submit(client, analyst, SMALL)
    assert client.get(f"/api/requests/{r['request_id']}", headers=south).status_code == 404
    assert client.post(f"/api/requests/{r['request_id']}/cancel", headers=south).status_code == 404


def test_worker_produces_downloadable_masked_csv(client, analyst, approver):
    from app.core.config import get_settings
    from app.worker import Worker

    r = submit(client, analyst, SMALL)
    Worker(get_settings()).run(once=True)

    done = client.get(f"/api/requests/{r['request_id']}", headers=analyst).json()
    assert done["status"] == "completed", done.get("error_message")
    assert done["can_download"] and done["row_count"] > 0

    dl = client.get(f"/api/requests/{r['request_id']}/download", headers=analyst)
    assert dl.status_code == 200 and "attachment" in dl.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(dl.content.decode("utf-8-sig"))))
    assert rows[0] == ["Invoice Number", "Contact Phone (masked)", "Invoice Total", "Payment Status"]
    assert len(rows) - 1 == done["row_count"]
    assert all(row[1].startswith("pii_") and row[3] == "disputed" for row in rows[1:])

    # approvers review requests; they don't receive the data
    assert client.get(f"/api/requests/{r['request_id']}/download", headers=approver).status_code in (403, 404)



def test_analyst_asks_to_unmask_and_owner_self_serves(client, analyst, approver):
    """Analysts get PII masked; asking to unmask needs the domain owner's approval. The owner's own
    requests (approver role) need no approval at all."""
    body = {**SMALL, "spec": {**SMALL["spec"], "unmask": ["vendors.contact_phone"]}}
    r = submit(client, analyst, body)
    try:
        assert r["status"] == "pending_approval"
        assert any("unmasked personal data: Contact Phone" in x for x in r["approval_reasons"])
        assert r["request_id"] in {x["request_id"] for x in client.get("/api/approvals", headers=approver).json()}
    finally:
        client.post(f"/api/requests/{r['request_id']}/cancel", headers=analyst)

    own = submit(client, approver, BIG)                # > 50k rows, but she owns the domain
    assert own["status"] in ("queued", "running", "succeeded") and own["approval_reasons"] == []
    client.post(f"/api/requests/{own['request_id']}/cancel", headers=approver)
