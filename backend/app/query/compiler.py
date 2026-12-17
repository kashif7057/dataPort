"""Query Spec -> SQL. The only path to executable SQL in DataPort.

Safety by construction
* Identifiers (schemas, tables, columns) come ONLY from the catalog snapshot, never from
  the spec text; anything the catalog doesn't know is rejected before SQL exists.
* Every user-supplied value becomes a bound parameter (%(pN)s), typed to the column.
* Policy is injected here and cannot be removed by the spec:
    - domain scoping (datasets outside the user's domains do not exist for them),
    - row-level predicates from app.row_level_policy, on every dataset in the query,
    - PII columns are HMAC-masked unless the user holds a PII entitlement, and cannot be
      filtered or sorted on without one (prevents "guess the value" probing).
* Joins only follow curated many-to-one join definitions (no row fan-out).
* Every query has ORDER BY (deterministic output) and a LIMIT capped by role.
* Summaries (GROUP BY, totals, window functions) follow the same rules, plus:
    - no grouping on, or totals over, personal data the user can't see unmasked,
    - groups built from restricted data with fewer than MIN_GROUP_SIZE rows are suppressed
      (an "average salary" of a one-person department is that person's salary),
    - "top N per group" is the only derived table, generated here, never from text.

The compiler is a pure function (spec, catalog snapshot, policy, today) -> CompiledQuery.
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .catalog_snapshot import CatalogSnapshot, ColumnInfo, DatasetInfo
from .spec import RANK_FNS, TIME_FNS, Filter, GroupKey, Measure, QuerySpec, TimeRange, Window
from .values import DATE_TYPES, NUMERIC_TYPES, TEXT_TYPES, coerce

ROLE_ROW_CAPS = {"analyst": 100_000, "approver": 500_000, "admin": 1_000_000}
MIN_GROUP_SIZE = 5                 # smallest group shown when a summary touches restricted data

_GRAIN_LABEL = {"day": "day", "week": "week", "month": "month", "quarter": "quarter", "year": "year", "fy": "FY"}
_FN_LABEL = {"sum": "Total", "avg": "Average", "count": "Count of", "count_distinct": "Distinct",
             "min": "Lowest", "max": "Highest"}
_WIN_LABEL = {"rank": "Rank", "dense_rank": "Rank", "row_number": "Position", "running_total": "Running",
              "share_of_total": "% share of", "change_vs_previous": "Change in", "pct_change_vs_previous": "% change in",
              "moving_avg_3": "3-period avg of"}


# ---------------------------------------------------------------- inputs / outputs
@dataclass(frozen=True)
class UserPolicy:
    user_id: str
    role: str
    domain_ids: frozenset[int]
    row_filters: dict[tuple[str, str], tuple[str, ...]] = field(default_factory=dict)  # (dataset, column) -> allowed
    pii_datasets: frozenset[str] = frozenset()                                        # unmasked PII allowed
    unmask_approved: bool = False     # the worker sets this for an approved request that asked for unmasked columns

    @property
    def is_domain_owner(self) -> bool:
        """Approvers own their domains: their requests need no approval and they may unmask its PII."""
        return self.role == "approver"


@dataclass(frozen=True)
class Issue:
    field: str
    message: str


class SpecError(Exception):
    def __init__(self, issues: list[Issue]):
        self.issues = issues
        super().__init__("; ".join(f"{i.field}: {i.message}" for i in issues))


@dataclass(frozen=True)
class OutputColumn:
    header: str
    dataset: str
    column: str
    masked: bool


@dataclass
class CompiledQuery:
    sql: str
    params: dict[str, Any]
    columns: list[OutputColumn]
    datasets: list[str]                      # dataset codes used (base first)
    tables: list[str]                        # schema.table used, for the validator allowlist
    row_cap: int
    approval_reasons: list[str]
    self_approved: bool                      # requester owns the domain: no approval step
    summary: list[str]                       # plain-language description of what will be extracted
    warnings: list[str]
    time_window: tuple[date, date] | None    # inclusive
    is_summary: bool = False
    scan_count_sql: str | None = None        # summaries: counts the rows READ (approval is judged on those)


# ---------------------------------------------------------------- helpers
def quote_ident(name: str) -> str:
    # '%' is doubled because the SQL is executed with bound parameters (psycopg treats a lone % as a
    # placeholder); render_sql turns '%%' back into '%' for display. Headers like "% share of ..." need it.
    return '"' + name.replace('"', '""').replace("%", "%%") + '"'


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _quarter_start(d: date) -> date:
    return date(d.year, 3 * ((d.month - 1) // 3) + 1, 1)


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def resolve_time_window(tr: TimeRange, today: date) -> tuple[date, date]:
    """Inclusive (start, end). Quarters are Jan/Apr/Jul/Oct, which line up with the Indian
    fiscal year (FY Q1 = Apr-Jun). Fiscal year = 1 Apr - 31 Mar."""
    fy_start = date(today.year if today.month >= 4 else today.year - 1, 4, 1)
    match tr.preset:
        case "last_7d":
            return today - timedelta(days=6), today
        case "last_30d":
            return today - timedelta(days=29), today
        case "current_month":
            start = today.replace(day=1)
            return start, _add_months(start, 1) - timedelta(days=1)
        case "prev_month":
            start = _add_months(today.replace(day=1), -1)
            return start, today.replace(day=1) - timedelta(days=1)
        case "current_quarter":
            start = _quarter_start(today)
            return start, _add_months(start, 3) - timedelta(days=1)
        case "prev_quarter":
            start = _add_months(_quarter_start(today), -3)
            return start, _quarter_start(today) - timedelta(days=1)
        case "current_fy":
            return fy_start, date(fy_start.year + 1, 3, 31)
        case "prev_fy":
            return date(fy_start.year - 1, 4, 1), date(fy_start.year, 3, 31)
        case "custom":
            return tr.start, tr.end  # type: ignore[return-value]
    raise ValueError(f"unknown preset {tr.preset}")


def _fmt_date(d: date) -> str:
    return d.strftime("%d %b %Y")


# ---------------------------------------------------------------- compiler
class _Compiler:
    def __init__(self, spec: QuerySpec, snap: CatalogSnapshot, policy: UserPolicy, today: date):
        self.spec, self.snap, self.policy, self.today = spec, snap, policy, today
        self.issues: list[Issue] = []
        self.warnings: list[str] = []
        self.summary: list[str] = []
        self.params: dict[str, Any] = {}
        self.aliases: dict[str, str] = {}            # dataset code -> t0, t1 ...
        self.base: DatasetInfo | None = None
        self.unmask: set[tuple[str, str]] = set()    # (dataset, column) asked to be unmasked

    # -- utilities ------------------------------------------------------
    def err(self, fld: str, msg: str) -> None:
        self.issues.append(Issue(fld, msg))

    def param(self, value: Any) -> str:
        name = f"p{len(self.params) + 1}"
        self.params[name] = value
        return f"%({name})s"

    def visible(self, code: str) -> DatasetInfo | None:
        ds = self.snap.datasets.get(code)
        return ds if ds and ds.domain_id in self.policy.domain_ids else None

    def resolve(self, ref: str, fld: str) -> tuple[DatasetInfo, ColumnInfo] | None:
        """'column' -> base dataset; 'dataset.column' -> that dataset (must be base or joined)."""
        assert self.base is not None
        if "." in ref:
            ds_code, col_name = ref.split(".", 1)
        else:
            ds_code, col_name = self.base.code, ref
        if ds_code not in self.aliases:
            if self.visible(ds_code):
                self.err(fld, f"'{ds_code}' is not part of this query; add it to joins first")
            else:
                self.err(fld, f"unknown dataset '{ds_code}'")
            return None
        ds = self.snap.datasets[ds_code]
        col = ds.columns.get(col_name)
        if col is None:
            self.err(fld, f"'{col_name}' is not a column of {ds.name}")
            return None
        return ds, col

    def expr(self, ds: DatasetInfo, col: ColumnInfo) -> str:
        return f"{self.aliases[ds.code]}.{quote_ident(col.name)}"

    def entitled(self, ds: DatasetInfo) -> bool:
        return ds.code in self.policy.pii_datasets

    def pii_hidden(self, ds: DatasetInfo, col: ColumnInfo) -> bool:
        if not col.is_pii or self.entitled(ds):
            return False
        if (ds.code, col.name) in self.unmask and (self.policy.unmask_approved or self.policy.is_domain_owner):
            return False
        return True

    def resolve_unmask(self) -> list[str]:
        """Validate spec.unmask; return display names that need an approver to unmask."""
        selected = set()
        for ref in self.spec.select:
            selected.add(ref if "." in ref else f"{self.spec.dataset}.{ref}")
        needs = []
        for i, ref in enumerate(self.spec.unmask):
            fld = f"unmask[{i}]"
            full = ref if "." in ref else f"{self.spec.dataset}.{ref}"
            if full not in selected:
                self.err(fld, f"'{ref}' must also be selected")
                continue
            r = self.resolve(ref, fld)
            if r is None:
                continue
            ds, col = r
            if not col.is_pii:
                self.err(fld, f"{col.display_name} is not personal data; it is never masked")
                continue
            self.unmask.add((ds.code, col.name))
            if not self.entitled(ds) and not self.policy.is_domain_owner:
                needs.append(col.display_name)
        return needs

    # -- sections --------------------------------------------------------
    def from_clause(self) -> list[str]:
        base = self.visible(self.spec.dataset)
        if base is None:
            self.err("dataset", f"unknown dataset '{self.spec.dataset}'")
            raise SpecError(self.issues)
        self.base = base
        self.aliases[base.code] = "t0"
        lines = [f"FROM {quote_ident(base.physical_schema)}.{quote_ident(base.physical_table)} AS t0"]
        names = [base.name]
        for i, target_code in enumerate(self.spec.joins, start=1):
            fld = f"joins[{i - 1}]"
            target = self.visible(target_code)
            join = base.joins.get(target_code)
            if target is None:
                self.err(fld, f"unknown dataset '{target_code}'")
            elif target_code in self.aliases:
                self.err(fld, f"'{target_code}' is joined more than once")
            elif join is None:
                self.err(fld, f"{base.name} has no defined join to {target.name}")
            elif join.cardinality != "many_to_one":
                self.err(fld, f"join {base.code} -> {target_code} is {join.cardinality}; only many-to-one "
                              "joins are allowed (they never duplicate rows)")
            else:
                alias = f"t{i}"
                self.aliases[target_code] = alias
                lines.append(f"LEFT JOIN {quote_ident(target.physical_schema)}.{quote_ident(target.physical_table)} "
                             f"AS {alias} ON {alias}.{quote_ident(join.to_column)} = t0.{quote_ident(join.from_column)}")
                names.append(target.name)
        self.summary.append("From " + " joined with ".join(names))
        return lines

    def select_clause(self) -> tuple[list[OutputColumn], list[str]]:
        outputs: list[OutputColumn] = []
        exprs: list[str] = []
        seen: set[tuple[str, str]] = set()
        headers: dict[str, int] = {}
        masked_names: list[str] = []
        for i, ref in enumerate(self.spec.select):
            r = self.resolve(ref, f"select[{i}]")
            if r is None:
                continue
            ds, col = r
            if (ds.code, col.name) in seen:
                self.err(f"select[{i}]", f"'{ref}' is selected twice")
                continue
            seen.add((ds.code, col.name))
            masked = self.pii_hidden(ds, col)
            header = col.display_name + (" (masked)" if masked else "")
            if header in headers:
                header = f"{header} ({ds.name})"
            headers[header] = 1
            e = self.expr(ds, col)
            if masked:
                # Deterministic keyed hash: same input -> same token (joins/dedup still work),
                # irreversible without the server key. The key is a session setting, never in SQL text.
                e = (f"'pii_' || substr(encode(hmac({e}::text, current_setting('dataport.pii_key'), 'sha256'), "
                     f"'hex'), 1, 16)")
                masked_names.append(col.display_name)
            exprs.append(f"    {e} AS {quote_ident(header)}")
            outputs.append(OutputColumn(header=header, dataset=ds.code, column=col.name, masked=masked))
        if masked_names:
            self.summary.append("Personal data masked: " + ", ".join(masked_names))
        return outputs, exprs

    def filter_clause(self, f: Filter, i: int) -> str | None:
        fld = f"filters[{i}]"
        r = self.resolve(f.column, fld)
        if r is None:
            return None
        ds, col = r
        if self.pii_hidden(ds, col) and f.op not in ("is_null", "not_null"):
            self.err(fld, f"filtering on personal data ({col.display_name}) requires PII access")
            return None
        e = self.expr(ds, col)
        dtype = col.data_type
        if f.op in ("between", "gte", "lte", "gt", "lt") and dtype not in NUMERIC_TYPES | DATE_TYPES:
            self.err(fld, f"'{f.op}' needs a number or date column; {col.display_name} is {dtype}")
            return None
        if f.op == "contains" and dtype not in TEXT_TYPES:
            self.err(fld, f"'contains' only works on text columns; {col.display_name} is {dtype}")
            return None
        try:
            vals = [coerce(v, dtype) for v in f.values]
        except ValueError as ex:
            self.err(fld, f"{col.display_name}: {ex}")
            return None

        shown = ", ".join(str(v) for v in vals)
        match f.op:
            case "eq":
                sql, text = f"{e} = {self.param(vals[0])}", f"{col.display_name} is {shown}"
            case "neq":
                sql, text = f"{e} IS DISTINCT FROM {self.param(vals[0])}", f"{col.display_name} is not {shown}"
            case "in":
                sql, text = f"{e} = ANY({self.param(vals)})", f"{col.display_name} is one of: {shown}"
            case "not_in":
                sql = f"({e} IS NULL OR NOT ({e} = ANY({self.param(vals)})))"
                text = f"{col.display_name} is none of: {shown}"
            case "between":
                lo, hi = sorted(vals)
                sql, text = (f"{e} BETWEEN {self.param(lo)} AND {self.param(hi)}",
                             f"{col.display_name} between {lo} and {hi}")
            case "gte":
                sql, text = f"{e} >= {self.param(vals[0])}", f"{col.display_name} ≥ {shown}"
            case "lte":
                sql, text = f"{e} <= {self.param(vals[0])}", f"{col.display_name} ≤ {shown}"
            case "gt":
                sql, text = f"{e} > {self.param(vals[0])}", f"{col.display_name} > {shown}"
            case "lt":
                sql, text = f"{e} < {self.param(vals[0])}", f"{col.display_name} < {shown}"
            case "contains":
                sql = f"{e} ILIKE {self.param('%' + _escape_like(str(vals[0])) + '%')}"
                text = f"{col.display_name} contains '{vals[0]}'"
            case "is_null":
                sql, text = f"{e} IS NULL", f"{col.display_name} is empty"
            case "not_null":
                sql, text = f"{e} IS NOT NULL", f"{col.display_name} is not empty"
        self.summary.append(text)
        return sql

    def time_clause(self) -> tuple[str | None, tuple[date, date] | None]:
        tr = self.spec.time_range
        if tr is None:
            return None, None
        assert self.base is not None
        ref = tr.column or self.base.default_date_column
        if not ref:
            self.err("time_range.column", f"{self.base.name} has no default date column; name one")
            return None, None
        r = self.resolve(ref, "time_range.column")
        if r is None:
            return None, None
        ds, col = r
        if not col.is_date:
            self.err("time_range.column", f"{col.display_name} is not a date column")
            return None, None
        start, end = resolve_time_window(tr, self.today)
        # an "open-ended" range like 9999-12-31 would overflow the half-open bound below (and means nothing)
        for name, d in (("start", start), ("end", end)):
            if not (date(1990, 1, 1) <= d <= date(2100, 12, 31)):
                self.err(f"time_range.{name}", f"{d.isoformat()} is outside 1990-2100; leave time_range out "
                                                "if the user gave no period")
                return None, None
        if start > end:
            self.err("time_range", f"the range starts ({start}) after it ends ({end})")
            return None, None
        e = self.expr(ds, col)
        self.summary.append(f"{col.display_name} from {_fmt_date(start)} to {_fmt_date(end)}")
        # half-open interval also works for timestamp columns
        return f"{e} >= {self.param(start)} AND {e} < {self.param(end + timedelta(days=1))}", (start, end)

    def policy_clauses(self) -> list[str]:
        out = []
        for ds_code, alias in self.aliases.items():
            ds = self.snap.datasets[ds_code]
            for (pol_ds, column), allowed in sorted(self.policy.row_filters.items()):
                if pol_ds != ds_code or column not in ds.columns:
                    continue
                out.append(f"{alias}.{quote_ident(column)}::text = ANY({self.param(list(allowed))})")
                self.summary.append(f"Access policy: {ds.name} limited by {ds.columns[column].display_name}")
        return out

    def order_clause(self) -> str:
        assert self.base is not None
        keys = []
        for i, s in enumerate(self.spec.sort):
            r = self.resolve(s.column, f"sort[{i}]")
            if r is None:
                continue
            ds, col = r
            if self.pii_hidden(ds, col):
                self.err(f"sort[{i}]", f"sorting on personal data ({col.display_name}) requires PII access")
                continue
            keys.append(f"{self.expr(ds, col)} {s.direction.upper()}")
        # always end with the primary key: deterministic order, stable previews and exports
        keys.append(f"t0.{quote_ident(self.base.primary_key)}")
        return "ORDER BY " + ", ".join(keys)


    # -- summaries (GROUP BY / totals / windows) ---------------------------
    def _full_ref(self, ref: str) -> str:
        return ref if "." in ref else f"{self.spec.dataset}.{ref}"

    def group_key(self, gk: GroupKey, i: int) -> tuple[str, str, bool] | None:
        """-> (expression, header, is_time)"""
        fld = f"group_by[{i}]"
        r = self.resolve(gk.column, fld)
        if r is None:
            return None
        ds, col = r
        if self.pii_hidden(ds, col):
            self.err(fld, f"grouping by personal data ({col.display_name}) requires PII access")
            return None
        e = self.expr(ds, col)
        if gk.grain is None:
            return e, col.display_name, col.is_date
        if not col.is_date:
            self.err(fld, f"'{gk.grain}' only applies to date columns; {col.display_name} is not a date")
            return None
        if gk.grain == "day":
            out = f"({e})::date"
        elif gk.grain == "fy":                     # Indian fiscal year, April to March: 'FY2026-27'
            y = f"(EXTRACT(YEAR FROM {e})::int - CASE WHEN EXTRACT(MONTH FROM {e}) < 4 THEN 1 ELSE 0 END)"
            out = f"'FY' || {y}::text || '-' || RIGHT(({y} + 1)::text, 2)"
        else:                                      # constant from the Grain literal, never user text
            out = f"date_trunc('{gk.grain}', {e})::date"
        return out, f"{col.display_name} ({_GRAIN_LABEL[gk.grain]})", True

    def measure(self, m: Measure, i: int) -> tuple[str, str] | None:
        """-> (aggregate expression, header)"""
        fld = f"measures[{i}]"
        if m.fn == "count" and not m.column:
            return "COUNT(1)", "Rows"
        r = self.resolve(m.column or "", fld)
        if r is None:
            return None
        ds, col = r
        if self.pii_hidden(ds, col):
            self.err(fld, f"totals over personal data ({col.display_name}) aren't allowed")
            return None
        numeric = col.data_type in NUMERIC_TYPES
        if m.fn in ("sum", "avg") and not numeric:
            self.err(fld, f"'{m.fn}' needs a number column; {col.display_name} is {col.data_type}")
            return None
        if m.fn in ("min", "max") and not (numeric or col.is_date):
            self.err(fld, f"'{m.fn}' needs a number or date column; {col.display_name} is {col.data_type}")
            return None
        if m.fn in ("min", "max") and numeric and ds.sensitivity_level == "restricted" \
                and not self.policy.is_domain_owner:
            # the highest net pay of a department IS one person's salary, however big the group
            self.err(fld, f"lowest/highest {col.display_name} would reveal one person's value in restricted data; "
                          "use the average or total instead")
            return None
        e = self.expr(ds, col)
        agg = {"sum": f"SUM({e})", "avg": f"ROUND(AVG({e}), 2)", "count": f"COUNT({e})",
               "count_distinct": f"COUNT(DISTINCT {e})", "min": f"MIN({e})", "max": f"MAX({e})"}[m.fn]
        return agg, f"{_FN_LABEL[m.fn]} {col.display_name}"

    def compile_summary(self, from_lines: list[str], where: list[str], row_cap: int) -> tuple[str, list[OutputColumn], str]:
        spec = self.spec
        heads: set[str] = set()

        def unique(h: str) -> str:
            base, n = h, 2
            while h in heads:
                h, n = f"{base} ({n})", n + 1
            heads.add(h)
            return h

        outputs: list[OutputColumn] = []
        select: list[str] = []
        keys: list[tuple[str, str, str, bool]] = []         # (full ref, expr, header, is_time)
        for i, gk in enumerate(spec.group_by):
            got = self.group_key(gk, i)
            if got is None:
                continue
            e, h, is_time = got
            h = unique(h)
            keys.append((self._full_ref(gk.column), e, h, is_time))
            select.append(f"    {e} AS {quote_ident(h)}")
            ds_code, col = self._full_ref(gk.column).split(".", 1)
            outputs.append(OutputColumn(header=h, dataset=ds_code, column=col, masked=False))

        measures: dict[str, tuple[str, str]] = {}           # ref -> (agg, header)
        for i, m in enumerate(spec.measures):
            got = self.measure(m, i)
            if got is None:
                continue
            agg, h = got
            h = unique(h)
            measures[m.ref] = (agg, h)
            select.append(f"    {agg} AS {quote_ident(h)}")
            outputs.append(OutputColumn(header=h, dataset="", column=m.ref, masked=False))

        time_key = next((k for k in keys if k[3]), None)
        windows: dict[str, str] = {}                         # ref -> header
        tops: list[tuple[str, int]] = []
        for i, w in enumerate(spec.windows):
            fld = f"windows[{i}]"
            if w.measure not in measures:
                self.err(fld, f"unknown measure '{w.measure}' (use one of: {', '.join(measures) or 'none'})")
                continue
            part_exprs = []
            for p in w.partition_by:
                k = next((k for k in keys if k[0] == self._full_ref(p)), None)
                if k is None:
                    self.err(fld, f"'{p}' must also be in group_by to rank or total within it")
                else:
                    part_exprs.append(k[1])
            part = f"PARTITION BY {', '.join(part_exprs)} " if part_exprs else ""
            agg, mh = measures[w.measure]
            if w.fn in TIME_FNS:
                if time_key is None:
                    self.err(fld, "running totals, period changes and moving averages need a date in group_by "
                                  "(e.g. invoice_date by month)")
                    continue
                tk = time_key[1]
            if w.fn in RANK_FNS:
                fn = {"rank": "RANK()", "dense_rank": "DENSE_RANK()", "row_number": "ROW_NUMBER()"}[w.fn]
                tiebreak = "".join(f", {k[1]}" for k in keys) if w.fn == "row_number" else ""
                e = f"{fn} OVER ({part}ORDER BY {agg} {w.order.upper()}{tiebreak})"
            elif w.fn == "running_total":
                e = f"SUM({agg}) OVER ({part}ORDER BY {tk} ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)"
            elif w.fn == "share_of_total":
                e = f"ROUND(100.0 * {agg} / NULLIF(SUM({agg}) OVER ({part.strip()}), 0), 2)"
            elif w.fn == "change_vs_previous":
                e = f"{agg} - LAG({agg}) OVER ({part}ORDER BY {tk})"
            elif w.fn == "pct_change_vs_previous":
                prev = f"LAG({agg}) OVER ({part}ORDER BY {tk})"
                e = f"ROUND(100.0 * ({agg} - {prev}) / NULLIF({prev}, 0), 2)"
            else:                                            # moving_avg_3
                e = f"ROUND(AVG({agg}) OVER ({part}ORDER BY {tk} ROWS BETWEEN 2 PRECEDING AND CURRENT ROW), 2)"
            label = f"{_WIN_LABEL[w.fn]} {mh}" if w.fn not in RANK_FNS else f"{_WIN_LABEL[w.fn]} by {mh}"
            if w.partition_by:
                label += " within " + ", ".join(k[2] for k in keys if k[0] in {self._full_ref(p) for p in w.partition_by})
            h = unique(label)
            windows[w.ref] = h
            select.append(f"    {e} AS {quote_ident(h)}")
            outputs.append(OutputColumn(header=h, dataset="", column=w.ref, masked=False))
            if w.top:
                tops.append((h, w.top))
            self.summary.append(h + (f" (top {w.top})" if w.top else ""))

        having = []
        for i, mf in enumerate(spec.measure_filters):
            fld = f"measure_filters[{i}]"
            if mf.measure not in measures:
                self.err(fld, f"unknown measure '{mf.measure}'")
                continue
            agg, mh = measures[mf.measure]
            try:
                vals = [coerce(v, "numeric") for v in mf.values]
            except ValueError as ex:
                self.err(fld, f"{mh}: {ex}")
                continue
            op = {"eq": "=", "gte": ">=", "lte": "<=", "gt": ">", "lt": "<"}.get(mf.op)
            if op:
                having.append(f"{agg} {op} {self.param(vals[0])}")
                self.summary.append(f"Only groups where {mh} {op} {vals[0]}")
            else:
                lo, hi = sorted(vals)
                having.append(f"{agg} BETWEEN {self.param(lo)} AND {self.param(hi)}")
                self.summary.append(f"Only groups where {mh} is between {lo} and {hi}")

        used = [self.snap.datasets[c] for c in self.aliases]
        if any(d.sensitivity_level == "restricted" for d in used):
            having.append(f"COUNT(1) >= {self.param(MIN_GROUP_SIZE)}")
            self.summary.append(f"Groups with fewer than {MIN_GROUP_SIZE} rows are hidden (restricted data)")

        # ORDER BY output names: group keys, measures, windows (all by their header)
        by_ref = {k[0]: k[2] for k in keys} | {r: h for r, (_, h) in measures.items()} | windows
        order: list[str] = []
        for i, srt in enumerate(spec.sort):
            ref = srt.column if srt.column in by_ref else self._full_ref(srt.column)
            if ref not in by_ref:
                self.err(f"sort[{i}]", f"sort by a group_by column, a measure or a window name, not '{srt.column}'")
                continue
            order.append(f"{quote_ident(by_ref[ref])} {srt.direction.upper()}")
        if not order:                                        # sensible defaults
            rank_w = [w for w in spec.windows if w.fn in RANK_FNS and w.ref in windows]
            if rank_w:
                order = [quote_ident(k[2]) for k in keys if k[0] in {self._full_ref(p) for p in rank_w[0].partition_by}]
                order.append(quote_ident(windows[rank_w[0].ref]))
            elif time_key is not None:
                order = [quote_ident(time_key[2])]
            elif measures:
                order = [f"{quote_ident(next(iter(measures.values()))[1])} DESC"]
        order += [quote_ident(k[2]) for k in keys]           # deterministic tie-break
        seen_o: set[str] = set()
        order = [o for o in order if not (o.rsplit(" ", 1)[0] if o.endswith((" ASC", " DESC")) else o) in seen_o
                 and not seen_o.add(o.rsplit(" ", 1)[0] if o.endswith((" ASC", " DESC")) else o)]

        if keys:
            self.summary.insert(1, "Grouped by " + ", ".join(k[2] for k in keys))
        else:
            self.summary.insert(1, "One line of totals (no grouping)")
        self.summary.insert(2, "Totals: " + ", ".join(h for _, h in measures.values()))

        body = "\n".join(from_lines)
        if where:
            body += "\nWHERE " + "\n  AND ".join(where)
        scan = "SELECT COUNT(1) AS n\n" + body
        inner = "SELECT\n" + ",\n".join(select) + "\n" + body
        if keys:
            inner += "\nGROUP BY " + ", ".join(k[1] for k in keys)
        if having:
            inner += "\nHAVING " + "\n  AND ".join(having)
        if tops:
            # "top N per group": the one derived table DataPort generates. Outer query only filters + orders.
            outer_cols = [o.header for o in outputs]
            sql = ("SELECT\n" + ",\n".join(f"    q.{quote_ident(h)}" for h in outer_cols)
                   + "\nFROM (\n" + inner + "\n) AS q"
                   + "\nWHERE " + " AND ".join(f"q.{quote_ident(h)} <= {self.param(n)}" for h, n in tops)
                   + "\nORDER BY " + ", ".join(f"q.{o}" for o in order) + f"\nLIMIT {int(row_cap)}")
        else:
            sql = inner + "\nORDER BY " + ", ".join(order) + f"\nLIMIT {int(row_cap)}"
        return sql, outputs, scan

    # -- main ------------------------------------------------------------
    def compile(self) -> CompiledQuery:
        summary_mode = self.spec.is_summary
        from_lines = self.from_clause()
        unmask_needs = self.resolve_unmask() if self.base is not None and not summary_mode else []
        outputs, select_exprs = ([], []) if summary_mode else self.select_clause()
        where = [w for i, f in enumerate(self.spec.filters) if (w := self.filter_clause(f, i))]
        time_sql, window = self.time_clause()
        if time_sql:
            where.append(time_sql)
        where += self.policy_clauses()

        cap = ROLE_ROW_CAPS.get(self.policy.role, ROLE_ROW_CAPS["analyst"])
        row_cap = self.spec.row_cap
        if row_cap > cap:
            self.warnings.append(f"Row cap lowered from {row_cap:,} to {cap:,} (limit for role {self.policy.role})")
            row_cap = cap

        scan_sql = None
        if summary_mode:
            sql, outputs, scan_sql = self.compile_summary(from_lines, where, row_cap)
            if self.issues:
                raise SpecError(self.issues)
        else:
            order = self.order_clause()
            if self.issues:
                raise SpecError(self.issues)
            sql = "SELECT\n" + ",\n".join(select_exprs) + "\n" + "\n".join(from_lines)
            if where:
                sql += "\nWHERE " + "\n  AND ".join(where)
            sql += f"\n{order}\nLIMIT {int(row_cap)}"

        used = [self.snap.datasets[c] for c in self.aliases]
        # A PII grant or owning the domain is itself the approval for personal data; only extra asks need one.
        reasons = [f"Uses restricted dataset '{d.name}'" for d in used if d.sensitivity_level == "restricted"]
        if unmask_needs:
            reasons.append("Asks for unmasked personal data: " + ", ".join(unmask_needs))
            if not self.policy.unmask_approved:
                self.summary.append("Unmasked once approved: " + ", ".join(unmask_needs))
        owner = self.policy.is_domain_owner
        if owner:
            reasons = []
        self.summary.append(f"At most {row_cap:,} rows" if not summary_mode else f"At most {row_cap:,} result lines")

        return CompiledQuery(
            sql=sql, params=self.params, columns=outputs, datasets=list(self.aliases),
            tables=[f"{d.physical_schema}.{d.physical_table}" for d in used], row_cap=row_cap,
            approval_reasons=reasons, self_approved=owner, summary=self.summary, warnings=self.warnings, time_window=window,
            is_summary=summary_mode, scan_count_sql=scan_sql,
        )


def compile_spec(spec: QuerySpec, snapshot: CatalogSnapshot, policy: UserPolicy,
                 today: date | None = None) -> CompiledQuery:
    """Raises SpecError listing every problem found (not just the first)."""
    return _Compiler(spec, snapshot, policy, today or date.today()).compile()
