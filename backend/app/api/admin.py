"""Admin console API (platform admin role): manage metadata, triage new-data requests,
review users and access. Admins never read business data: these endpoints touch the
catalog and app schemas; the only warehouse access is row COUNTS for the access check."""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Any, Literal

import yaml
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from psycopg import Connection
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from ..core.db import get_reader_conn
from ..query.catalog_snapshot import snapshot_cache
from ..query.compiler import SpecError, compile_spec
from ..query.spec import QuerySpec
from ..services import audit, mailer
from ..services import query as qsvc
from ..services import requests as rsvc
from ..services.users import load_current_user
from .deps import DB, AppSettings, User, require_role

Reader = Annotated[Connection, Depends(get_reader_conn)]

router = APIRouter(prefix="/api", tags=["admin"])
admin_only = [Depends(require_role("admin"))]

FLAGS = ("is_dimension", "is_measure", "is_date", "is_pii", "is_identifier")


# ---------------------------------------------------------------- catalog editor
class DatasetPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, min_length=5, max_length=2000)
    owner: str | None = Field(default=None, max_length=120)
    refresh_frequency: str | None = Field(default=None, max_length=40)
    sensitivity_level: Literal["internal", "confidential", "restricted"] | None = None


class ColumnPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    business_description: str | None = Field(default=None, min_length=3, max_length=2000)
    synonyms: list[str] | None = Field(default=None, max_length=20)
    unit: str | None = Field(default=None, max_length=20)
    format_regex: str | None = Field(default=None, max_length=300)
    is_dimension: bool | None = None
    is_measure: bool | None = None
    is_date: bool | None = None
    is_pii: bool | None = None
    is_identifier: bool | None = None


def _dataset_row(conn, code: str) -> dict:
    row = conn.execute("SELECT * FROM catalog.dataset WHERE code = %s", (code,)).fetchone()
    if not row:
        raise HTTPException(404, f"Dataset '{code}' not found")
    return row


def _history(conn, object_type: str, key: str, before: dict, after: dict, who: str) -> None:
    conn.execute("INSERT INTO catalog.metadata_history (object_type, object_key, change, changed_by) VALUES (%s,%s,%s,%s)",
                 (object_type, key, Jsonb({"before": before, "after": after}), who))


@router.patch("/admin/catalog/datasets/{code}", dependencies=admin_only, summary="Edit dataset metadata")
def patch_dataset(code: str, body: DatasetPatch, user: User, conn: DB) -> dict:
    ds = _dataset_row(conn, code)
    changes = body.model_dump(exclude_none=True)
    if not changes:
        return {"changed": []}
    with conn.transaction():
        conn.execute("UPDATE catalog.dataset SET " + ", ".join(f"{k} = %({k})s" for k in changes)
                     + " WHERE dataset_id = %(id)s", {**changes, "id": ds["dataset_id"]})
        _history(conn, "dataset", code, {k: ds[k] for k in changes}, changes, user.email)
        audit.record(conn, "catalog.dataset_updated", actor_id=user.user_id, actor_email=user.email,
                     details={"dataset": code, "fields": list(changes)})
    snapshot_cache.invalidate()
    return {"changed": list(changes)}


@router.patch("/admin/catalog/datasets/{code}/columns/{column}", dependencies=admin_only, summary="Edit column metadata")
def patch_column(code: str, column: str, body: ColumnPatch, user: User, conn: DB) -> dict:
    ds = _dataset_row(conn, code)
    col = conn.execute("SELECT * FROM catalog.column_meta WHERE dataset_id = %s AND name = %s",
                       (ds["dataset_id"], column)).fetchone()
    if not col:
        raise HTTPException(404, f"Column '{column}' not found in '{code}'")
    changes = body.model_dump(exclude_none=True)
    if "synonyms" in changes:
        changes["synonyms"] = sorted({s.strip() for s in changes["synonyms"] if s.strip()})
    if "format_regex" in changes:
        if changes["format_regex"] == "":
            changes["format_regex"] = None
        else:
            try:
                re.compile(changes["format_regex"])
            except re.error as e:
                raise HTTPException(422, f"Invalid regular expression: {e}") from None
    merged = {**col, **changes}
    if merged["is_dimension"] and merged["is_measure"]:
        raise HTTPException(422, "A column can't be both a dimension and a measure")
    if changes.get("is_date") and col["data_type"] not in ("date", "timestamp with time zone", "timestamp without time zone"):
        raise HTTPException(422, f"Only date columns can be flagged as dates ({column} is {col['data_type']})")
    if not changes:
        return {"changed": []}

    with conn.transaction():
        conn.execute("UPDATE catalog.column_meta SET " + ", ".join(f"{k} = %({k})s" for k in changes)
                     + " WHERE column_id = %(id)s", {**changes, "id": col["column_id"]})
        refresh = False
        if changes.get("is_pii") or changes.get("is_identifier"):
            # Newly sensitive: drop its value list and unmasked samples immediately, before any refresh.
            conn.execute("DELETE FROM catalog.distinct_value WHERE column_id = %s", (col["column_id"],))
            conn.execute("UPDATE catalog.column_meta SET sample_values = '[]' WHERE column_id = %s", (col["column_id"],))
            refresh = True
        if any(k in changes for k in FLAGS):
            refresh = True
        _history(conn, "column", f"{code}.{column}", {k: col[k] for k in changes}, changes, user.email)
        audit.record(conn, "catalog.column_updated", actor_id=user.user_id, actor_email=user.email,
                     details={"column": f"{code}.{column}", "fields": list(changes)})
        if refresh:
            rsvc.enqueue(conn, "refresh_stats", {"reason": f"{code}.{column} flags changed"})
    snapshot_cache.invalidate()
    return {"changed": list(changes), "stats_refresh_queued": refresh}


