"""Summaries: GROUP BY, totals, HAVING, window functions, and their safety rules."""
from dataclasses import replace

import pytest

from app.query.compiler import MIN_GROUP_SIZE, SpecError, compile_spec
from app.query.render import render_sql
from app.query.spec import QuerySpec

from .conftest import TODAY


def compile_(snapshot, policy, **spec):
    return compile_spec(QuerySpec(**spec), snapshot, policy, today=TODAY)


def issues(e) -> str:
    return " | ".join(f"{i.field}: {i.message}" for i in e.value.issues)


def test_revenue_by_month(snapshot, analyst):
    q = compile_(snapshot, analyst, dataset="invoices", time_range={"preset": "current_fy"},
                 group_by=[{"column": "invoice_date", "grain": "month"}],
                 measures=[{"fn": "sum", "column": "total_amount"}, {"fn": "count"}])
    assert q.is_summary and q.scan_count_sql.startswith("SELECT COUNT(1) AS n\nFROM")
    assert "date_trunc('month', t0.\"invoice_date\")::date AS \"Invoice Date (month)\"" in q.sql
    assert 'SUM(t0."total_amount") AS "Total Invoice Total"' in q.sql and 'COUNT(1) AS "Rows"' in q.sql
    assert "GROUP BY date_trunc('month'" in q.sql
    assert q.sql.split("\nORDER BY ")[-1].startswith('"Invoice Date (month)"')      # time series: oldest first
    assert "Grouped by Invoice Date (month)" in q.summary


def test_fiscal_year_grain(snapshot, analyst):
    q = compile_(snapshot, analyst, dataset="invoices", group_by=[{"column": "invoice_date", "grain": "fy"}],
                 measures=[{"fn": "sum", "column": "total_amount"}])
    assert "'FY' || (EXTRACT(YEAR FROM t0.\"invoice_date\")::int - CASE WHEN EXTRACT(MONTH" in q.sql


def test_top_3_vendors_per_state_uses_one_generated_derived_table(snapshot, analyst):
    q = compile_(snapshot, analyst, dataset="invoices", joins=["vendors"],
                 group_by=[{"column": "vendors.state"}, {"column": "vendors.vendor_name"}],
                 measures=[{"fn": "sum", "column": "total_amount", "name": "spend"}],
                 windows=[{"fn": "rank", "measure": "spend", "partition_by": ["vendors.state"], "top": 3}])
    assert "RANK() OVER (PARTITION BY t1.\"state\" ORDER BY SUM(t0.\"total_amount\") DESC)" in q.sql
    assert "\n) AS q\nWHERE q.\"Rank by Total Invoice Total within State\" <= %(" in q.sql
    assert q.sql.count("SELECT") == 2 and q.sql.rstrip().endswith("LIMIT 100000")
    rendered = render_sql(q.sql, q.params)
    assert "<= 3" in rendered


def test_windows_over_time(snapshot, analyst):
    q = compile_(snapshot, analyst, dataset="payments", group_by=[{"column": "payment_date", "grain": "month"}],
                 measures=[{"fn": "sum", "column": "net_amount", "name": "paid"}],
                 windows=[{"fn": "running_total", "measure": "paid"}, {"fn": "pct_change_vs_previous", "measure": "paid"},
                          {"fn": "share_of_total", "measure": "paid"}, {"fn": "moving_avg_3", "measure": "paid"}])
    assert "SUM(SUM(t0.\"net_amount\")) OVER (ORDER BY date_trunc('month', t0.\"payment_date\")::date ROWS BETWEEN UNBOUNDED" in q.sql
    assert "LAG(SUM(t0.\"net_amount\")) OVER (ORDER BY" in q.sql and "NULLIF(" in q.sql
    assert "/ NULLIF(SUM(SUM(t0.\"net_amount\")) OVER (), 0)" in q.sql


def test_time_windows_need_a_date_key(snapshot, analyst):
    with pytest.raises(SpecError) as e:
        compile_(snapshot, analyst, dataset="invoices", group_by=[{"column": "status"}],
                 measures=[{"fn": "sum", "column": "total_amount"}],
                 windows=[{"fn": "running_total", "measure": "sum_total_amount"}])
    assert "need a date in group_by" in issues(e)


def test_having_on_totals_parses_lakh(snapshot, analyst):
    q = compile_(snapshot, analyst, dataset="invoices", joins=["vendors"], group_by=[{"column": "vendors.vendor_name"}],
                 measures=[{"fn": "sum", "column": "total_amount", "name": "spend"}],
                 measure_filters=[{"measure": "spend", "op": "gte", "values": ["10 lakh"]}])
    assert "\nHAVING SUM(t0.\"total_amount\") >= %(" in q.sql
    assert 1000000 in [int(v) for v in q.params.values() if isinstance(v, (int, float)) or hasattr(v, "is_finite")]


