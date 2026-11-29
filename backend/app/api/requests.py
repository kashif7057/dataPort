"""Extract requests: submit, track, approve/reject, download (Steps 9-11)."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from psycopg import Connection
from pydantic import BaseModel, Field

from ..core.db import get_reader_conn
from ..query.compiler import SpecError
from ..query.spec import QuerySpec
from ..query.validator import SqlRejected
from ..services import requests as rsvc
from .deps import DB, AppSettings, DataUser, User

router = APIRouter(prefix="/api", tags=["requests"])
Reader = Annotated[Connection, Depends(get_reader_conn)]


class SubmitIn(BaseModel):
    spec: QuerySpec
    nl_query: str | None = Field(default=None, max_length=2000)
    thread_id: str | None = None


class ReviewIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class RejectIn(BaseModel):
    note: str = Field(min_length=3, max_length=1000)


class RequestOut(BaseModel):
    request_id: UUID
    request_no: int
    reference: str
    status: str
    dataset: str | None
    dataset_name: str | None
    domain: str | None
    nl_query: str | None
    requester_name: str
    requester_email: str
    needs_approval: bool
    approval_reasons: list[str]
    approver_name: str | None
    approved_at: datetime | None
    rejection_note: str | None
    estimated_rows: int | None
    row_count: int | None
    file_size_bytes: int | None
    download_expires_at: datetime | None
    download_count: int
    error_message: str | None
    generated_sql: str | None
    query_spec: dict[str, Any] | None
    created_at: datetime
    completed_at: datetime | None
    can_download: bool = False


class RequestDetail(RequestOut):
    events: list[dict[str, Any]]


def _out(r: dict, user=None) -> RequestOut:
    can = (user is not None and r["requested_by"] == user.user_id and r["status"] == "completed"
           and r["download_expires_at"] is not None and r["download_expires_at"] > datetime.now().astimezone())
    return RequestOut(**{k: r.get(k) for k in RequestOut.model_fields if k not in ("reference", "can_download")},
                      reference=f"DP-{r['request_no']:06d}", can_download=can)


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except rsvc.RequestError as e:
        raise HTTPException(e.status, str(e)) from None


@router.post("/requests", response_model=RequestOut, status_code=201, summary="Submit an extract request")
def submit(body: SubmitIn, user: DataUser, conn: DB, reader: Reader, settings: AppSettings):
    try:
        req = _call(rsvc.submit, conn, reader, user, settings, body.spec, nl_query=body.nl_query, thread_id=body.thread_id)
    except SpecError as e:
        raise HTTPException(422, [{"field": i.field, "message": i.message} for i in e.issues]) from None
    except SqlRejected:
        raise HTTPException(422, [{"field": "spec", "message": "Rejected by the safety validator"}]) from None
    return _out(req, user)


@router.get("/requests", response_model=list[RequestOut], summary="My requests")
def mine(user: User, conn: DB):
    return [_out(r, user) for r in rsvc.list_mine(conn, user)]


@router.get("/approvals", response_model=list[RequestOut], summary="Requests waiting for my approval")
def approvals(user: User, conn: DB):
    return [_out(r, user) for r in rsvc.list_pending_approvals(conn, user)]


@router.get("/requests/{request_id}", response_model=RequestDetail, summary="Request detail with history")
def detail(request_id: str, user: User, conn: DB):
    r = _call(rsvc.get_visible, conn, user, request_id)
    return RequestDetail(**_out(r, user).model_dump(), events=rsvc.events(conn, r["request_id"]))


@router.post("/requests/{request_id}/approve", response_model=RequestOut)
def approve(request_id: str, body: ReviewIn, user: User, conn: DB, settings: AppSettings):
    return _out(_call(rsvc.approve, conn, user, settings, request_id, body.note), user)


@router.post("/requests/{request_id}/reject", response_model=RequestOut)
def reject(request_id: str, body: RejectIn, user: User, conn: DB, settings: AppSettings):
    return _out(_call(rsvc.reject, conn, user, settings, request_id, body.note), user)


@router.post("/requests/{request_id}/cancel", response_model=RequestOut)
def cancel(request_id: str, user: User, conn: DB):
    return _out(_call(rsvc.cancel, conn, user, request_id), user)


@router.get("/requests/{request_id}/download", summary="Download the extract (requester only, within 24 h)")
def download(request_id: str, request: Request, user: User, conn: DB, settings: AppSettings):
    r = _call(rsvc.get_visible, conn, user, request_id)
    # only the requester: approvers review the request, they don't get the data
    if r["requested_by"] != user.user_id:
        raise HTTPException(403, "Only the requester can download this extract")
    if r["status"] == "expired" or (r["download_expires_at"] and r["download_expires_at"] <= datetime.now().astimezone()):
        raise HTTPException(410, "This download has expired. Submit the request again to regenerate it.")
    if r["status"] != "completed" or not r["file_path"]:
        raise HTTPException(409, f"The extract is {r['status']}, not ready yet")
    path = Path(r["file_path"]).resolve()
    if path.parent != Path(settings.export_dir).resolve() or not path.is_file():   # never serve outside exports/
        raise HTTPException(410, "The file is no longer available")
    rsvc.record_download(conn, user, r, request.client.host if request.client else "unknown")
    name = re.sub(r"[^A-Za-z0-9_-]", "_", f"DP-{r['request_no']:06d}_{r['dataset'] or 'extract'}")
    return FileResponse(path, media_type="text/csv", filename=f"{name}.csv",
                        headers={"Cache-Control": "no-store", "X-Content-SHA256": r["file_sha256"] or ""})