@router.post("/admin/catalog/refresh-stats", dependencies=admin_only, summary="Re-profile the warehouse (background)")
def refresh_stats(user: User, conn: DB) -> dict:
    rsvc.enqueue(conn, "refresh_stats", {"reason": f"requested by {user.email}"})
    audit.record(conn, "catalog.refresh_requested", actor_id=user.user_id, actor_email=user.email)
    return {"queued": True}


@router.get("/admin/catalog/history", dependencies=admin_only, summary="Metadata change history")
def history(conn: DB, limit: int = 50) -> list[dict]:
    return conn.execute("""SELECT history_id, object_type, object_key, change, changed_by, changed_at
                             FROM catalog.metadata_history ORDER BY history_id DESC LIMIT %s""",
                        (min(limit, 200),)).fetchall()


@router.get("/admin/catalog/export", dependencies=admin_only, response_class=PlainTextResponse,
            summary="Current catalog as catalog.yaml (commit UI edits back to Git)")
def export_yaml(conn: DB) -> PlainTextResponse:
    domains = conn.execute("SELECT code, name, description FROM catalog.domain ORDER BY domain_id").fetchall()
    out: dict[str, Any] = {"domains": [dict(d) for d in domains], "datasets": [], "joins": []}
    for d in conn.execute("""SELECT ds.*, dm.code AS domain FROM catalog.dataset ds JOIN catalog.domain dm USING (domain_id)
                              ORDER BY ds.dataset_id""").fetchall():
        cols = []
        for c in conn.execute("SELECT * FROM catalog.column_meta WHERE dataset_id = %s ORDER BY ordinal",
                              (d["dataset_id"],)).fetchall():
            entry: dict[str, Any] = {"name": c["name"], "display": c["display_name"],
                                     "flags": [f[3:] for f in FLAGS if c[f]], "description": c["business_description"]}
            for k_out, k_in in (("unit", "unit"), ("format", "format_regex")):
                if c[k_in]:
                    entry[k_out] = c[k_in]
            if c["synonyms"]:
                entry["synonyms"] = list(c["synonyms"])
            cols.append(entry)
        ds_out = {"code": d["code"], "domain": d["domain"], "name": d["name"], "description": d["description"],
                  "table": f"{d['physical_schema']}.{d['physical_table']}", "primary_key": d["primary_key"],
                  "source_system": d["source_system"], "refresh_frequency": d["refresh_frequency"], "owner": d["owner"],
                  "sensitivity": d["sensitivity_level"]}
        if d["default_date_column"]:
            ds_out["default_date_column"] = d["default_date_column"]
        out["datasets"].append({**ds_out, "columns": cols})
    out["joins"] = [dict(j) for j in conn.execute(
        """SELECT f.code AS "from", t.code AS "to", j.from_column, j.to_column, j.cardinality, j.description
             FROM catalog.join_definition j JOIN catalog.dataset f ON f.dataset_id = j.from_dataset_id
             JOIN catalog.dataset t ON t.dataset_id = j.to_dataset_id ORDER BY j.join_id""").fetchall()]
    header = f"# Exported from DataPort on {datetime.now():%Y-%m-%d %H:%M}. Replace backend/db/catalog/catalog.yaml with this file and commit.\n"
    return PlainTextResponse(header + yaml.safe_dump(out, sort_keys=False, allow_unicode=True, width=120),
                             headers={"Content-Disposition": 'attachment; filename="catalog.yaml"'})


