"""Apply SQL migrations in order.

    python -m dbtools.migrate            # apply pending migrations
    python -m dbtools.migrate --status   # list applied / pending

Each file runs in its own transaction and is recorded in public.schema_migrations
with a checksum. Applied migrations are immutable: if a file changes after it was
applied, the runner stops and tells you to write a new migration instead.
"""
from __future__ import annotations

import argparse
import hashlib

from .config import MIGRATIONS_DIR, connect


def _checksum(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--status", action="store_true", help="show migration status and exit")
    args = parser.parse_args()

    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    with connect() as conn:
        conn.autocommit = True  # each migration gets its own real transaction below
        conn.execute(
            """CREATE TABLE IF NOT EXISTS public.schema_migrations (
                   version    TEXT PRIMARY KEY,
                   checksum   TEXT NOT NULL,
                   applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"""
        )
        applied = dict(conn.execute("SELECT version, checksum FROM public.schema_migrations").fetchall())

        pending = []
        for f in files:
            text = f.read_text(encoding="utf-8")
            version = f.stem
            if version in applied:
                if applied[version] != _checksum(text):
                    raise SystemExit(
                        f"Migration {f.name} was changed after it was applied. "
                        "Never edit an applied migration; add a new one instead."
                    )
                if args.status:
                    print(f"  applied   {f.name}")
            else:
                pending.append((f, version, text))
                if args.status:
                    print(f"  pending   {f.name}")

        if args.status:
            return
        if not pending:
            print("Database is up to date.")
            return

        for f, version, text in pending:
            print(f"Applying {f.name} ...", end=" ", flush=True)
            with conn.transaction():
                conn.execute(text)
                conn.execute(
                    "INSERT INTO public.schema_migrations (version, checksum) VALUES (%s, %s)",
                    (version, _checksum(text)),
                )
            print("ok")
        print(f"Applied {len(pending)} migration(s).")


if __name__ == "__main__":
    main()
