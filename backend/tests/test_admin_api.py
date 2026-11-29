"""Admin console: metadata editing with history, new-data requests, users. Admins never read data."""
from __future__ import annotations

import pytest

from .test_api import admin, analyst, client, login  # noqa: F401  (fixtures)


@pytest.fixture
def restore_column(client, admin):
    yield
    client.patch("/api/admin/catalog/datasets/invoices/columns/status", headers=admin, json={
        "business_description": "paid, partially_paid, unpaid (not yet due), overdue (past due, unpaid) or disputed.",
        "synonyms": ["payment state", "state"]})


def test_admin_edits_column_and_history_is_kept(client, admin, analyst, restore_column):
    r = client.patch("/api/admin/catalog/datasets/invoices/columns/status", headers=admin, json={
        "business_description": "Where the invoice is in its life cycle.", "synonyms": ["stage", " stage ", "lifecycle"]})
    assert r.status_code == 200 and set(r.json()["changed"]) == {"business_description", "synonyms"}
    cols = {c["name"]: c for c in client.get("/api/catalog/datasets/invoices", headers=analyst).json()["columns"]}
    assert cols["status"]["description"] == "Where the invoice is in its life cycle."
    assert sorted(cols["status"]["synonyms"]) == ["lifecycle", "stage"]
    h = client.get("/api/admin/catalog/history", headers=admin).json()[0]
    assert h["object_key"] == "invoices.status" and h["changed_by"] == "admin@dataport.local"
    assert "before" in h["change"] and "after" in h["change"]


def test_column_edit_validation(client, admin):
    base = "/api/admin/catalog/datasets/invoices/columns"
    assert client.patch(f"{base}/status", headers=admin, json={"format_regex": "([a-"}).status_code == 422
    assert client.patch(f"{base}/total_amount", headers=admin, json={"is_dimension": True}).status_code == 422
    assert client.patch(f"{base}/status", headers=admin, json={"is_date": True}).status_code == 422
    assert client.patch(f"{base}/nope", headers=admin, json={"unit": "x"}).status_code == 404
    assert client.patch(f"{base}/status", headers=admin, json={"sql": "drop"}).status_code == 422


def test_non_admin_cannot_edit_catalog(client, analyst):
    r = client.patch("/api/admin/catalog/datasets/invoices", headers=analyst, json={"description": "hacked desc"})
    assert r.status_code == 403
    assert client.get("/api/admin/users", headers=analyst).status_code == 403
    assert client.get("/api/admin/catalog/export", headers=analyst).status_code == 403


def test_export_is_valid_yaml(client, admin):
    import yaml
    r = client.get("/api/admin/catalog/export", headers=admin)
    doc = yaml.safe_load(r.text)
    assert len(doc["datasets"]) == 7 and {d["code"] for d in doc["domains"]} == {"finance", "payroll"}


def test_users_listing(client, admin):
    users = {u["email"]: u for u in client.get("/api/admin/users", headers=admin).json()}
    assert users["approver@dataport.local"]["pii_datasets"] == ["Vendors"]
    assert users["admin@dataport.local"]["pii_datasets"] == []
    assert {p["dataset"] for p in users["analyst.south@dataport.local"]["row_policies"]} >= {"vendors", "invoices"}


def test_data_request_lifecycle(client, analyst, admin):
    r = client.post("/api/dataset-requests", headers=analyst, json={
        "title": "Purchase orders", "description": "Need PO lines to match against invoices", "domain": "finance"})
    assert r.status_code == 201 and r.json()["status"] == "open"
    rid = r.json()["dataset_request_id"]
    assert rid in {x["dataset_request_id"] for x in client.get("/api/admin/dataset-requests", headers=admin).json()}
    assert client.get("/api/admin/dataset-requests", headers=analyst).status_code == 403
    assert client.patch(f"/api/admin/dataset-requests/{rid}", headers=admin, json={"status": "declined"}).status_code == 422
    up = client.patch(f"/api/admin/dataset-requests/{rid}", headers=admin,
                      json={"status": "in_progress", "admin_note": "Talking to the ERP team"}).json()
    assert up["status"] == "in_progress" and up["handled_by_name"]
    mine = {x["dataset_request_id"]: x for x in client.get("/api/dataset-requests", headers=analyst).json()}
    assert mine[rid]["admin_note"] == "Talking to the ERP team"


def test_column_request_needs_a_visible_dataset(client, analyst, admin):
    base = {"kind": "column", "title": "GRN date", "description": "Goods receipt date for three-way match"}
    assert client.post("/api/dataset-requests", headers=analyst, json=base).status_code == 422
    assert client.post("/api/dataset-requests", headers=analyst, json={**base, "dataset": "payroll"}).status_code == 422  # not her domain
    r = client.post("/api/dataset-requests", headers=analyst, json={**base, "dataset": "invoices"})
    assert r.status_code == 201 and r.json()["kind"] == "column" and r.json()["dataset_code"] == "invoices"
    client.patch(f"/api/admin/dataset-requests/{r.json()['dataset_request_id']}", headers=admin,
                 json={"status": "declined", "admin_note": "test cleanup"})


def test_policy_values_and_row_visibility(client, admin, analyst):
    users = {u["email"]: u for u in client.get("/api/admin/users", headers=admin).json()}
    south = users["analyst.south@dataport.local"]
    vendors_policy = next(p for p in south["row_policies"] if p["dataset"] == "vendors")
    assert set(vendors_policy["allowed_values"]) == {"Kerala", "Karnataka", "Tamil Nadu", "Telangana"}

    vis = {v["dataset"]: v for v in client.get(f"/api/admin/users/{south['user_id']}/visibility", headers=admin).json()}
    for code in ("vendors", "invoices", "payments", "gl_entries"):
        assert vis[code]["filtered"] and 0 < vis[code]["visible"] < vis[code]["total"], code
    assert not vis["cost_centres"]["filtered"] and vis["cost_centres"]["visible"] == vis["cost_centres"]["total"]
    assert "payroll" not in vis                                   # outside her domains
    assert client.get(f"/api/admin/users/{south['user_id']}/visibility", headers=analyst).status_code == 403