# ---------------------------------------------------------------- users
@router.get("/admin/users", dependencies=admin_only, summary="Users, roles and access")
def users(conn: DB) -> list[dict]:
    return conn.execute(
        """SELECT u.user_id, u.email, u.full_name, u.role, u.is_active, u.created_at,
                  coalesce((SELECT array_agg(d.name ORDER BY d.domain_id) FROM app.user_domain_access a
                            JOIN catalog.domain d USING (domain_id) WHERE a.user_id = u.user_id), '{}') AS domains,
                  coalesce((SELECT array_agg(ds.name) FROM app.pii_entitlement e
                            JOIN catalog.dataset ds USING (dataset_id) WHERE e.user_id = u.user_id), '{}') AS pii_datasets,
                  coalesce((SELECT json_agg(json_build_object(
                                'dataset', ds.code, 'dataset_name', ds.name, 'column', p.column_name,
                                'column_name', cm.display_name, 'description', p.description,
                                'allowed_values', p.allowed_values) ORDER BY ds.dataset_id)
                              FROM app.row_level_policy p JOIN catalog.dataset ds USING (dataset_id)
                              LEFT JOIN catalog.column_meta cm ON cm.dataset_id = p.dataset_id AND cm.name = p.column_name
                             WHERE p.user_id = u.user_id), '[]') AS row_policies,
                  (SELECT max(occurred_at) FROM app.audit_log l
                    WHERE l.actor_id = u.user_id AND l.action = 'auth.login_succeeded') AS last_login,
                  (SELECT count(*) FROM app.extract_request r WHERE r.requested_by = u.user_id)::int AS extracts
             FROM app.users u ORDER BY CASE u.role WHEN 'admin' THEN 0 WHEN 'approver' THEN 1 ELSE 2 END, u.email""").fetchall()


@router.get("/admin/users/{user_id}/visibility", dependencies=admin_only,
            summary="How many rows of each dataset this user can see (counts only, never rows)")
def visibility(user_id: str, conn: DB, reader: Reader, settings: AppSettings) -> list[dict]:
    """Compiles a one-column query per dataset with the user's real policy (same compiler as their
    extracts) and counts it, next to the same query without row-level filters. Admins see numbers,
    not data."""
    target = load_current_user(conn, user_id)
    if target is None:
        raise HTTPException(404, "User not found or inactive")
    snap = snapshot_cache.get(conn)
    policy = qsvc.load_policy(conn, target)
    out = []
    for ds in sorted(snap.datasets.values(), key=lambda d: d.code):
        if ds.domain_id not in policy.domain_ids:
            continue
        spec = QuerySpec(dataset=ds.code, select=[ds.primary_key])
        row = {"dataset": ds.code, "dataset_name": ds.name, "visible": None, "total": None, "filtered": False}
        try:
            mine = compile_spec(spec, snap, policy)
            full = compile_spec(spec, snap, replace(policy, row_filters={}))
            row["filtered"] = mine.sql != full.sql
            with reader.transaction():
                reader.execute("SELECT set_config('statement_timeout', %s, true)", (str(settings.preview_timeout_ms),))
                row["visible"] = reader.execute(f"SELECT count(*) AS n FROM ({qsvc._without_order(mine.sql)}) AS q",
                                                mine.params).fetchone()["n"]
                row["total"] = row["visible"] if not row["filtered"] else reader.execute(
                    f"SELECT count(*) AS n FROM ({qsvc._without_order(full.sql)}) AS q", full.params).fetchone()["n"]
        except (SpecError, pg_errors.QueryCanceled):
            pass
        out.append(row)
    return out


# ---------------------------------------------------------------- new-data requests
class DataRequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["dataset", "column"] = "dataset"
    dataset: str | None = None            # required for kind = column: where the column should go
    title: str = Field(min_length=4, max_length=160)
    description: str = Field(min_length=10, max_length=3000)
    domain: str | None = None
    justification: str | None = Field(default=None, max_length=2000)
    example_columns: str | None = Field(default=None, max_length=1000)


class DataRequestUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["open", "in_progress", "done", "declined"]
    admin_note: str | None = Field(default=None, max_length=2000)


