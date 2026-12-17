"""Render a compiled query with its parameters inlined, for DISPLAY only (the review screen,
the audit log and the validator). Execution always uses bound parameters."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any

_PLACEHOLDER = re.compile(r"%\((\w+)\)s|%%")


def literal(v: Any) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, Decimal)):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, date):
        return f"DATE '{v.isoformat()}'"
    if isinstance(v, (list, tuple)):
        return "ARRAY[" + ", ".join(literal(x) for x in v) + "]"
    return "'" + str(v).replace("'", "''") + "'"


def render_sql(sql: str, params: dict[str, Any]) -> str:
    # one pass, so a '%%' inside an inlined value is never touched: placeholders -> literals, '%%' -> '%'
    return _PLACEHOLDER.sub(lambda m: literal(params[m.group(1)]) if m.group(1) else "%", sql)
