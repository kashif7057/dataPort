"""Query Spec: the ONLY input the SQL builder accepts.

Two shapes, same model:
* rows      - `select` columns, filtered and sorted (an extract);
* summary   - `measures` (sum/count/avg/min/max over columns) grouped by `group_by` keys, optionally
              filtered on the totals (`measure_filters`) and enriched with `windows` (rank, running
              total, share of total, change vs previous period, moving average). Answers "what"
              questions ("revenue by month", "top 5 vendors per state"); never "why".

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


NAME_PATTERN = r"^[a-z][a-z0-9_]{0,40}$"
AggFn = Literal["sum", "count", "count_distinct", "avg", "min", "max"]
Grain = Literal["day", "week", "month", "quarter", "year", "fy"]
WindowFn = Literal["rank", "dense_rank", "row_number", "running_total", "share_of_total",
                   "change_vs_previous", "pct_change_vs_previous", "moving_avg_3"]
RANK_FNS = ("rank", "dense_rank", "row_number")
TIME_FNS = ("running_total", "change_vs_previous", "pct_change_vs_previous", "moving_avg_3")


class GroupKey(BaseModel):
    model_config = ConfigDict(extra="forbid")

    column: str = Field(examples=["vendors.state", "invoice_date"])
    grain: Grain | None = Field(default=None, description="Only for date columns: bucket by day/week/month/quarter/"
                                                          "year or Indian fiscal year (fy)")


class Measure(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fn: AggFn
    column: str | None = Field(default=None, description="Not needed for count (counts rows)")
    name: str | None = Field(default=None, pattern=NAME_PATTERN,
                             description="Reference name for sort/measure_filters/windows; default fn_column")

    @model_validator(mode="after")
    def _check(self) -> "Measure":
        if self.fn != "count" and not self.column:
            raise ValueError(f"'{self.fn}' needs a column")
        return self

    @property
    def ref(self) -> str:
        if self.name:
            return self.name
        return "row_count" if not self.column else f"{self.fn}_{self.column.replace('.', '_')}"


class MeasureFilter(BaseModel):
    """A filter on a total (SQL HAVING), e.g. only vendors whose total is at least 10 lakh."""
    model_config = ConfigDict(extra="forbid")

    measure: str = Field(description="A measure's reference name")
    op: Literal["eq", "gte", "lte", "gt", "lt", "between"]
    values: list[str | int | float] = Field(min_length=1, max_length=2)

    @model_validator(mode="after")
    def _check_arity(self) -> "MeasureFilter":
        if len(self.values) != (2 if self.op == "between" else 1):
            raise ValueError(f"operator '{self.op}' takes {2 if self.op == 'between' else 1} value(s)")
        return self


class Window(BaseModel):
    """Calculated over the totals: rank, running total, share, period-over-period change."""
    model_config = ConfigDict(extra="forbid")

    fn: WindowFn
    measure: str = Field(description="A measure's reference name")
    partition_by: list[str] = Field(default_factory=list, max_length=3,
                                    description="Group-by columns to restart within, e.g. rank vendors within each state")
    order: Literal["asc", "desc"] = Field(default="desc", description="Rank direction (desc = biggest is 1)")
    top: int | None = Field(default=None, ge=1, le=1000, description="Rank functions only: keep the top N per partition")
    name: str | None = Field(default=None, pattern=NAME_PATTERN)

    @model_validator(mode="after")
    def _check(self) -> "Window":
        if self.top is not None and self.fn not in RANK_FNS:
            raise ValueError("'top' only works with rank, dense_rank or row_number")
        return self

    @property
    def ref(self) -> str:
        return self.name or f"{self.fn}_{self.measure}"


class QuerySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")      # unknown keys (e.g. "sql") are rejected outright

    spec_version: Literal[1] = 1
    dataset: str = Field(examples=["invoices"])
    joins: list[str] = Field(default_factory=list, max_length=3,
                             description="Datasets to join (many-to-one only, via curated join definitions)",
                             examples=[["vendors"]])
    select: list[str] = Field(default_factory=list, max_length=60,
                              description="Columns for a row extract. Empty for a summary.",
                              examples=[["invoice_number", "vendors.vendor_name", "total_amount", "status"]])
    filters: list[Filter] = Field(default_factory=list, max_length=30)
    time_range: TimeRange | None = None
    sort: list[SortKey] = Field(default_factory=list, max_length=5)
    unmask: list[str] = Field(default_factory=list, max_length=20,
                              description="Selected personal-data columns the requester asks to receive unmasked. "
                                          "Without a PII grant this needs approval; until approved they stay masked.")
    group_by: list[GroupKey] = Field(default_factory=list, max_length=6)
    measures: list[Measure] = Field(default_factory=list, max_length=10)
    measure_filters: list[MeasureFilter] = Field(default_factory=list, max_length=10)
    windows: list[Window] = Field(default_factory=list, max_length=6)
    row_cap: int = Field(default=100_000, ge=1, le=1_000_000)
    output: Literal["csv", "xlsx"] = "csv"

    @property
    def is_summary(self) -> bool:
        return bool(self.measures or self.group_by)

    @model_validator(mode="after")
    def _check_shape(self) -> "QuerySpec":
        if self.is_summary:
            if not self.measures:
                raise ValueError("a summary needs at least one measure (e.g. count of rows or sum of an amount)")
            if self.select:
                raise ValueError("a summary has no 'select' columns: use group_by and measures")
            if self.unmask:
                raise ValueError("personal data can't be unmasked in a summary")
            refs = [m.ref for m in self.measures]
            if len(set(refs)) != len(refs):
                raise ValueError("measure names must be unique (set 'name' on duplicates)")
            wrefs = [w.ref for w in self.windows]
            if len(set(wrefs)) != len(wrefs) or set(wrefs) & set(refs):
                raise ValueError("window names must be unique and differ from measure names")
        else:
            if not self.select:
                raise ValueError("pick at least one column, or summarise with measures")
            if self.windows or self.measure_filters:
                raise ValueError("windows and measure_filters need measures")
        return self

    def canonical_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))

    def spec_hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode()).hexdigest()
