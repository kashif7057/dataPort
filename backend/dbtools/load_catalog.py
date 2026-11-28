"""Load catalog.yaml into the catalog schema, then profile the warehouse.

    python -m dbtools.load_catalog              # load metadata + refresh stats
    python -m dbtools.load_catalog --no-stats   # metadata only

What it does
1. Validates catalog.yaml against the real warehouse tables: every physical column must
   be described and every described column must exist. Fails loudly on drift.
2. Upserts domains, datasets, columns and joins (data types come from information_schema).
3. Writes a metadata_history row for every new or changed dataset/column (governance).
4. Calls catalog.refresh_stats(): row counts, cardinality, samples (masked for PII) and
   the distinct-value index used for filter autocomplete and validation.
"""
from __future__ import annotations

import argparse
import json

import yaml

from .config import CATALOG_FILE, connect

FLAG_COLUMNS = {"dimension": "is_dimension", "measure": "is_measure", "date": "is_date",
                "pii": "is_pii", "identifier": "is_identifier"}
CHANGED_BY = "catalog.yaml"


def _physical_columns(conn, schema: str, table: str) -> dict[str, tuple[int, str]]:
    rows = conn.execute(
        """SELECT column_name, ordinal_position, data_type
             FROM information_schema.columns
            WHERE table_schema = %s AND table_name = %s
            ORDER BY ordinal_position""",
        (schema, table),
    ).fetchall()
    return {name: (int(pos), dtype) for name, pos, dtype in rows}


def validate(conn, spec: dict) -> list[str]:
    errors = []
    domain_codes = {d["code"] for d in spec["domains"]}
    dataset_codes = {d["code"] for d in spec["datasets"]}
    for ds in spec["datasets"]:
        schema, table = ds["table"].split(".")
        physical = _physical_columns(conn, schema, table)
        if not physical:
            errors.append(f"{ds['code']}: table {ds['table']} does not exist")
            continue
        if ds["domain"] not in domain_codes:
            errors.append(f"{ds['code']}: unknown domain {ds['domain']}")
        described = [c["name"] for c in ds["columns"]]
        for col in set(physical) - set(described):
            errors.append(f"{ds['code']}: column {col} exists in {ds['table']} but is not described")
        for col in set(described) - set(physical):
            errors.append(f"{ds['code']}: column {col} is described but does not exist in {ds['table']}")
        for col in ds["columns"]:
            unknown = set(col.get("flags", [])) - set(FLAG_COLUMNS)
            if unknown:
                errors.append(f"{ds['code']}.{col['name']}: unknown flags {unknown}")
            if {"dimension", "measure"} <= set(col.get("flags", [])):
                errors.append(f"{ds['code']}.{col['name']}: cannot be both dimension and measure")
        ddc = ds.get("default_date_column")
        if ddc and "date" not in next((c.get("flags", []) for c in ds["columns"] if c["name"] == ddc), []):
            errors.append(f"{ds['code']}: default_date_column {ddc} is not flagged as date")
    for j in spec.get("joins", []):
        if j["from"] not in dataset_codes or j["to"] not in dataset_codes:
            errors.append(f"join {j['from']} -> {j['to']}: unknown dataset")
    return errors


def _history(conn, object_type: str, key: str, before: dict | None, after: dict) -> None:
    if before == after:
        return
    change = {"before": before, "after": after}
    conn.execute(
        "INSERT INTO catalog.metadata_history (object_type, object_key, change, changed_by) VALUES (%s, %s, %s, %s)",
        (object_type, key, json.dumps(change, default=str), CHANGED_BY),
    )


