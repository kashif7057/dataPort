"""One command to build the whole database from scratch (or rebuild it).

    python -m dbtools.setup_all

1. apply migrations        2. create read-only extract role
3. generate + load seed     4. load catalog + profile warehouse
5. demo users, access grants and row-level policies
Every step is idempotent, so it is safe to re-run.
"""
from __future__ import annotations

import sys
import time

from . import load_catalog, migrate, reader_role, seed_users
from .config import SEED_OUT_DIR
from .seed import load as seed_load
from .seed.generator import generate


def step(title: str) -> None:
    print(f"\n=== {title} ===")


def main() -> None:
    started = time.perf_counter()
    sys.argv = [sys.argv[0]]          # sub-commands use their default arguments

    step("1/5 Migrations")
    migrate.main()

    step("2/5 Read-only extract role")
    reader_role.main()

    step("3/5 Seed warehouse")
    counts = generate(SEED_OUT_DIR)
    print("Generated: " + ", ".join(f"{t}={n:,}" for t, n in counts.items()))
    seed_load.load(SEED_OUT_DIR)

    step("4/5 Catalog")
    load_catalog.main()

    step("5/5 Demo users")
    seed_users.main()

    print(f"\nDone in {time.perf_counter() - started:.0f}s. Database is ready.")


if __name__ == "__main__":
    main()
