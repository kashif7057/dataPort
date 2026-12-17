"""Query API: Steps 7-8 of the user flow (confirm the spec, see SQL + preview rows).

    POST /api/query/compile   fast, no data touched: SQL, summary, warnings, static approval reasons
    POST /api/query/preview   compile + bounded row count + first rows (as dataport_reader)
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from psycopg import Connection
from pydantic import BaseModel

from ..core.db import get_reader_conn
from ..query.compiler import SpecError
from ..query.spec import QuerySpec
from ..query.validator import SqlRejected
from ..services import audit
from ..services import query as svc
from .deps import DB, AppSettings, DataUser as User

router = APIRouter(prefix="/api/query", tags=["query"])
log = logging.getLogger("dataport.query")

Reader = Annotated[Connection, Depends(get_reader_conn)]


class OutputColumnOut(BaseModel):
    header: str
    dataset: str
    column: str
    masked: bool


class CompileResponse(BaseModel):
    sql: str
    spec_hash: str
    sql_hash: str
    columns: list[OutputColumnOut]
    datasets: list[str]
    summary: list[str]
    warnings: list[str]
    row_cap: int
    time_window: tuple[date, date] | None
    approval_reasons: list[str]
    is_summary: bool = False


class RowEstimateOut(BaseModel):
    count: int | None
    exceeds_cap: bool
    timed_out: bool
    scanned: int | None = None      # summaries: source rows read


class PreviewResponse(CompileResponse):
    rows: list[list[Any]]
    row_estimate: RowEstimateOut
    needs_approval: bool


def _prepare(conn, user, spec: QuerySpec) -> svc.Prepared:
    try:
        return svc.prepare(conn, user, spec)
    except SpecError as e:
        raise HTTPException(422,
                            detail=[{"field": i.field, "message": i.message} for i in e.issues]) from None
    except SqlRejected as e:
        # Should be impossible: the compiler produced SQL the independent validator refused.
        # Treat as a security event, never execute, and tell the user nothing about internals.
        log.error("Validator rejected compiled SQL for user %s: %s", user.email, e)
        audit.record(conn, "query.validator_rejected", actor_id=user.user_id, actor_email=user.email,
                     details={"reason": str(e), "spec": spec.model_dump(mode="json")})
        raise HTTPException(422,
                            detail=[{"field": "spec", "message": "Query rejected by the safety validator"}]) from None


def _compile_fields(p: svc.Prepared, reasons: list[str]) -> dict:
    c = p.compiled
    return dict(sql=p.display_sql, spec_hash=p.spec_hash, sql_hash=p.sql_hash,
                columns=[OutputColumnOut(**vars(o)) for o in c.columns], datasets=c.datasets,
                summary=c.summary, warnings=c.warnings, row_cap=c.row_cap, time_window=c.time_window,
                approval_reasons=reasons, is_summary=c.is_summary)


@router.post("/compile", response_model=CompileResponse, summary="Spec -> SQL (no data read)")
def compile_query(spec: QuerySpec, user: User, conn: DB) -> CompileResponse:
    p = _prepare(conn, user, spec)
    return CompileResponse(**_compile_fields(p, p.compiled.approval_reasons))


@router.post("/preview", response_model=PreviewResponse, summary="Spec -> SQL + row count + first rows")
def preview_query(spec: QuerySpec, user: User, conn: DB, reader: Reader, settings: AppSettings) -> PreviewResponse:
    p = _prepare(conn, user, spec)
    estimate = svc.count_rows(reader, p.compiled, settings)
    rows = svc.preview_rows(reader, p.compiled, settings) if not estimate.timed_out else []
    reasons = svc.approval_reasons(p.compiled, estimate, settings)
    if estimate.exceeds_cap:
        p.compiled.warnings.append(f"More rows match than the cap; the extract will stop at {p.compiled.row_cap:,}")
    audit.record(conn, "query.previewed", actor_id=user.user_id, actor_email=user.email,
                 details={"spec_hash": p.spec_hash, "sql_hash": p.sql_hash, "datasets": p.compiled.datasets,
                          "row_count": estimate.count, "approval_reasons": reasons})
    return PreviewResponse(**_compile_fields(p, reasons), rows=rows,
                           row_estimate=RowEstimateOut(**vars(estimate)), needs_approval=bool(reasons))
