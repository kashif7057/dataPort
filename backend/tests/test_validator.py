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
    # summaries: GROUP BY, HAVING, windows, fiscal-year buckets, and the generated top-N derived table
    dict(dataset="invoices", joins=["vendors"], time_range={"preset": "current_fy"},
         group_by=[{"column": "vendors.state"}, {"column": "vendors.vendor_name"}],
         measures=[{"fn": "sum", "column": "total_amount", "name": "spend"}, {"fn": "count"}],
         measure_filters=[{"measure": "spend", "op": "gte", "values": ["1 lakh"]}],
         windows=[{"fn": "rank", "measure": "spend", "partition_by": ["vendors.state"], "top": 3},
                  {"fn": "share_of_total", "measure": "spend", "partition_by": ["vendors.state"]}]),
    dict(dataset="invoices", group_by=[{"column": "invoice_date", "grain": "month"}, {"column": "invoice_date", "grain": "fy"}],
         measures=[{"fn": "sum", "column": "total_amount", "name": "rev"}, {"fn": "avg", "column": "total_amount"},
                   {"fn": "count_distinct", "column": "vendor_id"}, {"fn": "max", "column": "invoice_date"}],
         windows=[{"fn": "running_total", "measure": "rev"}, {"fn": "change_vs_previous", "measure": "rev"},
                  {"fn": "pct_change_vs_previous", "measure": "rev"}, {"fn": "moving_avg_3", "measure": "rev"},
                  {"fn": "dense_rank", "measure": "rev"}, {"fn": "row_number", "measure": "rev"}]),
]


@pytest.mark.parametrize("spec", SPECS)
def test_compiler_output_is_accepted(snapshot, analyst, south_analyst, spec):
    for policy in (analyst, south_analyst):
        q = compile_spec(QuerySpec(**spec), snapshot, policy, today=TODAY)
        validate_sql(render_sql(q.sql, q.params), set(q.tables), q.row_cap)


@pytest.mark.parametrize("sql,reason", [
    ("SELECT t0.invoice_id FROM warehouse.invoices AS t0 LIMIT 10; DELETE FROM warehouse.invoices", "one statement"),
    ("SELECT q.a FROM (SELECT t0.invoice_id AS a FROM warehouse.invoices AS t0) AS q "
     "JOIN warehouse.vendors AS v ON TRUE LIMIT 5", "single derived table"),
    ("SELECT q.a FROM (SELECT t0.invoice_id AS a FROM warehouse.invoices AS t0 "
     "WHERE t0.vendor_id IN (SELECT 1)) AS q LIMIT 5", "subqueries"),
    ("SELECT q.a FROM (SELECT t0.email AS a FROM app.users AS t0) AS q LIMIT 5", "not allowed"),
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
