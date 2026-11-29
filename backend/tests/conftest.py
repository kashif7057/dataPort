"""Shared fixtures. The catalog snapshot is built from catalog.yaml + the warehouse migration,
so compiler tests run without a database and always match the real catalog."""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest
import yaml

from app.query.catalog_snapshot import CatalogSnapshot, ColumnInfo, DatasetInfo, JoinInfo
from app.query.compiler import UserPolicy

BACKEND = Path(__file__).resolve().parents[1]
TODAY = date(2026, 11, 28)
_SQL_TYPES = {"INT": "integer", "BIGINT": "bigint", "TEXT": "text", "NUMERIC": "numeric",
              "DATE": "date", "BOOLEAN": "boolean"}


def _column_types() -> dict[str, dict[str, str]]:
    sql = (BACKEND / "db/migrations/002_warehouse.sql").read_text()
    types: dict[str, dict[str, str]] = {}
    for table, body in re.findall(r"CREATE TABLE warehouse\.(\w+) \((.*?)\n\);", sql, re.S):
        types[table] = {}
        for name, typ in re.findall(r"^\s{4}(\w+)\s+([A-Z]+)", body, re.M):
            if name not in ("UNIQUE", "CHECK", "PRIMARY"):
                types[table][name] = _SQL_TYPES[typ]
    return types


def build_snapshot() -> CatalogSnapshot:
    spec = yaml.safe_load((BACKEND / "db/catalog/catalog.yaml").read_text())
    types = _column_types()
    domain_ids = {d["code"]: i for i, d in enumerate(spec["domains"], start=1)}
    datasets = {}
    for i, ds in enumerate(spec["datasets"], start=1):
        schema, table = ds["table"].split(".")
        info = DatasetInfo(dataset_id=i, code=ds["code"], name=ds["name"], domain_id=domain_ids[ds["domain"]],
                           physical_schema=schema, physical_table=table, primary_key=ds["primary_key"],
                           sensitivity_level=ds["sensitivity"], default_date_column=ds.get("default_date_column"))
        for c in ds["columns"]:
            flags = set(c.get("flags", []))
            info.columns[c["name"]] = ColumnInfo(
                name=c["name"], display_name=c["display"], data_type=types[table][c["name"]],
                is_dimension="dimension" in flags, is_measure="measure" in flags, is_date="date" in flags,
                is_pii="pii" in flags, is_identifier="identifier" in flags, format_regex=c.get("format"))
        datasets[ds["code"]] = info
    for j in spec["joins"]:
        datasets[j["from"]].joins[j["to"]] = JoinInfo(j["to"], j["from_column"], j["to_column"], j["cardinality"])
    return CatalogSnapshot(datasets=datasets)


@pytest.fixture(scope="session")
def snapshot() -> CatalogSnapshot:
    return build_snapshot()


@pytest.fixture
def analyst() -> UserPolicy:
    return UserPolicy(user_id="u-analyst", role="analyst", domain_ids=frozenset({1}))


@pytest.fixture
def south_analyst() -> UserPolicy:
    return UserPolicy(user_id="u-south", role="analyst", domain_ids=frozenset({1}), row_filters={
        ("vendors", "state"): ("Kerala", "Karnataka", "Tamil Nadu", "Telangana"),
        ("invoices", "cost_centre_id"): ("1", "4", "7", "10", "13", "16", "19", "22"),
    })


@pytest.fixture
def admin() -> UserPolicy:
    # A privileged data user (role 'approver' with broad PII grants); the compiler is role-agnostic here.
    return UserPolicy(user_id="u-priv", role="approver", domain_ids=frozenset({1, 2}),
                      pii_datasets=frozenset({"vendors", "employees", "payroll"}))
