"""Integration tests against the real database (Neon). Requires .env with DATABASE_URL,
JWT_SECRET and DEMO_USER_PASSWORD, and `python -m dbtools.setup_all` already run.

    pytest -v
"""
import os

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import get_settings  # noqa: E402

try:
    get_settings()
except RuntimeError as e:  # pragma: no cover
    pytest.skip(f"API settings missing: {e}", allow_module_level=True)

from app.main import app  # noqa: E402

PASSWORD = os.getenv("DEMO_USER_PASSWORD", "")


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def login(client, email):
    r = client.post("/api/auth/login", data={"username": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def analyst(client):
    return login(client, "analyst@dataport.local")


@pytest.fixture(scope="module")
def south(client):
    return login(client, "analyst.south@dataport.local")


@pytest.fixture(scope="module")
def admin(client):
    return login(client, "admin@dataport.local")


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_requires_auth(client):
    assert client.get("/api/catalog/domains").status_code == 401


def test_bad_login_same_message_for_unknown_email(client):
    a = client.post("/api/auth/login", data={"username": "analyst@dataport.local", "password": "wrong-pw"})
    b = client.post("/api/auth/login", data={"username": "nobody@dataport.local", "password": "wrong-pw"})
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


def test_me(client, analyst):
    me = client.get("/api/auth/me", headers=analyst).json()
    assert me["role"] == "analyst" and [d["code"] for d in me["domains"]] == ["finance"]


def test_analyst_sees_finance_only(client, analyst):
    assert [d["code"] for d in client.get("/api/catalog/domains", headers=analyst).json()] == ["finance"]
    codes = {d["code"] for d in client.get("/api/catalog/datasets", headers=analyst).json()}
    assert codes == {"cost_centres", "vendors", "invoices", "payments", "gl_entries"}


def test_restricted_dataset_is_404_not_403(client, analyst, admin):
    assert client.get("/api/catalog/datasets/payroll", headers=analyst).status_code == 404
    assert client.get("/api/catalog/datasets/payroll", headers=admin).status_code == 200


def test_dataset_detail(client, analyst):
    d = client.get("/api/catalog/datasets/invoices", headers=analyst).json()
    assert d["row_count"] == 50_000 and d["default_date_column"] == "invoice_date"
    assert {j["to_dataset"] for j in d["joins"]} == {"vendors", "cost_centres"}


def test_pii_samples_masked(client, analyst):
    cols = client.get("/api/catalog/datasets/vendors", headers=analyst).json()["columns"]
    phone = next(c for c in cols if c["name"] == "contact_phone")
    assert phone["is_pii"] and not phone["has_value_list"]
    assert all("••" in s for s in phone["sample_values"])


def test_autocomplete_fuzzy(client, analyst):
    r = client.get("/api/catalog/datasets/vendors/columns/state/values", params={"q": "kera"}, headers=analyst)
    assert r.json()[0]["value"] == "Kerala"


def test_autocomplete_respects_row_policy(client, south):
    values = {v["value"] for v in client.get("/api/catalog/datasets/vendors/columns/state/values",
                                             headers=south).json()}
    assert values == {"Kerala", "Karnataka", "Tamil Nadu", "Telangana"}


def test_no_value_list_for_pii(client, analyst):
    r = client.get("/api/catalog/datasets/vendors/columns/contact_phone/values", headers=analyst)
    assert r.status_code == 400


def test_verify(client, analyst):
    r = client.post("/api/catalog/datasets/vendors/columns/state/verify",
                    json={"values": ["Kerala", "kerala", "Kerla"]}, headers=analyst).json()
    assert [x["status"] for x in r["results"]] == ["exact", "corrected", "suggestions"]
    assert r["results"][2]["suggestions"][0] == "Kerala"
    assert r["all_resolved"] is False


def test_verify_hidden_value_looks_missing(client, south):
    r = client.post("/api/catalog/datasets/vendors/columns/state/verify",
                    json={"values": ["Maharashtra"]}, headers=south).json()
    assert r["results"][0]["status"] == "not_found"


def test_search_synonyms(client, analyst):
    hits = client.get("/api/catalog/search", params={"q": "supplier"}, headers=analyst).json()
    assert hits[0]["dataset_code"] == "vendors"