_DR_SELECT = """SELECT r.*, u.full_name AS requester_name, u.email AS requester_email, d.name AS domain_name,
                       h.full_name AS handled_by_name, ds.code AS dataset_code, ds.name AS dataset_name
                  FROM app.dataset_request r JOIN app.users u ON u.user_id = r.requested_by
                  LEFT JOIN catalog.domain d ON d.domain_id = r.domain_id
                  LEFT JOIN catalog.dataset ds ON ds.dataset_id = r.dataset_id
                  LEFT JOIN app.users h ON h.user_id = r.handled_by"""


@router.post("/dataset-requests", status_code=201, summary="Ask the data team for a new dataset")
def create_data_request(body: DataRequestIn, user: User, conn: DB, settings: AppSettings) -> dict:
    domain_id = dataset_id = None
    if body.domain:
        row = conn.execute("SELECT domain_id FROM catalog.domain WHERE code = %s", (body.domain,)).fetchone()
        domain_id = row["domain_id"] if row else None
    if body.kind == "column":
        ds = conn.execute("SELECT dataset_id, domain_id FROM catalog.dataset WHERE code = %s", (body.dataset or "",)).fetchone()
        if ds is None or ds["domain_id"] not in user.domain_ids:       # 404-style: don't reveal hidden datasets
            raise HTTPException(422, "Pick a dataset you can see for the new column")
        dataset_id, domain_id = ds["dataset_id"], ds["domain_id"]
    rid = conn.execute(
        """INSERT INTO app.dataset_request (requested_by, domain_id, kind, dataset_id, title, description, justification, example_columns)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING dataset_request_id""",
        (user.user_id, domain_id, body.kind, dataset_id, body.title, body.description, body.justification, body.example_columns),
    ).fetchone()["dataset_request_id"]
    audit.record(conn, "data_request.created", actor_id=user.user_id, actor_email=user.email, details={"id": rid, "kind": body.kind, "title": body.title})
    admins = conn.execute("SELECT user_id, email FROM app.users WHERE role = 'admin' AND is_active").fetchall()
    if admins:
        subject, text, html = mailer.render_data_request("created", settings, {"id": rid, "title": body.title,
                                                                                "requester_name": user.full_name})
        rsvc.enqueue(conn, "send_email", {"to": [a["email"] for a in admins], "subject": subject, "text": text, "html": html})
    return conn.execute(_DR_SELECT + " WHERE r.dataset_request_id = %s", (rid,)).fetchone()


@router.get("/dataset-requests", summary="My new-data requests")
def my_data_requests(user: User, conn: DB) -> list[dict]:
    return conn.execute(_DR_SELECT + " WHERE r.requested_by = %s ORDER BY r.created_at DESC", (user.user_id,)).fetchall()


@router.get("/admin/dataset-requests", dependencies=admin_only, summary="All new-data requests")
def all_data_requests(conn: DB) -> list[dict]:
    return conn.execute(_DR_SELECT + """ ORDER BY CASE r.status WHEN 'open' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END,
                                          r.created_at DESC""").fetchall()


@router.patch("/admin/dataset-requests/{rid}", dependencies=admin_only, summary="Update a new-data request")
def update_data_request(rid: int, body: DataRequestUpdate, user: User, conn: DB, settings: AppSettings) -> dict:
    row = conn.execute(_DR_SELECT + " WHERE r.dataset_request_id = %s", (rid,)).fetchone()
    if not row:
        raise HTTPException(404, "Request not found")
    if body.status == "declined" and not (body.admin_note or "").strip():
        raise HTTPException(422, "Add a note explaining why the request is declined")
    conn.execute("""UPDATE app.dataset_request SET status = %s, admin_note = %s, handled_by = %s, updated_at = now()
                     WHERE dataset_request_id = %s""", (body.status, body.admin_note, user.user_id, rid))
    audit.record(conn, "data_request.updated", actor_id=user.user_id, actor_email=user.email,
                 details={"id": rid, "status": body.status})
    if body.status != row["status"]:
        info = {"id": rid, "title": row["title"], "status": body.status, "admin_note": body.admin_note,
                "requester_name": row["requester_name"]}
        subject, text, html = mailer.render_data_request("updated", settings, info)
        conn.execute("INSERT INTO app.notification (user_id, title, body) VALUES (%s, %s, %s)",
                     (row["requested_by"], subject, body.admin_note or f"Status: {body.status}"))
        rsvc.enqueue(conn, "send_email", {"to": [row["requester_email"]], "subject": subject, "text": text, "html": html})
    return conn.execute(_DR_SELECT + " WHERE r.dataset_request_id = %s", (rid,)).fetchone()
