"""Postgres connection pool (synchronous psycopg 3).

Why sync: psycopg's async mode cannot run on Windows' default ProactorEventLoop, and
FastAPI runs plain `def` endpoints in a thread pool, which is plenty for this workload.

Neon notes
* Compute scales to zero when idle and drops connections; `check_connection` validates
  each connection on checkout so the first request after a pause doesn't fail.
* The pooled endpoint is PgBouncer in transaction mode, so server-side prepared
  statements are disabled (prepare_threshold=None).
"""
from __future__ import annotations

from collections.abc import Iterator

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_pool: ConnectionPool | None = None


def open_pool(url: str, max_size: int = 10) -> None:
    global _pool
    _pool = ConnectionPool(
        url,
        min_size=1,
        max_size=max_size,
        kwargs={"row_factory": dict_row, "autocommit": True, "prepare_threshold": None},
        check=ConnectionPool.check_connection,
        name="dataport-api",
        open=True,
    )
    _pool.wait(timeout=30)


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


def get_conn() -> Iterator[Connection]:
    """FastAPI dependency: one pooled connection per request (autocommit; use
    `with conn.transaction():` for multi-statement writes)."""
    if _pool is None:
        raise RuntimeError("Database pool is not open")
    with _pool.connection() as conn:
        yield conn
