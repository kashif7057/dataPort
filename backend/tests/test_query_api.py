"""Phase 2 integration tests: /api/query/compile and /api/query/preview against Neon."""
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlglot")

from .test_api import admin, analyst, client, login, south  # noqa: E402,F401  (fixtures)

OVERDUE = {
    "dataset": "invoices", "joins": ["vendors"],
    "select": ["invoice_number", "vendors.vendor_name", "vendors.state", "total_amount", "due_date", "status"],
    "filters": [{"column": "status", "op": "in", "values": ["overdue", "disputed"]},
                {"column": "total_amount", "op": "gte", "values": ["5 lakh"]}],
    "time_range": {"preset": "custom", "start": "2026-04-01", "end": "2026-11-28"},
    "sort": [{"column": "total_amount", "direction": "desc"}],
}


def test_compile_returns_sql_and_summary(client, analyst):
    r = client.post("/api/query/compile", json=OVERDUE, headers=analyst)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sql"].startswith("SELECT") and "LIMIT 100000" in body["sql"]
    assert "500000" in body["sql"]                       # display SQL shows the parsed value
    assert any("Payment Status" in s for s in body["summary"])
    assert body["approval_reasons"] == []


def test_preview_rows_and_count(client, analyst):
    body = client.post("/api/query/preview", json=OVERDUE, headers=analyst).json()
    assert body["row_estimate"]["count"] > 0 and not body["needs_approval"]
    assert len(body["rows"]) == min(20, body["row_estimate"]["count"])
    amounts = [float(r[3]) for r in body["rows"]]
    assert amounts == sorted(amounts, reverse=True)     # sort honoured
    assert all(float(a) >= 500000 for a in amounts)


def test_south_analyst_sees_fewer_rows(client, analyst, south):
    a = client.post("/api/query/preview", json=OVERDUE, headers=analyst).json()
    s = client.post("/api/query/preview", json=OVERDUE, headers=south).json()
    assert 0 < s["row_estimate"]["count"] < a["row_estimate"]["count"]
    assert {r[2] for r in s["rows"]} <= {"Kerala", "Karnataka", "Tamil Nadu", "Telangana"}


def test_pii_masked_in_preview(client, analyst):
    body = client.post("/api/query/preview", headers=analyst, json={
        "dataset": "vendors", "select": ["vendor_code", "contact_phone"]}).json()
    assert body["columns"][1]["masked"]
    assert all(r[1].startswith("pii_") and len(r[1]) == 20 for r in body["rows"])


def test_masking_is_consistent(client, analyst):
    spec = {"dataset": "vendors", "select": ["vendor_code", "bank_account_no"],
            "filters": [{"column": "vendor_code", "op": "eq", "values": ["V00001"]}]}
    a = client.post("/api/query/preview", json=spec, headers=analyst).json()["rows"]
    b = client.post("/api/query/preview", json=spec, headers=analyst).json()["rows"]
    assert a == b and len(a) == 1


def test_large_extract_needs_approval(client, analyst):
    body = client.post("/api/query/preview", headers=analyst, json={
        "dataset": "gl_entries", "select": ["entry_date", "account_name", "debit", "credit"]}).json()
    assert body["needs_approval"]
    assert any("More than" in r for r in body["approval_reasons"])
    assert body["row_estimate"]["exceeds_cap"]


def test_owner_self_approves_restricted_payroll_and_names_stay_masked(client):
    approver = login(client, "approver@dataport.local")
    body = client.post("/api/query/preview", headers=approver, json={
        "dataset": "payroll", "joins": ["employees"], "select": ["employees.full_name", "pay_month", "net_pay"],
        "time_range": {"preset": "prev_month"}}).json()
    assert not body["needs_approval"] and body["columns"][0]["masked"]


def test_admin_cannot_query_business_data(client, admin):
    for path in ("/api/query/compile", "/api/query/preview"):
        r = client.post(path, headers=admin, json={"dataset": "invoices", "select": ["invoice_number"]})
        assert r.status_code == 403 and "cannot query" in r.text
    assert client.post("/api/chat/threads", headers=admin, json={}).status_code == 403


def test_invalid_spec_lists_all_problems(client, analyst):
    r = client.post("/api/query/compile", headers=analyst, json={
        "dataset": "invoices", "select": ["nope"],
        "filters": [{"column": "total_amount", "op": "eq", "values": ["lots"]}]})
    assert r.status_code == 422
    fields = {d["field"] for d in r.json()["detail"]}
    assert fields == {"select[0]", "filters[0]"}


def test_analyst_cannot_query_payroll(client, analyst):
    r = client.post("/api/query/preview", headers=analyst, json={"dataset": "payroll", "select": ["net_pay"]})
    assert r.status_code == 422 and "unknown dataset" in r.text


def test_sql_field_rejected(client, analyst):
    r = client.post("/api/query/compile", headers=analyst,
                    json={"dataset": "invoices", "select": ["invoice_id"], "sql": "SELECT * FROM app.users"})
    assert r.status_code == 422
