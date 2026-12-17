"""Create (or reset) the demo users, their domain access, row-level policies and PII grants.

    python -m dbtools.seed_users

Password for all demo users comes from DEMO_USER_PASSWORD in .env.

| email                         | role     | domains           | extra                                   |
|-------------------------------|----------|-------------------|-----------------------------------------|
| analyst@dataport.local        | analyst  | finance           |                                         |
| approver@dataport.local       | approver | finance, payroll  | owns both domains: approves analysts'   |
|                               |          |                   | requests, self-approves own; vendor PII |
| admin@dataport.local          | admin    | all (metadata)    | platform admin: catalog, users, data    |
|                               |          |                   | requests. Cannot preview/extract data.  |
"""
from __future__ import annotations

import os

from argon2 import PasswordHasher

from .config import connect

USERS = [
    # email, full name, role, domains
    ("analyst@dataport.local", "Asha Nair", "analyst", ["finance"]),
    ("approver@dataport.local", "Meera Pillai", "approver", ["finance", "payroll"]),
    ("admin@dataport.local", "Arjun Iyer", "admin", ["finance", "payroll"]),
]

# user email -> dataset -> column -> SQL returning the allowed values
# user email -> (dataset, column) -> (description, SQL returning the allowed values, or None, literal values)
# The row-level policy engine is fully supported (compiler, autocomplete, admin access check); no demo
# user uses it right now. Example:
#   "someone@dataport.local": {("vendors", "state"): ("Vendors in southern states", None, ["Kerala", "Karnataka"])},
ROW_POLICIES: dict[str, dict[tuple[str, str], tuple[str, str | None, list[str] | None]]] = {}

PII_GRANTS = {
    "approver@dataport.local": ["vendors"],
}


def main() -> None:
    password = os.getenv("DEMO_USER_PASSWORD")
    if not password or len(password) < 10:
        raise SystemExit("Set DEMO_USER_PASSWORD in .env (10+ characters).")
    pw_hash = PasswordHasher().hash(password)

    with connect() as conn, conn.transaction():
        # demo users no longer in USERS (e.g. the removed South analyst) are deactivated, not deleted:
        # their requests and audit entries keep pointing at them
        gone = conn.execute(
            """UPDATE app.users SET is_active = FALSE WHERE email LIKE '%%@dataport.local' AND email <> ALL(%s)
               AND is_active RETURNING user_id, email""", ([u[0] for u in USERS],)).fetchall()
        for uid, email in gone:
            conn.execute("DELETE FROM app.row_level_policy WHERE user_id = %s", (uid,))
            print(f"  deactivated {email}")
        ids = {}
        for email, name, role, domains in USERS:
            ids[email] = conn.execute(
                """INSERT INTO app.users (email, full_name, password_hash, role) VALUES (%s, %s, %s, %s)
                   ON CONFLICT (email) DO UPDATE SET full_name = EXCLUDED.full_name,
                       password_hash = EXCLUDED.password_hash, role = EXCLUDED.role, is_active = TRUE
                   RETURNING user_id""",
                (email, name, pw_hash, role),
            ).fetchone()[0]
            conn.execute("DELETE FROM app.user_domain_access WHERE user_id = %s", (ids[email],))
            conn.execute(
                """INSERT INTO app.user_domain_access (user_id, domain_id)
                   SELECT %s, domain_id FROM catalog.domain WHERE code = ANY(%s)""",
                (ids[email], domains),
            )
            conn.execute("DELETE FROM app.row_level_policy WHERE user_id = %s", (ids[email],))
            conn.execute("DELETE FROM app.pii_entitlement WHERE user_id = %s", (ids[email],))

        for email, policies in ROW_POLICIES.items():
            for (dataset, column), (desc, values_sql, values) in policies.items():
                if values_sql:
                    values = [r[0] for r in conn.execute(values_sql).fetchall()]
                conn.execute(
                    """INSERT INTO app.row_level_policy (user_id, dataset_id, column_name, allowed_values, description)
                       SELECT %s, dataset_id, %s, %s, %s FROM catalog.dataset WHERE code = %s""",
                    (ids[email], column, values, desc, dataset),
                )

        admin_id = ids["admin@dataport.local"]     # grants are issued by the admin
        for email, datasets in PII_GRANTS.items():
            conn.execute(
                """INSERT INTO app.pii_entitlement (user_id, dataset_id, granted_by)
                   SELECT %s, dataset_id, %s FROM catalog.dataset WHERE code = ANY(%s)""",
                (ids[email], admin_id, datasets),
            )

    print(f"Demo users ready ({len(USERS)}). Log in with any of them and DEMO_USER_PASSWORD:")
    for email, _name, role, domains in USERS:
        extra = " + row-level policy (South)" if email in ROW_POLICIES else ""
        print(f"  {email:<30} {role:<9} {', '.join(domains)}{extra}")


if __name__ == "__main__":
    main()
