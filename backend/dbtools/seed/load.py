"""Load generated CSVs into the warehouse schema with COPY (fast bulk load).

    python -m dbtools.seed.load                  # loads backend/.seed_out
    python -m dbtools.seed.load --generate       # generate first, then load

Idempotent: truncates the warehouse tables and reloads them in one transaction,
so a failed load never leaves half a dataset behind.
"""
from __future__ import annotations

import argparse
import csv
import json
import time
from pathlib import Path

from ..config import SEED_OUT_DIR, connect
from .generator import TABLES, generate


def load(csv_dir: Path) -> None:
    missing = [t for t in TABLES if not (csv_dir / f"{t}.csv").exists()]
    if missing:
        raise SystemExit(f"Missing CSVs in {csv_dir}: {missing}. Run with --generate.")

    with connect() as conn:
        with conn.transaction():
            conn.execute("TRUNCATE " + ", ".join(f"warehouse.{t}" for t in TABLES) + " CASCADE")
            for table in TABLES:
                path = csv_dir / f"{table}.csv"
                with path.open(encoding="utf-8") as f:
                    header = next(csv.reader(f))
                cols = ", ".join(header)
                started = time.perf_counter()
                with conn.cursor() as cur:
                    with cur.copy(f"COPY warehouse.{table} ({cols}) FROM STDIN WITH (FORMAT csv, HEADER true)") as cp:
                        with path.open("rb") as f:
                            while chunk := f.read(1 << 20):
                                cp.write(chunk)
                    n = cur.rowcount
                print(f"  {table:<14}{n:>9,} rows  ({time.perf_counter() - started:.1f}s)")
        conn.autocommit = True
        for table in TABLES:
            conn.execute(f"ANALYZE warehouse.{table}")

    manifest = csv_dir / "manifest.json"
    if manifest.exists():
        m = json.loads(manifest.read_text())
        print(f"Loaded seed={m['seed']} as_of={m['as_of']}.")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dir", type=Path, default=SEED_OUT_DIR)
    p.add_argument("--generate", action="store_true", help="run the generator with default settings first")
    a = p.parse_args()
    if a.generate:
        print("Generating CSVs ...")
        generate(a.dir)
    print("Loading warehouse ...")
    load(a.dir)


if __name__ == "__main__":
    main()
