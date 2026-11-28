"""Shared settings for the database tooling (migrations, seeding, catalog)."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent
MIGRATIONS_DIR = BACKEND_DIR / "db" / "migrations"
CATALOG_FILE = BACKEND_DIR / "db" / "catalog" / "catalog.yaml"
SEED_OUT_DIR = BACKEND_DIR / ".seed_out"

# .env may live at the repo root or in backend/
load_dotenv(REPO_DIR / ".env")
load_dotenv(BACKEND_DIR / ".env")


def database_url(direct: bool = True) -> str:
    """Migrations, seeding and bulk loads use the DIRECT (non-pooled) connection.
    The running app uses the pooled one."""
    key = "DATABASE_URL_DIRECT" if direct else "DATABASE_URL"
    url = os.getenv(key) or (os.getenv("DATABASE_URL") if direct else None)
    if not url:
        raise SystemExit(f"{key} is not set. Copy .env.example to .env and fill it in.")
    return url


def connect(direct: bool = True):
    import psycopg  # imported lazily so pure-python parts (seed generator) run without it

    return psycopg.connect(database_url(direct), autocommit=False)
