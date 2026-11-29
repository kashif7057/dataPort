"""Query Spec v1: the ONLY input the SQL builder accepts.

Both the wizard and the chat (LLM) produce this structure. It names datasets and columns
by their catalog codes; it can never contain SQL. Every field is validated against the
catalog and the user's policy by the compiler before any SQL exists.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

FilterOp = Literal["eq", "neq", "in", "not_in", "between", "gte", "lte", "gt", "lt",
                   "contains", "is_null", "not_null"]

# how many values each operator takes
_ARITY = {"eq": 1, "neq": 1, "gte": 1, "lte": 1, "gt": 1, "lt": 1, "contains": 1,
          "between": 2, "is_null": 0, "not_null": 0}


class Filter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    column: str = Field(description="'column' on the main dataset, or 'dataset.column' for a joined one",
                        examples=["status", "vendors.state"])
    op: FilterOp
    values: list[str | int | float] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def _check_arity(self) -> "Filter":
        expected = _ARITY.get(self.op)
        if expected is not None and len(self.values) != expected:
            raise ValueError(f"operator '{self.op}' takes {expected} value(s), got {len(self.values)}")
        if self.op in ("in", "not_in") and not self.values:
            raise ValueError(f"operator '{self.op}' needs at least one value")
        return self


class TimeRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    column: str | None = Field(default=None, description="Date column; defaults to the dataset's default date column")
    preset: Literal["last_7d", "last_30d", "prev_month", "current_month", "current_quarter",
                    "prev_quarter", "current_fy", "prev_fy", "custom"]
    start: date | None = None
    end: date | None = Field(default=None, description="Inclusive")

    @model_validator(mode="after")
    def _check_custom(self) -> "TimeRange":
        if self.preset == "custom":
            if not (self.start and self.end):
                raise ValueError("custom time range needs start and end")
            if self.start > self.end:
                raise ValueError("time range start is after end")
        return self


class SortKey(BaseModel):
    model_config = ConfigDict(extra="forbid")

    column: str
    direction: Literal["asc", "desc"] = "asc"


class QuerySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")      # unknown keys (e.g. "sql") are rejected outright

    spec_version: Literal[1] = 1
    dataset: str = Field(examples=["invoices"])
    joins: list[str] = Field(default_factory=list, max_length=3,
                             description="Datasets to join (many-to-one only, via curated join definitions)",
                             examples=[["vendors"]])
    select: list[str] = Field(min_length=1, max_length=60, examples=[["invoice_number", "vendors.vendor_name",
                                                                       "total_amount", "status"]])
    filters: list[Filter] = Field(default_factory=list, max_length=30)
    time_range: TimeRange | None = None
    sort: list[SortKey] = Field(default_factory=list, max_length=5)
    unmask: list[str] = Field(default_factory=list, max_length=20,
                              description="Selected personal-data columns the requester asks to receive unmasked. "
                                          "Without a PII grant this needs approval; until approved they stay masked.")
    row_cap: int = Field(default=100_000, ge=1, le=1_000_000)
    output: Literal["csv", "xlsx"] = "csv"

    def canonical_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))

    def spec_hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode()).hexdigest()
