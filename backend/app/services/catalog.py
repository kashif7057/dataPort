"""Catalog queries. Every function is scoped to what the current user may see:
datasets outside the user's domains behave exactly like datasets that don't exist."""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from psycopg import Connection

from .users import CurrentUser

MAX_SUGGESTIONS = 3
SIMILARITY_FLOOR = 0.2


# ---------------------------------------------------------------- domains & datasets
def list_domains(conn: Connection, user: CurrentUser) -> list[dict]:
    return conn.execute(
        """SELECT dm.code, dm.name, dm.description, count(ds.dataset_id)::int AS dataset_count
             FROM catalog.domain dm
             LEFT JOIN catalog.dataset ds ON ds.domain_id = dm.domain_id
            WHERE dm.domain_id = ANY(%s)
            GROUP BY dm.domain_id
            ORDER BY dm.domain_id""",
        (list(user.domain_ids),),
    ).fetchall()


_DATASET_COLUMNS = """
    ds.dataset_id, ds.code, ds.name, ds.description, dm.code AS domain, dm.name AS domain_name,
    ds.owner, ds.source_system, ds.refresh_frequency, ds.sensitivity_level, ds.default_date_column,
    ds.row_count, ds.stats_refreshed_at,
    (SELECT count(*) FROM catalog.column_meta c WHERE c.dataset_id = ds.dataset_id)::int AS column_count
"""


def list_datasets(conn: Connection, user: CurrentUser, domain: str | None = None) -> list[dict]:
    return conn.execute(
        f"""SELECT {_DATASET_COLUMNS}
              FROM catalog.dataset ds JOIN catalog.domain dm USING (domain_id)
             WHERE ds.domain_id = ANY(%(domains)s)
               AND (%(domain)s::text IS NULL OR dm.code = %(domain)s)
             ORDER BY dm.domain_id, ds.dataset_id""",
        {"domains": list(user.domain_ids), "domain": domain},
    ).fetchall()


def get_dataset(conn: Connection, user: CurrentUser, code: str) -> dict | None:
    return conn.execute(
        f"""SELECT {_DATASET_COLUMNS}
              FROM catalog.dataset ds JOIN catalog.domain dm USING (domain_id)
             WHERE ds.code = %s AND ds.domain_id = ANY(%s)""",
        (code, list(user.domain_ids)),
    ).fetchone()


_COLUMN_FIELDS = """
    c.column_id, c.name, c.display_name, c.business_description AS description, c.data_type, c.ordinal,
    c.is_dimension, c.is_measure, c.is_date, c.is_pii, c.is_identifier, c.format_regex, c.unit,
    c.synonyms, c.cardinality, c.null_fraction, c.sample_values,
    EXISTS (SELECT 1 FROM catalog.distinct_value dv WHERE dv.column_id = c.column_id) AS has_value_list
"""


def get_columns(conn: Connection, dataset_id: int) -> list[dict]:
    return conn.execute(
        f"SELECT {_COLUMN_FIELDS} FROM catalog.column_meta c WHERE c.dataset_id = %s ORDER BY c.ordinal",
        (dataset_id,),
    ).fetchall()


def get_column(conn: Connection, dataset_id: int, name: str) -> dict | None:
    return conn.execute(
        f"SELECT {_COLUMN_FIELDS} FROM catalog.column_meta c WHERE c.dataset_id = %s AND c.name = %s",
        (dataset_id, name),
    ).fetchone()


def get_joins(conn: Connection, user: CurrentUser, dataset_id: int) -> list[dict]:
    """Only many_to_one joins to datasets the user can see (the only joins a Query Spec may use)."""
    return conn.execute(
        """SELECT j.join_id, t.code AS to_dataset, t.name AS to_dataset_name,
                  j.from_column, j.to_column, j.cardinality, j.description
             FROM catalog.join_definition j
             JOIN catalog.dataset t ON t.dataset_id = j.to_dataset_id
            WHERE j.from_dataset_id = %s AND j.cardinality = 'many_to_one' AND t.domain_id = ANY(%s)
            ORDER BY j.join_id""",
        (dataset_id, list(user.domain_ids)),
    ).fetchall()


