"""Write to the append-only, hash-chained audit log (app.audit_log)."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb


def record(conn: Connection, action: str, *, actor_id: UUID | None = None, actor_email: str | None = None,
           request_id: UUID | None = None, details: dict[str, Any] | None = None) -> None:
    conn.execute(
        """INSERT INTO app.audit_log (actor_id, actor_email, action, request_id, details)
           VALUES (%s, %s, %s, %s, %s)""",
        (actor_id, actor_email, action, request_id, Jsonb(details or {})),
    )
