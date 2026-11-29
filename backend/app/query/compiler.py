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

The compiler is a pure function (spec, catalog snapshot, policy, today) -> CompiledQuery.
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .catalog_snapshot import CatalogSnapshot, ColumnInfo, DatasetInfo
from .spec import Filter, QuerySpec, TimeRange
from .values import DATE_TYPES, NUMERIC_TYPES, TEXT_TYPES, coerce

ROLE_ROW_CAPS = {"analyst": 100_000, "approver": 500_000, "admin": 1_000_000}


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


# ---------------------------------------------------------------- helpers
def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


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

    # -- main ------------------------------------------------------------
    def compile(self) -> CompiledQuery:
        from_lines = self.from_clause()
        unmask_needs = self.resolve_unmask() if self.base is not None else []
        outputs, select_exprs = self.select_clause()
        where = [w for i, f in enumerate(self.spec.filters) if (w := self.filter_clause(f, i))]
        time_sql, window = self.time_clause()
        if time_sql:
            where.append(time_sql)
        where += self.policy_clauses()
        order = self.order_clause()

        cap = ROLE_ROW_CAPS.get(self.policy.role, ROLE_ROW_CAPS["analyst"])
        row_cap = self.spec.row_cap
        if row_cap > cap:
            self.warnings.append(f"Row cap lowered from {row_cap:,} to {cap:,} (limit for role {self.policy.role})")
            row_cap = cap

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
        self.summary.append(f"At most {row_cap:,} rows")

        return CompiledQuery(
            sql=sql, params=self.params, columns=outputs, datasets=list(self.aliases),
            tables=[f"{d.physical_schema}.{d.physical_table}" for d in used], row_cap=row_cap,
            approval_reasons=reasons, self_approved=owner, summary=self.summary, warnings=self.warnings, time_window=window,
        )


def compile_spec(spec: QuerySpec, snapshot: CatalogSnapshot, policy: UserPolicy,
                 today: date | None = None) -> CompiledQuery:
    """Raises SpecError listing every problem found (not just the first)."""
    return _Compiler(spec, snapshot, policy, today or date.today()).compile()