# ---------------------------------------------------------------- values (autocomplete)
def allowed_values(conn: Connection, user: CurrentUser, dataset_id: int, column: str) -> list[str] | None:
    """Row-level policy restriction for this user on this column (None = unrestricted).
    Applied to autocomplete and verification so the catalog never reveals values the
    user could not extract anyway."""
    row = conn.execute(
        "SELECT allowed_values FROM app.row_level_policy WHERE user_id = %s AND dataset_id = %s AND column_name = %s",
        (user.user_id, dataset_id, column),
    ).fetchone()
    return row["allowed_values"] if row else None


def column_values(conn: Connection, column_id: int, q: str | None, limit: int,
                  allowed: list[str] | None) -> list[dict]:
    if not q:
        return conn.execute(
            """SELECT value, frequency, 1.0::real AS score FROM catalog.distinct_value
                WHERE column_id = %(cid)s AND (%(allowed)s::text[] IS NULL OR value = ANY(%(allowed)s))
                ORDER BY frequency DESC, value LIMIT %(limit)s""",
            {"cid": column_id, "allowed": allowed, "limit": limit},
        ).fetchall()
    # prefix matches first, then substring, then fuzzy (trigram) matches
    return conn.execute(
        """SELECT value, frequency, score FROM (
               SELECT value, frequency,
                      CASE WHEN lower(value) LIKE lower(%(prefix)s) THEN 1.0
                           WHEN strpos(lower(value), lower(%(q)s)) > 0 THEN 0.8
                           ELSE similarity(value, %(q)s) END::real AS score
                 FROM catalog.distinct_value
                WHERE column_id = %(cid)s
                  AND (%(allowed)s::text[] IS NULL OR value = ANY(%(allowed)s))
           ) s
          WHERE score >= %(floor)s
          ORDER BY score DESC, frequency DESC, value
          LIMIT %(limit)s""",
        {"cid": column_id, "q": q, "prefix": _like_prefix(q), "allowed": allowed,
         "floor": SIMILARITY_FLOOR, "limit": limit},
    ).fetchall()


def _like_prefix(q: str) -> str:
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


# ---------------------------------------------------------------- verification (Step 5)
_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d %b %Y", "%d %B %Y")


def _parse_date(raw: str) -> date | None:
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _parse_number(raw: str) -> Decimal | None:
    cleaned = raw.strip().replace(",", "").replace("₹", "").replace("INR", "").strip()
    multipliers = {"k": Decimal(1_000), "l": Decimal(1_00_000), "lakh": Decimal(1_00_000),
                   "lakhs": Decimal(1_00_000), "cr": Decimal(1_00_00_000), "crore": Decimal(1_00_00_000)}
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*([a-zA-Z]*)", cleaned)
    if not m:
        return None
    try:
        number = Decimal(m.group(1))
    except InvalidOperation:
        return None
    unit = m.group(2).lower()
    if unit and unit not in multipliers:
        return None
    value = number * multipliers.get(unit, Decimal(1))
    return value.quantize(Decimal(1)) if value == value.to_integral_value() else value.normalize()


def verify_values(conn: Connection, column: dict, values: list[str], allowed: list[str] | None) -> list[dict]:
    """Deterministic filter verification. Each result has a status:
    exact | corrected | suggestions | not_found | valid | invalid | unchecked."""
    results = []
    for raw in values:
        raw = str(raw)
        if column["has_value_list"]:
            results.append(_verify_against_values(conn, column["column_id"], raw, allowed))
        elif column["format_regex"]:
            ok = re.fullmatch(column["format_regex"], raw.strip()) is not None
            results.append({"input": raw, "status": "valid" if ok else "invalid",
                            "value": raw.strip() if ok else None,
                            "message": None if ok else f"Expected format {column['format_regex']}"})
        elif column["is_measure"]:
            n = _parse_number(raw)
            results.append({"input": raw, "status": "valid" if n is not None else "invalid",
                            "value": str(n) if n is not None else None,
                            "message": None if n is not None else "Not a number (examples: 50000, 50,000, 5 lakh, 1.2 cr)"})
        elif column["is_date"]:
            d = _parse_date(raw)
            results.append({"input": raw, "status": "valid" if d else "invalid",
                            "value": d.isoformat() if d else None,
                            "message": None if d else "Not a date (examples: 2026-03-31, 31-03-2026, 31 Mar 2026)"})
        else:
            results.append({"input": raw, "status": "unchecked", "value": raw, "suggestions": [],
                            "message": "Free-text column: value cannot be checked in advance"})
    return results


