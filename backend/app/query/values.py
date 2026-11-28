"""Parsing business-style input values into typed Python values (no database needed)."""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y")

_MULTIPLIERS = {"k": Decimal(1_000), "l": Decimal(1_00_000), "lakh": Decimal(1_00_000),
                "lakhs": Decimal(1_00_000), "lac": Decimal(1_00_000), "cr": Decimal(1_00_00_000),
                "crore": Decimal(1_00_00_000), "crores": Decimal(1_00_00_000)}


def parse_date(raw: str | date) -> date | None:
    if isinstance(raw, date):
        return raw
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(str(raw).strip(), fmt).date()
        except ValueError:
            continue
    return None


def parse_number(raw: str | int | float | Decimal) -> Decimal | None:
    """'50,000' -> 50000, '5 lakh' -> 500000, '1.2 cr' -> 12000000, '₹2,500.50' -> 2500.5"""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float, Decimal)):
        return Decimal(str(raw))
    cleaned = str(raw).strip().replace(",", "").replace("₹", "").replace("INR", "").replace("Rs.", "").strip()
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*([a-zA-Z]*)", cleaned)
    if not m:
        return None
    try:
        number = Decimal(m.group(1))
    except InvalidOperation:
        return None
    unit = m.group(2).lower()
    if unit and unit not in _MULTIPLIERS:
        return None
    value = number * _MULTIPLIERS.get(unit, Decimal(1))
    return value.quantize(Decimal(1)) if value == value.to_integral_value() else value.normalize()


def parse_bool(raw: str | int | bool) -> bool | None:
    if isinstance(raw, bool):
        return raw
    s = str(raw).strip().lower()
    if s in ("true", "t", "yes", "y", "1"):
        return True
    if s in ("false", "f", "no", "n", "0"):
        return False
    return None


INTEGER_TYPES = {"smallint", "integer", "bigint"}
NUMERIC_TYPES = {"numeric", "real", "double precision"} | INTEGER_TYPES
DATE_TYPES = {"date", "timestamp without time zone", "timestamp with time zone"}
TEXT_TYPES = {"text", "character varying", "character"}


def coerce(raw, data_type: str):
    """Convert one filter value to the column's type. Raises ValueError with a readable message."""
    if data_type in INTEGER_TYPES:
        n = parse_number(raw)
        if n is None or n != n.to_integral_value():
            raise ValueError(f"'{raw}' is not a whole number")
        return int(n)
    if data_type in NUMERIC_TYPES:
        n = parse_number(raw)
        if n is None:
            raise ValueError(f"'{raw}' is not a number (examples: 50000, 50,000, 5 lakh, 1.2 cr)")
        return n
    if data_type in DATE_TYPES:
        d = parse_date(raw)
        if d is None:
            raise ValueError(f"'{raw}' is not a date (examples: 2026-03-31, 31-03-2026, 31 Mar 2026)")
        return d
    if data_type == "boolean":
        b = parse_bool(raw)
        if b is None:
            raise ValueError(f"'{raw}' is not true/false")
        return b
    return str(raw)
