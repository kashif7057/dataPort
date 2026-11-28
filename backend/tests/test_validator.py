"""sqlglot validator: accepts everything the compiler produces, rejects everything else."""
import pytest

pytest.importorskip("sqlglot")

from app.query.compiler import compile_spec  # noqa: E402
from app.query.render import render_sql  # noqa: E402
from app.query.spec import QuerySpec  # noqa: E402
from app.query.validator import SqlRejected, validate_sql  # noqa: E402

from .conftest import TODAY  # noqa: E402

ALLOWED = {"warehouse.invoices", "warehouse.vendors", "warehouse.cost_centres"}

SPECS = [
    dict(dataset="invoices", joins=["vendors", "cost_centres"],
         select=["invoice_number", "vendors.vendor_name", "cost_centres.region", "total_amount", "status"],
         filters=[{"column": "status", "op": "in", "values": ["overdue", "disputed"]},
                  {"column": "total_amount", "op": "between", "values": ["1 lakh", "10 lakh"]},
                  {"column": "po_number", "op": "is_null"},
                  {"column": "vendors.vendor_name", "op": "contains", "values": ["it's 100%"]},
                  {"column": "status", "op": "neq", "values": ["paid"]},
                  {"column": "vendors.city", "op": "not_in", "values": ["Kochi"]}],
         time_range={"preset": "current_fy"}, sort=[{"column": "total_amount", "direction": "desc"}]),
    dict(dataset="vendors", select=["vendor_name", "contact_phone", "bank_account_no"],
         filters=[{"column": "msme_registered", "op": "eq", "values": ["yes"]}]),
]


@pytest.mark.parametrize("spec", SPECS)
def test_compiler_output_is_accepted(snapshot, analyst, south_analyst, spec):
    for policy in (analyst, south_analyst):
        q = compile_spec(QuerySpec(**spec), snapshot, policy, today=TODAY)
        validate_sql(render_sql(q.sql, q.params), set(q.tables), q.row_cap)


@pytest.mark.parametrize("sql,reason", [
    ("SELECT t0.invoice_id FROM warehouse.invoices AS t0 LIMIT 10; DELETE FROM warehouse.invoices", "one statement"),
    ("DELETE FROM warehouse.invoices", "only SELECT"),
    ("UPDATE warehouse.invoices SET status = 'paid'", "only SELECT"),
    ("DROP TABLE warehouse.invoices", "SELECT"),
    ("SELECT email, password_hash FROM app.users LIMIT 10", "not allowed"),
    ("SELECT t0.invoice_id FROM warehouse.invoices AS t0", "no LIMIT"),
    ("SELECT t0.invoice_id FROM warehouse.invoices AS t0 LIMIT 5000000", "exceeds"),
    ("SELECT pg_sleep(30) FROM warehouse.invoices LIMIT 1", "function not allowed"),
    ("SELECT pg_read_file('/etc/passwd') FROM warehouse.invoices LIMIT 1", "function not allowed"),
    ("SELECT current_setting('server_version') FROM warehouse.invoices LIMIT 1", "current_setting"),
    ("SELECT * FROM warehouse.invoices LIMIT 1", "Star"),
    ("SELECT t0.invoice_id FROM warehouse.invoices AS t0 WHERE t0.vendor_id IN "
     "(SELECT user_id FROM app.users) LIMIT 1", "subqueries"),
    ("SELECT t0.invoice_id FROM warehouse.invoices AS t0 UNION SELECT 1 LIMIT 1", "SELECT"),
    ("WITH x AS (SELECT 1) SELECT t0.invoice_id FROM warehouse.invoices AS t0 LIMIT 1", "With"),
    ("SELECT t0.invoice_id INTO warehouse.stolen FROM warehouse.invoices AS t0 LIMIT 1", "Into"),
])
def test_malicious_sql_rejected(sql, reason):
    with pytest.raises(SqlRejected, match=reason):
        validate_sql(sql, ALLOWED, 100_000)