def _verify_against_values(conn: Connection, column_id: int, raw: str, allowed: list[str] | None) -> dict:
    params = {"cid": column_id, "v": raw.strip(), "allowed": allowed, "floor": SIMILARITY_FLOOR,
              "n": MAX_SUGGESTIONS}
    row = conn.execute(
        """SELECT value, (value = %(v)s) AS exact FROM catalog.distinct_value
            WHERE column_id = %(cid)s AND lower(value) = lower(%(v)s)
              AND (%(allowed)s::text[] IS NULL OR value = ANY(%(allowed)s))
            ORDER BY (value = %(v)s) DESC LIMIT 1""",
        params,
    ).fetchone()
    if row:
        if row["exact"]:
            return {"input": raw, "status": "exact", "value": row["value"], "suggestions": []}
        return {"input": raw, "status": "corrected", "value": row["value"], "suggestions": [],
                "message": f"Did you mean '{row['value']}'?"}
    suggestions = [r["value"] for r in conn.execute(
        """SELECT value FROM catalog.distinct_value
            WHERE column_id = %(cid)s AND similarity(value, %(v)s) >= %(floor)s
              AND (%(allowed)s::text[] IS NULL OR value = ANY(%(allowed)s))
            ORDER BY similarity(value, %(v)s) DESC, frequency DESC LIMIT %(n)s""",
        params,
    ).fetchall()]
    # A value hidden by row-level policy is reported exactly like a value that doesn't exist.
    if suggestions:
        return {"input": raw, "status": "suggestions", "value": None, "suggestions": suggestions,
                "message": f"'{raw}' not found. Closest matches: {', '.join(suggestions)}"}
    return {"input": raw, "status": "not_found", "value": None, "suggestions": [],
            "message": f"'{raw}' not found in this column"}


# ---------------------------------------------------------------- keyword search
def search(conn: Connection, user: CurrentUser, q: str, limit: int = 20) -> list[dict]:
    """Keyword + fuzzy search over dataset and column metadata, including synonyms.
    (Semantic pgvector search is added with the AI layer in Phase 4.)"""
    return conn.execute(
        """WITH q AS (SELECT lower(%(q)s) AS q),
           hits AS (
               SELECT 'dataset' AS kind, d.code AS dataset_code, d.name AS dataset_name,
                      NULL::text AS column_name, d.name AS display_name, d.description,
                      GREATEST(similarity(lower(d.name), q.q),
                               CASE WHEN strpos(lower(d.name), q.q) > 0 THEN 0.9
                                    WHEN strpos(lower(d.description), q.q) > 0 THEN 0.5 ELSE 0 END) AS score
                 FROM catalog.dataset d, q
                WHERE d.domain_id = ANY(%(domains)s)
               UNION ALL
               SELECT 'column', d.code, d.name, c.name, c.display_name, c.business_description,
                      GREATEST(similarity(lower(c.display_name), q.q),
                               similarity(lower(c.name), q.q),
                               COALESCE((SELECT max(similarity(lower(s), q.q)) FROM unnest(c.synonyms) s), 0),
                               CASE WHEN strpos(lower(c.display_name), q.q) > 0 THEN 0.85
                                    WHEN EXISTS (SELECT 1 FROM unnest(c.synonyms) s WHERE strpos(lower(s), q.q) > 0) THEN 0.8
                                    WHEN strpos(lower(c.business_description), q.q) > 0 THEN 0.45 ELSE 0 END)
                 FROM catalog.column_meta c JOIN catalog.dataset d USING (dataset_id), q
                WHERE d.domain_id = ANY(%(domains)s))
           SELECT kind, dataset_code, dataset_name, column_name, display_name, description,
                  round(score::numeric, 3)::float AS score
             FROM hits WHERE score >= 0.3
            ORDER BY score DESC, kind, dataset_code
            LIMIT %(limit)s""",
        {"q": q.strip(), "domains": list(user.domain_ids), "limit": limit},
    ).fetchall()
