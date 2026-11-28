"""User lookups and domain access."""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from psycopg import Connection


@dataclass(frozen=True)
class CurrentUser:
    user_id: UUID
    email: str
    full_name: str
    role: str
    domain_ids: frozenset[int]          # domains this user may see

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def get_user_by_email(conn: Connection, email: str) -> dict | None:
    return conn.execute(
        "SELECT user_id, email, full_name, password_hash, role, is_active FROM app.users WHERE lower(email) = lower(%s)",
        (email,),
    ).fetchone()


def load_current_user(conn: Connection, user_id: UUID | str) -> CurrentUser | None:
    """Loaded on every request, so deactivating a user or removing a domain grant takes
    effect immediately even while their token is still valid."""
    row = conn.execute(
        """SELECT u.user_id, u.email, u.full_name, u.role,
                  CASE WHEN u.role = 'admin'
                       THEN (SELECT array_agg(domain_id) FROM catalog.domain)
                       ELSE (SELECT array_agg(domain_id) FROM app.user_domain_access a WHERE a.user_id = u.user_id)
                  END AS domain_ids
             FROM app.users u
            WHERE u.user_id = %s AND u.is_active""",
        (user_id,),
    ).fetchone()
    if not row:
        return None
    return CurrentUser(
        user_id=row["user_id"], email=row["email"], full_name=row["full_name"], role=row["role"],
        domain_ids=frozenset(row["domain_ids"] or []),
    )


def update_password_hash(conn: Connection, user_id: UUID, password_hash: str) -> None:
    conn.execute("UPDATE app.users SET password_hash = %s WHERE user_id = %s", (password_hash, user_id))


def user_domains(conn: Connection, user: CurrentUser) -> list[dict]:
    return conn.execute(
        """SELECT code, name FROM catalog.domain WHERE domain_id = ANY(%s) ORDER BY domain_id""",
        (list(user.domain_ids),),
    ).fetchall()
