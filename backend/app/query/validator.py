"""Independent safety check of compiled SQL (defence in depth).

The compiler is already safe by construction. This validator does NOT trust it: it parses
the final SQL with sqlglot and rejects anything that is not exactly one read-only SELECT over
the expected warehouse tables with a bounded LIMIT. If the builder ever had a bug, or someone
edits it carelessly, this is the tripwire. It fails closed: anything it cannot parse is rejected.
"""
from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

# Node types that must never appear (looked up by name: robust across sqlglot versions)
_FORBIDDEN = tuple(t for t in (getattr(exp, n, None) for n in (
    "Insert", "Update", "Delete", "Merge", "Drop", "Create", "Alter", "AlterTable", "TruncateTable",
    "Command", "Into", "Grant", "Revoke", "Set", "Copy", "Transaction", "Commit", "Rollback",
    "Use", "Pragma", "LoadData", "Lock", "With", "Union", "Except", "Intersect", "Star",
)) if t is not None)

# Functions sqlglot does not know natively are parsed as Anonymous. Only these are allowed
# (the window/date/rounding names are listed in case a sqlglot version doesn't know them).
_ALLOWED_ANONYMOUS = {"HMAC", "ENCODE", "CURRENT_SETTING", "RANK", "DENSE_RANK", "ROW_NUMBER", "LAG",
                      "DATE_TRUNC", "RIGHT", "NULLIF", "ROUND"}
_ALLOWED_SETTINGS = {"dataport.pii_key"}


class SqlRejected(Exception):
    pass


def validate_sql(sql: str, allowed_tables: set[str], max_limit: int) -> None:
    """`sql` is the display-rendered SQL (values inlined as literals).
    `allowed_tables` is {"warehouse.invoices", ...}. Raises SqlRejected."""
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except ParseError as e:
        raise SqlRejected(f"could not parse SQL: {e}") from None
    if len(statements) != 1:
        raise SqlRejected(f"expected exactly one statement, found {len(statements)}")
    root = statements[0]
    if not isinstance(root, exp.Select):
        raise SqlRejected(f"only SELECT is allowed, got {type(root).__name__}")

    # The only nesting allowed is the compiler's "top N per group" shape: the outer query reads ONE
    # derived table (FROM (SELECT ...) AS q) and nothing else; everything inside is checked like any query.
    allowed_selects, allowed_subqueries = {id(root)}, set()
    frm = root.args.get("from") or root.args.get("from_")
    if frm is not None and isinstance(frm.this, exp.Subquery):
        inner = frm.this.this
        if not isinstance(inner, exp.Select) or root.args.get("joins"):
            raise SqlRejected("only a single derived table is allowed")
        if root.args.get("group") or root.args.get("having"):
            raise SqlRejected("the outer query may only filter and order")
        allowed_selects.add(id(inner))
        allowed_subqueries.add(id(frm.this))

    for node in root.find_all(exp.Expression):
        if isinstance(node, _FORBIDDEN):
            raise SqlRejected(f"forbidden construct: {type(node).__name__}")
        if (isinstance(node, exp.Subquery) and id(node) not in allowed_subqueries) or \
                (isinstance(node, exp.Select) and id(node) not in allowed_selects):
            raise SqlRejected("subqueries are not allowed")

    tables = {f"{t.db}.{t.name}".lower() for t in root.find_all(exp.Table)}
    unexpected = tables - {t.lower() for t in allowed_tables}
    if unexpected:
        raise SqlRejected(f"table(s) not allowed: {sorted(unexpected)}")
    if not tables:
        raise SqlRejected("no table referenced")
    for t in root.find_all(exp.Table):
        if t.db.lower() != "warehouse":
            raise SqlRejected(f"only the warehouse schema may be queried, got '{t.db}'")

    for fn in root.find_all(exp.Anonymous):
        name = str(fn.name).upper()
        if name not in _ALLOWED_ANONYMOUS:
            raise SqlRejected(f"function not allowed: {name}")
        if name == "CURRENT_SETTING":
            args = fn.expressions
            if not (args and isinstance(args[0], exp.Literal) and args[0].this in _ALLOWED_SETTINGS):
                raise SqlRejected("current_setting may only read dataport.pii_key")

    limit = root.args.get("limit")
    if limit is None:
        raise SqlRejected("query has no LIMIT")
    try:
        n = int(limit.expression.this)
    except (AttributeError, TypeError, ValueError):
        raise SqlRejected("LIMIT must be a plain integer") from None
    if not 0 < n <= max_limit:
        raise SqlRejected(f"LIMIT {n} exceeds the cap of {max_limit}")