def load(conn, spec: dict) -> None:
    domain_ids = {}
    for d in spec["domains"]:
        row = conn.execute(
            """INSERT INTO catalog.domain (code, name, description) VALUES (%s, %s, %s)
               ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name, description = EXCLUDED.description
               RETURNING domain_id""",
            (d["code"], d["name"], d["description"]),
        ).fetchone()
        domain_ids[d["code"]] = row[0]

    dataset_ids = {}
    for ds in spec["datasets"]:
        schema, table = ds["table"].split(".")
        values = {
            "domain": ds["domain"], "name": ds["name"], "description": ds["description"],
            "table": ds["table"], "primary_key": ds["primary_key"], "source_system": ds["source_system"],
            "refresh_frequency": ds["refresh_frequency"], "owner": ds["owner"],
            "sensitivity_level": ds["sensitivity"], "default_date_column": ds.get("default_date_column"),
        }
        before_row = conn.execute(
            """SELECT d.code AS domain, ds.name, ds.description, ds.physical_schema || '.' || ds.physical_table,
                      ds.primary_key, ds.source_system, ds.refresh_frequency, ds.owner,
                      ds.sensitivity_level, ds.default_date_column
                 FROM catalog.dataset ds JOIN catalog.domain d USING (domain_id) WHERE ds.code = %s""",
            (ds["code"],),
        ).fetchone()
        before = dict(zip(values, before_row)) if before_row else None
        row = conn.execute(
            """INSERT INTO catalog.dataset (domain_id, code, name, description, physical_schema, physical_table,
                                            primary_key, source_system, refresh_frequency, owner,
                                            sensitivity_level, default_date_column)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (code) DO UPDATE SET
                   domain_id = EXCLUDED.domain_id, name = EXCLUDED.name, description = EXCLUDED.description,
                   physical_schema = EXCLUDED.physical_schema, physical_table = EXCLUDED.physical_table,
                   primary_key = EXCLUDED.primary_key, source_system = EXCLUDED.source_system,
                   refresh_frequency = EXCLUDED.refresh_frequency, owner = EXCLUDED.owner,
                   sensitivity_level = EXCLUDED.sensitivity_level,
                   default_date_column = EXCLUDED.default_date_column
               RETURNING dataset_id""",
            (domain_ids[ds["domain"]], ds["code"], ds["name"], ds["description"], schema, table,
             ds["primary_key"], ds["source_system"], ds["refresh_frequency"], ds["owner"],
             ds["sensitivity"], ds.get("default_date_column")),
        ).fetchone()
        dataset_id = dataset_ids[ds["code"]] = row[0]
        _history(conn, "dataset", ds["code"], before, values)

        physical = _physical_columns(conn, schema, table)
        existing = {
            r[0]: list(r[1:]) for r in conn.execute(
                """SELECT name, display_name, business_description, is_dimension, is_measure, is_date,
                          is_pii, is_identifier, format_regex, unit, synonyms
                     FROM catalog.column_meta WHERE dataset_id = %s""",
                (dataset_id,),
            ).fetchall()
        }
        for col in ds["columns"]:
            flags = set(col.get("flags", []))
            ordinal, dtype = physical[col["name"]]
            fields = [col["display"], col["description"],
                      *[f in flags for f in FLAG_COLUMNS],
                      col.get("format"), col.get("unit"), list(col.get("synonyms", []))]
            conn.execute(
                """INSERT INTO catalog.column_meta (dataset_id, name, display_name, business_description, data_type,
                                                   ordinal, is_dimension, is_measure, is_date, is_pii,
                                                   is_identifier, format_regex, unit, synonyms)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (dataset_id, name) DO UPDATE SET
                       display_name = EXCLUDED.display_name,
                       business_description = EXCLUDED.business_description,
                       data_type = EXCLUDED.data_type, ordinal = EXCLUDED.ordinal,
                       is_dimension = EXCLUDED.is_dimension, is_measure = EXCLUDED.is_measure,
                       is_date = EXCLUDED.is_date, is_pii = EXCLUDED.is_pii,
                       is_identifier = EXCLUDED.is_identifier, format_regex = EXCLUDED.format_regex,
                       unit = EXCLUDED.unit, synonyms = EXCLUDED.synonyms""",
                (dataset_id, col["name"], fields[0], fields[1], dtype, ordinal, *fields[2:]),
            )
            _history(conn, "column", f"{ds['code']}.{col['name']}", existing.get(col["name"]), fields)

    for j in spec.get("joins", []):
        conn.execute(
            """INSERT INTO catalog.join_definition (from_dataset_id, to_dataset_id, from_column, to_column,
                                                   cardinality, description)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (from_dataset_id, to_dataset_id, from_column) DO UPDATE SET
                   to_column = EXCLUDED.to_column, cardinality = EXCLUDED.cardinality,
                   description = EXCLUDED.description""",
            (dataset_ids[j["from"]], dataset_ids[j["to"]], j["from_column"], j["to_column"],
             j["cardinality"], j["description"]),
        )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--file", default=str(CATALOG_FILE))
    p.add_argument("--no-stats", action="store_true", help="skip catalog.refresh_stats()")
    a = p.parse_args()

    with open(a.file, encoding="utf-8") as f:
        spec = yaml.safe_load(f)

    with connect() as conn:
        errors = validate(conn, spec)
        if errors:
            raise SystemExit("catalog.yaml does not match the warehouse:\n  " + "\n  ".join(errors))
        with conn.transaction():
            load(conn, spec)
        n_cols = sum(len(d["columns"]) for d in spec["datasets"])
        print(f"Catalog loaded: {len(spec['domains'])} domains, {len(spec['datasets'])} datasets, "
              f"{n_cols} columns, {len(spec.get('joins', []))} joins.")
        if not a.no_stats:
            print("Profiling warehouse (row counts, samples, distinct values) ...")
            with conn.transaction():
                rows = conn.execute("SELECT * FROM catalog.refresh_stats()").fetchall()
            print(f"  {'dataset':<14}{'rows':>10}{'columns':>9}{'distinct values':>17}")
            for code, n_rows, n_profiled, n_dv in rows:
                print(f"  {code:<14}{n_rows:>10,}{n_profiled:>9}{n_dv:>17,}")


if __name__ == "__main__":
    main()
