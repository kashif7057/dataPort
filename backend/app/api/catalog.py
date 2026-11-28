"""Catalog API: Steps 1-5 of the user flow (domain -> dataset -> columns -> filter values).

Datasets outside the caller's domains return 404, not 403, so the API never confirms
that a restricted dataset exists."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from ..schemas import (ColumnOut, DatasetDetail, DatasetSummary, DomainOut, JoinOut, SearchHit, ValueOut,
                       VerifyRequest, VerifyResponse)
from ..services import catalog as svc
from .deps import DB, User

router = APIRouter(prefix="/api/catalog", tags=["catalog"])

_RESOLVED = {"exact", "corrected", "valid"}


def _dataset_or_404(conn, user, code: str) -> dict:
    ds = svc.get_dataset(conn, user, code)
    if ds is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"Dataset '{code}' not found")
    return ds


def _column_or_404(conn, ds: dict, column: str) -> dict:
    col = svc.get_column(conn, ds["dataset_id"], column)
    if col is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"Column '{column}' not found in '{ds['code']}'")
    return col


@router.get("/domains", response_model=list[DomainOut], summary="Step 1: domains I can access")
def domains(user: User, conn: DB):
    return svc.list_domains(conn, user)


@router.get("/datasets", response_model=list[DatasetSummary], summary="Step 2: dataset cards")
def datasets(user: User, conn: DB, domain: Annotated[str | None, Query(description="Filter by domain code")] = None):
    return svc.list_datasets(conn, user, domain)


@router.get("/datasets/{code}", response_model=DatasetDetail, summary="Step 3: dataset with columns and joins")
def dataset_detail(code: str, user: User, conn: DB):
    ds = _dataset_or_404(conn, user, code)
    return DatasetDetail(
        **{k: v for k, v in ds.items() if k != "dataset_id"},
        columns=[ColumnOut(**c) for c in svc.get_columns(conn, ds["dataset_id"])],
        joins=[JoinOut(**j) for j in svc.get_joins(conn, user, ds["dataset_id"])],
    )


@router.get("/datasets/{code}/columns/{column}/values", response_model=list[ValueOut],
            summary="Step 4: filter autocomplete (prefix + fuzzy match)")
def column_values(code: str, column: str, user: User, conn: DB,
                  q: Annotated[str | None, Query(max_length=100)] = None,
                  limit: Annotated[int, Query(ge=1, le=50)] = 20):
    ds = _dataset_or_404(conn, user, code)
    col = _column_or_404(conn, ds, column)
    if not col["has_value_list"]:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            detail="No value list for this column (PII, identifier, measure or high-cardinality). "
                                   "Type the value; it will be checked by format.")
    allowed = svc.allowed_values(conn, user, ds["dataset_id"], column)
    return svc.column_values(conn, col["column_id"], q, limit, allowed)


@router.post("/datasets/{code}/columns/{column}/verify", response_model=VerifyResponse,
             summary="Step 5: verify filter values (exact, case fix, fuzzy suggestions, format/type check)")
def verify(code: str, column: str, body: VerifyRequest, user: User, conn: DB):
    ds = _dataset_or_404(conn, user, code)
    col = _column_or_404(conn, ds, column)
    allowed = svc.allowed_values(conn, user, ds["dataset_id"], column)
    results = svc.verify_values(conn, col, body.values, allowed)
    return VerifyResponse(dataset=code, column=column, results=results,
                          all_resolved=all(r["status"] in _RESOLVED for r in results))


@router.get("/search", response_model=list[SearchHit], summary="Find datasets/columns by business words")
def search(user: User, conn: DB, q: Annotated[str, Query(min_length=2, max_length=100)],
           limit: Annotated[int, Query(ge=1, le=50)] = 20):
    return svc.search(conn, user, q, limit)
