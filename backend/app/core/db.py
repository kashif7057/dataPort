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

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_pool: ConnectionPool | None = None
_reader_pool: ConnectionPool | None = None   # dataport_reader: SELECT-only on warehouse, read-only


def _make_pool(url: str, name: str, max_size: int) -> ConnectionPool:
    # Fail fast with the real reason (bad host/password) instead of a 30 s pool timeout.
    try:
        psycopg.connect(url, connect_timeout=15).close()
    except psycopg.OperationalError as e:
        raise RuntimeError(f"Cannot connect for pool '{name}': {e}") from None
    pool = ConnectionPool(
        url,
        min_size=1,
        max_size=max_size,
        # connect_timeout: a connection attempt that hangs (Neon waking up, a flaky network) is abandoned
        # and retried by the pool, instead of blocking its worker thread and timing out the whole startup
        kwargs={"row_factory": dict_row, "autocommit": True, "prepare_threshold": None, "connect_timeout": 10},
        check=ConnectionPool.check_connection,
        name=name,
        open=True,
        reconnect_timeout=120,
    )
    try:
        pool.wait(timeout=60)
    except Exception:
        pool.close(timeout=2)
        raise RuntimeError(f"Pool '{name}' could not open connections within 60 s. The database answered a test "
                           "connection, so it is probably waking up or briefly unreachable: start the server "
                           "again. If it keeps happening, check the Neon dashboard (compute status, usage).") from None
    return pool


def open_pool(url: str, max_size: int = 10, reader_url: str | None = None) -> None:
    global _pool, _reader_pool
    _pool = _make_pool(url, "dataport-api", max_size)
    if reader_url:
        _reader_pool = _make_pool(reader_url, "dataport-reader", max(2, max_size // 2))


def close_pool() -> None:
    global _pool, _reader_pool
    for p in (_pool, _reader_pool):
        if p is not None:
            p.close()
    _pool = _reader_pool = None


def get_reader_conn() -> Iterator[Connection]:
    """Connection as dataport_reader. All user-driven warehouse queries run here, never on
    the owner connection: least privilege even if everything else failed."""
    if _reader_pool is None:
        raise RuntimeError("Reader pool is not open")
    with _reader_pool.connection() as conn:
        yield conn


def get_conn() -> Iterator[Connection]:
    """FastAPI dependency: one pooled connection per request (autocommit; use
    `with conn.transaction():` for multi-statement writes)."""
    if _pool is None:
        raise RuntimeError("Database pool is not open")
    with _pool.connection() as conn:
        yield conn
