"""Compile, validate, count and preview Query Specs for a user."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from psycopg import Connection, errors

from ..core.config import Settings
from ..query.catalog_snapshot import snapshot_cache
from ..query.compiler import CompiledQuery, UserPolicy, compile_spec
from ..query.render import render_sql
from ..query.spec import QuerySpec
from ..query.validator import validate_sql
from .users import CurrentUser


def load_policy(conn: Connection, user: CurrentUser, *, unmask_approved: bool = False) -> UserPolicy:
    rows = conn.execute(
        """SELECT d.code, p.column_name, p.allowed_values
             FROM app.row_level_policy p JOIN catalog.dataset d USING (dataset_id)
            WHERE p.user_id = %s""",
        (user.user_id,),
    ).fetchall()
    pii = conn.execute(
        """SELECT d.code FROM app.pii_entitlement e JOIN catalog.dataset d USING (dataset_id)
            WHERE e.user_id = %s""",
        (user.user_id,),
    ).fetchall()
    return UserPolicy(
        user_id=str(user.user_id), role=user.role, domain_ids=user.domain_ids,
        row_filters={(r["code"], r["column_name"]): tuple(str(v) for v in r["allowed_values"]) for r in rows},
        pii_datasets=frozenset(r["code"] for r in pii), unmask_approved=unmask_approved,
    )


@dataclass
class Prepared:
    compiled: CompiledQuery
    display_sql: str            # values inlined: shown to the user, stored in the audit log
    spec_hash: str
    sql_hash: str


def prepare(conn: Connection, user: CurrentUser, spec: QuerySpec, today: date | None = None,
            *, unmask_approved: bool = False) -> Prepared:
    """Compile (raises SpecError) and validate (raises SqlRejected)."""
    policy = load_policy(conn, user, unmask_approved=unmask_approved)
    compiled = compile_spec(spec, snapshot_cache.get(conn), policy, today=today)
    display = render_sql(compiled.sql, compiled.params)
    validate_sql(display, set(compiled.tables), compiled.row_cap)
    return Prepared(compiled=compiled, display_sql=display, spec_hash=spec.spec_hash(),
                    sql_hash=hashlib.sha256(display.encode()).hexdigest())


def _without_limit(sql: str) -> str:
    head, sep, _tail = sql.rpartition("\nLIMIT ")
    if not sep:
        raise ValueError("compiled SQL has no LIMIT")
    return head


def _without_order(sql: str) -> str:
    """Counting doesn't need ORDER BY; dropping it avoids sorting the whole result first."""
    head, sep, _tail = _without_limit(sql).rpartition("\nORDER BY ")
    if not sep:
        raise ValueError("compiled SQL has no ORDER BY")
    return head


def _begin_reader_tx(reader: Connection, settings: Settings) -> None:
    # set_config(..., true) = SET LOCAL: lasts only for this transaction, and the key is a
    # bound parameter, so it never appears in SQL text or logs.
    reader.execute("SELECT set_config('dataport.pii_key', %s, true)", (settings.pii_hmac_key,))
    reader.execute("SELECT set_config('statement_timeout', %s, true)", (str(settings.preview_timeout_ms),))


@dataclass
class RowEstimate:
    count: int | None           # rows the extract returns (summaries: result lines); None = timed out
    exceeds_cap: bool           # more rows match than the row cap allows
    timed_out: bool
    scanned: int | None = None  # summaries only: source rows read to compute the totals


def count_rows(reader: Connection, compiled: CompiledQuery, settings: Settings) -> RowEstimate:
    """Bounded count: stops after row_cap + 1 rows, and gives up after the statement timeout.
    (EXPLAIN estimates are too unreliable to decide approvals.)"""
    sql = f"SELECT count(*) AS n FROM ({_without_order(compiled.sql)}\nLIMIT {compiled.row_cap + 1}) AS bounded"
    try:
        with reader.transaction():
            _begin_reader_tx(reader, settings)
            n = reader.execute(sql, compiled.params).fetchone()["n"]
        scanned = None
        if compiled.is_summary and compiled.scan_count_sql:
            # approval for a summary is about how much data it READS, not the handful of lines it returns
            with reader.transaction():
                _begin_reader_tx(reader, settings)
                scanned = reader.execute(compiled.scan_count_sql, compiled.params).fetchone()["n"]
    except errors.QueryCanceled:
        return RowEstimate(count=None, exceeds_cap=False, timed_out=True)
    return RowEstimate(count=min(n, compiled.row_cap), exceeds_cap=n > compiled.row_cap, timed_out=False,
                       scanned=scanned)


def _json_value(v: Any) -> Any:
    if isinstance(v, Decimal):
        return str(v)                      # keep exact paise; never round-trip money through float
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def preview_rows(reader: Connection, compiled: CompiledQuery, settings: Settings) -> list[list[Any]]:
    sql = f"{_without_limit(compiled.sql)}\nLIMIT {settings.preview_rows}"
    with reader.transaction():
        _begin_reader_tx(reader, settings)
        rows = reader.execute(sql, compiled.params).fetchall()
    headers = [c.header for c in compiled.columns]
    return [[_json_value(r[h]) for h in headers] for r in rows]


def approval_reasons(compiled: CompiledQuery, estimate: RowEstimate | None, settings: Settings) -> list[str]:
    if compiled.self_approved:          # domain owners (approvers) approve their own domain's extracts
        return []
    reasons = list(compiled.approval_reasons)
    if estimate is not None:
        if estimate.timed_out:
            reasons.append("Row count could not be computed quickly (large or slow query)")
        elif compiled.is_summary:
            if estimate.scanned is not None and estimate.scanned > settings.approval_scan_threshold:
                reasons.append(f"Summarises more than {settings.approval_scan_threshold:,} rows ({estimate.scanned:,})")
        elif estimate.count is not None and estimate.count > settings.approval_row_threshold:
            reasons.append(f"More than {settings.approval_row_threshold:,} rows ({estimate.count:,})")
    return reasons
