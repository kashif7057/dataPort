"""Create (or update) the read-only role the worker uses to run extracts.

    python -m dbtools.reader_role

Reads READER_DB_PASSWORD from .env. Defence in depth: even if a bad query ever got
past the SQL validator, this role can only SELECT from the warehouse schema, every
transaction is read-only, and every statement is time-limited.
"""
from __future__ import annotations

import os

from psycopg import sql

from .config import connect

ROLE = "dataport_reader"


def main() -> None:
    password = os.getenv("READER_DB_PASSWORD")
    if not password or len(password) < 16:
        raise SystemExit("Set READER_DB_PASSWORD in .env (16+ random characters; Neon rejects weak passwords).")

    with connect() as conn:
        conn.autocommit = True
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,)).fetchone()
        verb = "ALTER" if exists else "CREATE"
        conn.execute(sql.SQL(verb + " ROLE {} WITH LOGIN PASSWORD {}").format(
            sql.Identifier(ROLE), sql.Literal(password)))
        dbname = conn.info.dbname
        for stmt in [
            "REVOKE ALL ON SCHEMA catalog, app, jobs FROM {r}",
            "GRANT CONNECT ON DATABASE {db} TO {r}",
            "GRANT USAGE ON SCHEMA warehouse TO {r}",
            "GRANT SELECT ON ALL TABLES IN SCHEMA warehouse TO {r}",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA warehouse GRANT SELECT ON TABLES TO {r}",
            "ALTER ROLE {r} SET default_transaction_read_only = on",
            "ALTER ROLE {r} SET statement_timeout = '120s'",
            "ALTER ROLE {r} SET search_path = warehouse, public",   # public: pgcrypto hmac()
        ]:
            conn.execute(sql.SQL(stmt).format(r=sql.Identifier(ROLE), db=sql.Identifier(dbname)))
    print(f"Role {ROLE} is ready: SELECT-only on warehouse, read-only transactions, 120s statement timeout.")
    print("Use it in READER_DATABASE_URL (same host as DATABASE_URL_DIRECT, user dataport_reader).")


if __name__ == "__main__":
    main()
