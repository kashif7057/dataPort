"""Catalog context for the LLM: the slice of metadata the model needs to map business
language to datasets, columns and exact filter values.

Only what the user is allowed to see goes into the prompt: datasets outside their domains
are absent, PII columns are listed but flagged, and value lists respect row-level policy.
"""
from __future__ import annotations

from psycopg import Connection

from ..services import catalog as cat
from ..services.users import CurrentUser

MAX_LISTED_VALUES = 40       # list every allowed value for small dimensions (status, category, state...)
FULL_DETAIL_DATASETS = 4     # beyond this, other datasets get a one-line summary


def _flags(c: dict) -> str:
    out = [c["data_type"]]
    for flag in ("is_dimension", "is_measure", "is_date", "is_pii", "is_identifier"):
        if c[flag]:
            out.append(flag[3:])
    if c["unit"]:
        out.append(c["unit"])
    return ", ".join(out)


def _value_list(conn: Connection, column_id: int, allowed: list[str] | None) -> list[str]:
    rows = conn.execute(
        """SELECT value FROM catalog.distinct_value
            WHERE column_id = %(cid)s AND (%(allowed)s::text[] IS NULL OR value = ANY(%(allowed)s))
            ORDER BY frequency DESC LIMIT %(n)s""",
        {"cid": column_id, "allowed": allowed, "n": MAX_LISTED_VALUES + 1},
    ).fetchall()
    return [str(r["value"]) for r in rows]


def rank_datasets(conn: Connection, user: CurrentUser, message: str, pinned: list[str]) -> list[dict]:
    """Datasets ordered by relevance to the message (keyword + trigram search over names,
    descriptions, columns and synonyms). Datasets already in the current spec come first."""
    datasets = cat.list_datasets(conn, user)
    scores: dict[str, float] = {}
    for hit in cat.search(conn, user, message[:200], limit=50) if len(message.strip()) >= 2 else []:
        scores[hit["dataset_code"]] = scores.get(hit["dataset_code"], 0) + float(hit["score"])
    for code in pinned:
        scores[code] = scores.get(code, 0) + 100
    return sorted(datasets, key=lambda d: -scores.get(d["code"], 0))


def build_context(conn: Connection, user: CurrentUser, message: str, pinned: list[str]) -> str:
    ranked = rank_datasets(conn, user, message, pinned)
    detailed = [d["code"] for d in ranked[:FULL_DETAIL_DATASETS]]
    # joined datasets of detailed ones must be detailed too, or the model can't use their columns
    for code in list(detailed):
        ds = cat.get_dataset(conn, user, code)
        for j in cat.get_joins(conn, user, ds["dataset_id"]):
            if j["to_dataset"] not in detailed:
                detailed.append(j["to_dataset"])

    lines: list[str] = []
    for d in ranked:
        if d["code"] not in detailed:
            lines.append(f'DATASET {d["code"]} "{d["name"]}": {d["description"]} (details omitted)')
            continue
        ds = cat.get_dataset(conn, user, d["code"])
        joins = cat.get_joins(conn, user, ds["dataset_id"])
        lines.append(f'DATASET {ds["code"]} "{ds["name"]}" [{ds["sensitivity_level"]}, {ds["row_count"] or 0} rows]: '
                     f'{ds["description"]}')
        if ds["default_date_column"]:
            lines.append(f"  default date column: {ds['default_date_column']}")
        if joins:
            lines.append("  can join: " + ", ".join(f'{j["to_dataset"]} ({j["description"]})' for j in joins))
        lines.append("  columns:")
        for c in cat.get_columns(conn, ds["dataset_id"]):
            line = f'   - {c["name"]} [{_flags(c)}] "{c["display_name"]}": {c["description"]}'
            if c["synonyms"]:
                line += f' Synonyms: {", ".join(c["synonyms"])}.'
            if c["has_value_list"] and not c["is_pii"]:
                allowed = cat.allowed_values(conn, user, ds["dataset_id"], c["name"])
                values = _value_list(conn, c["column_id"], allowed)
                if len(values) <= MAX_LISTED_VALUES:
                    line += " Allowed values: " + " | ".join(map(str, values))
                else:
                    line += f' Examples: {", ".join(map(str, values[:5]))} (many more)'
            elif c["sample_values"] and not c["is_pii"]:
                line += f' Examples: {", ".join(map(str, c["sample_values"][:3]))}'
            lines.append(line)
    return "\n".join(lines)


def value_list_for(conn: Connection, user: CurrentUser, dataset: str, column: str, limit: int = 200) -> list[str]:
    ds = cat.get_dataset(conn, user, dataset)
    if not ds:
        return []
    col = cat.get_column(conn, ds["dataset_id"], column)
    if not col or not col["has_value_list"] or col["is_pii"]:
        return []
    allowed = cat.allowed_values(conn, user, ds["dataset_id"], column)
    return [str(r["value"]) for r in conn.execute(
        """SELECT value FROM catalog.distinct_value
            WHERE column_id = %(cid)s AND (%(allowed)s::text[] IS NULL OR value = ANY(%(allowed)s))
            ORDER BY frequency DESC LIMIT %(n)s""",
        {"cid": col["column_id"], "allowed": allowed, "n": limit},
    ).fetchall()]
