"""Create (or reset) the demo users, their domain access, row-level policies and PII grants.

    python -m dbtools.seed_users

Password for all demo users comes from DEMO_USER_PASSWORD in .env.

| email                         | role     | domains           | extra                                   |
|-------------------------------|----------|-------------------|-----------------------------------------|
| analyst@dataport.local        | analyst  | finance           |                                         |
| analyst.south@dataport.local  | analyst  | finance           | row-level policy: South region only     |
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
    ("analyst.south@dataport.local", "Rahul Menon", "analyst", ["finance"]),
    ("approver@dataport.local", "Meera Pillai", "approver", ["finance", "payroll"]),
    ("admin@dataport.local", "Arjun Iyer", "admin", ["finance", "payroll"]),
]

SOUTH_STATES = ["Kerala", "Karnataka", "Tamil Nadu", "Telangana"]

# user email -> dataset -> column -> SQL returning the allowed values
ROW_POLICIES = {
    "analyst.south@dataport.local": {
        ("vendors", "state"): ("Vendors registered in southern states", None, SOUTH_STATES),
        ("invoices", "cost_centre_id"): ("Invoices booked to South cost centres",
                                         "SELECT cost_centre_id::text FROM warehouse.cost_centres WHERE region = 'South'", None),
        # found with Admin → Users → "Rows visible": payments had no policy, so the South analyst saw all of them
        ("payments", "vendor_id"): ("Payments to vendors in southern states",
                                    "SELECT vendor_id::text FROM warehouse.vendors WHERE state IN "
                                    "('Kerala', 'Karnataka', 'Tamil Nadu', 'Telangana')", None),
        ("gl_entries", "cost_centre_id"): ("GL lines of South cost centres",
                                           "SELECT cost_centre_id::text FROM warehouse.cost_centres WHERE region = 'South'", None),
    },
}

PII_GRANTS = {
    "approver@dataport.local": ["vendors"],
}


def main() -> None:
    password = os.getenv("DEMO_USER_PASSWORD")
    if not password or len(password) < 10:
        raise SystemExit("Set DEMO_USER_PASSWORD in .env (10+ characters).")
    pw_hash = PasswordHasher().hash(password)

    with connect() as conn, conn.transaction():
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