def test_no_grouping_or_totals_over_hidden_pii(snapshot, analyst):
    with pytest.raises(SpecError) as e:
        compile_(snapshot, analyst, dataset="vendors", group_by=[{"column": "contact_phone"}], measures=[{"fn": "count"}])
    assert "grouping by personal data" in issues(e)
    with pytest.raises(SpecError) as e:
        compile_(snapshot, analyst, dataset="vendors", measures=[{"fn": "count_distinct", "column": "contact_phone"}])
    assert "totals over personal data" in issues(e)


def test_restricted_data_hides_small_groups(snapshot, admin):
    q = compile_(snapshot, admin, dataset="payroll", joins=["employees"], group_by=[{"column": "employees.department"}],
                 measures=[{"fn": "avg", "column": "net_pay"}])
    assert "\nHAVING COUNT(1) >= %(" in q.sql and MIN_GROUP_SIZE in q.params.values()
    assert any("fewer than 5 rows are hidden" in s for s in q.summary)
    assert q.approval_reasons == [] and q.self_approved                    # owner: no approval step


def test_analyst_summary_of_restricted_data_still_needs_approval(snapshot, admin):
    as_analyst = replace(admin, role="analyst", pii_datasets=frozenset())
    q = compile_(snapshot, as_analyst, dataset="payroll", group_by=[{"column": "pay_month", "grain": "month"}],
                 measures=[{"fn": "sum", "column": "net_pay"}])
    assert any("restricted" in r for r in q.approval_reasons)


def test_shape_rules():
    with pytest.raises(ValueError):
        QuerySpec(dataset="invoices", select=["status"], measures=[{"fn": "count"}])   # mixed shapes
    with pytest.raises(ValueError):
        QuerySpec(dataset="invoices", group_by=[{"column": "status"}])                 # no measure
    with pytest.raises(ValueError):
        QuerySpec(dataset="invoices", select=["status"], windows=[{"fn": "rank", "measure": "x"}])
    with pytest.raises(ValueError):
        QuerySpec(dataset="invoices", measures=[{"fn": "sum"}])                        # sum needs a column
    with pytest.raises(ValueError):
        QuerySpec(dataset="invoices", measures=[{"fn": "count"}], windows=[{"fn": "running_total", "measure": "row_count", "top": 3}])


def test_sort_by_measure_name_and_unknown(snapshot, analyst):
    q = compile_(snapshot, analyst, dataset="invoices", group_by=[{"column": "category"}],
                 measures=[{"fn": "sum", "column": "total_amount", "name": "spend"}],
                 sort=[{"column": "spend", "direction": "desc"}])
    assert q.sql.split("\nORDER BY ")[-1].startswith('"Total Invoice Total" DESC')
    with pytest.raises(SpecError) as e:
        compile_(snapshot, analyst, dataset="invoices", group_by=[{"column": "category"}],
                 measures=[{"fn": "count"}], sort=[{"column": "total_amount"}])
    assert "sort by a group_by column" in issues(e)


def test_percent_in_headers_is_escaped_for_psycopg(snapshot, analyst):
    """'% share of …' must not be read as a placeholder when executed with bound parameters."""
    q = compile_(snapshot, analyst, dataset="invoices", group_by=[{"column": "category"}],
                 measures=[{"fn": "sum", "column": "total_amount", "name": "spend"}],
                 windows=[{"fn": "share_of_total", "measure": "spend"}],
                 filters=[{"column": "description", "op": "contains", "values": ["50%% off"]}])
    assert '"%% share of Total Invoice Total"' in q.sql
    shown = render_sql(q.sql, q.params)
    assert '"% share of Total Invoice Total"' in shown and '"%% share' not in shown
    assert "ILIKE '%50" in shown                     # values are inlined untouched


def test_min_max_on_restricted_numbers_only_for_the_owner(snapshot, admin):
    spec = dict(dataset="payroll", joins=["employees"], group_by=[{"column": "employees.department"}],
                measures=[{"fn": "max", "column": "net_pay"}])
    as_analyst = replace(admin, role="analyst", pii_datasets=frozenset())
    with pytest.raises(SpecError) as e:
        compile_(snapshot, as_analyst, **spec)
    assert "reveal one person's value" in issues(e)
    assert compile_(snapshot, admin, **spec).self_approved                 # the domain owner may
    compile_(snapshot, as_analyst, dataset="payroll", group_by=[{"column": "pay_month", "grain": "month"}],
             measures=[{"fn": "max", "column": "pay_month"}, {"fn": "avg", "column": "net_pay"}])   # dates, averages: fine
