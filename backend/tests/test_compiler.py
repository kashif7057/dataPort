"""Compiler tests: correctness, policy enforcement and injection resistance (no database)."""
from datetime import date

from dataclasses import replace

import pytest
from pydantic import ValidationError

from app.query.compiler import SpecError, compile_spec, resolve_time_window
from app.query.spec import QuerySpec, TimeRange

from .conftest import TODAY


def compile_(snapshot, policy, **spec):
    return compile_spec(QuerySpec(**spec), snapshot, policy, today=TODAY)


def issues(excinfo) -> str:
    return " | ".join(f"{i.field}: {i.message}" for i in excinfo.value.issues)


# ---------------------------------------------------------------- happy path
def test_basic_extract(snapshot, analyst):
    q = compile_(snapshot, analyst, dataset="invoices",
                 select=["invoice_number", "vendors.vendor_name", "total_amount", "status"],
                 joins=["vendors"],
                 filters=[{"column": "status", "op": "in", "values": ["overdue", "disputed"]},
                          {"column": "total_amount", "op": "gte", "values": ["5 lakh"]}],
                 time_range={"preset": "current_fy"})
    assert 'FROM "warehouse"."invoices" AS t0' in q.sql
    assert 'LEFT JOIN "warehouse"."vendors" AS t1 ON t1."vendor_id" = t0."vendor_id"' in q.sql
    assert 't0."status" = ANY(%(p1)s)' in q.sql
    assert q.params["p1"] == ["overdue", "disputed"]
    assert str(q.params["p2"]) == "500000"                     # "5 lakh" parsed and bound, not inlined
    assert q.params["p3"] == date(2026, 4, 1) and q.params["p4"] == date(2027, 4, 1)
    assert q.sql.rstrip().endswith("LIMIT 100000")
    assert 'ORDER BY t0."invoice_id"' in q.sql
    assert [c.header for c in q.columns] == ["Invoice Number", "Vendor Name", "Invoice Total", "Payment Status"]
    assert q.tables == ["warehouse.invoices", "warehouse.vendors"]
    assert q.approval_reasons == []


def test_default_date_column_used(snapshot, analyst):
    q = compile_(snapshot, analyst, dataset="payments", select=["payment_id"], time_range={"preset": "prev_month"})
    assert 't0."payment_date" >= %(p1)s' in q.sql
    assert q.time_window == (date(2026, 10, 1), date(2026, 10, 31))


def test_values_never_appear_in_sql(snapshot, analyst):
    q = compile_(snapshot, analyst, dataset="vendors", select=["vendor_name"],
                 filters=[{"column": "city", "op": "eq", "values": ["Kochi"]},
                          {"column": "vendor_name", "op": "contains", "values": ["Malabar"]}])
    assert "Kochi" not in q.sql and "Malabar" not in q.sql
    assert q.params["p2"] == "%Malabar%"


# ---------------------------------------------------------------- injection resistance
@pytest.mark.parametrize("payload", [
    "x'; DROP TABLE warehouse.invoices; --",
    "' OR '1'='1",
    "Kerala\"; DELETE FROM app.users; --",
])
def test_injection_in_values_is_just_data(snapshot, analyst, payload):
    q = compile_(snapshot, analyst, dataset="vendors", select=["vendor_name"],
                 filters=[{"column": "state", "op": "eq", "values": [payload]}])
    assert payload not in q.sql and q.params["p1"] == payload
    assert "DROP" not in q.sql and "DELETE" not in q.sql


@pytest.mark.parametrize("ref", ['vendor_name" FROM app.users --', "vendor_name; DROP TABLE x", "pg_sleep(10)"])
def test_injection_in_identifiers_rejected(snapshot, analyst, ref):
    with pytest.raises(SpecError, match="not a column|unknown dataset"):
        compile_(snapshot, analyst, dataset="vendors", select=[ref])


def test_raw_sql_key_rejected():
    with pytest.raises(ValidationError):
        QuerySpec(dataset="invoices", select=["invoice_id"], sql="SELECT * FROM app.users")


def test_like_wildcards_escaped(snapshot, analyst):
    q = compile_(snapshot, analyst, dataset="vendors", select=["vendor_name"],
                 filters=[{"column": "vendor_name", "op": "contains", "values": ["100%_off"]}])
    assert q.params["p1"] == "%100\\%\\_off%"


# ---------------------------------------------------------------- domain scoping
def test_payroll_invisible_to_finance_analyst(snapshot, analyst):
    with pytest.raises(SpecError, match="unknown dataset 'payroll'"):
        compile_(snapshot, analyst, dataset="payroll", select=["net_pay"])


def test_cannot_join_into_other_domain(snapshot):
    """A payroll-only user may not reach Finance data through a join."""
    from app.query.compiler import UserPolicy
    payroll_only = UserPolicy(user_id="u-hr", role="analyst", domain_ids=frozenset({2}))
    with pytest.raises(SpecError, match="unknown dataset 'cost_centres'"):
        compile_(snapshot, payroll_only, dataset="employees", select=["emp_code"], joins=["cost_centres"])


def test_column_from_unjoined_dataset(snapshot, analyst):
    with pytest.raises(SpecError, match="add it to joins"):
        compile_(snapshot, analyst, dataset="invoices", select=["vendors.vendor_name"])


# ---------------------------------------------------------------- joins
def test_one_to_many_join_blocked(snapshot, analyst):
    with pytest.raises(SpecError, match="only many-to-one"):
        compile_(snapshot, analyst, dataset="vendors", select=["vendor_name"], joins=["invoices"])


def test_undefined_join_blocked(snapshot, analyst):
    with pytest.raises(SpecError, match="no defined join"):
        compile_(snapshot, analyst, dataset="invoices", select=["invoice_id"], joins=["gl_entries"])


# ---------------------------------------------------------------- PII
def test_pii_masked_for_analyst(snapshot, analyst):
    q = compile_(snapshot, analyst, dataset="vendors", select=["vendor_name", "contact_phone"])
    assert "hmac(t0.\"contact_phone\"::text, current_setting('dataport.pii_key'), 'sha256')" in q.sql
    assert q.columns[1].masked and q.columns[1].header == "Contact Phone (masked)"
    assert q.approval_reasons == []


def test_pii_unmasked_for_entitled_owner_without_approval(snapshot, admin):
    q = compile_(snapshot, admin, dataset="vendors", select=["vendor_name", "contact_phone"])
    assert "hmac" not in q.sql and not q.columns[1].masked
    assert q.approval_reasons == [] and q.self_approved


def test_analyst_unmask_request_needs_approval_until_approved(snapshot, analyst):
    spec = dict(dataset="vendors", select=["vendor_name", "contact_phone"], unmask=["contact_phone"])
    q = compile_(snapshot, analyst, **spec)
    assert q.columns[1].masked and "hmac" in q.sql                  # still masked in preview
    assert any("Asks for unmasked personal data: Contact Phone" in r for r in q.approval_reasons)
    approved = compile_(snapshot, replace(analyst, unmask_approved=True), **spec)
    assert not approved.columns[1].masked and "hmac" not in approved.sql


def test_unmask_must_be_selected_pii(snapshot, analyst):
    with pytest.raises(SpecError) as e:
        compile_(snapshot, analyst, dataset="vendors", select=["vendor_name"], unmask=["contact_phone", "vendor_name"])
    assert "must also be selected" in issues(e)
    with pytest.raises(SpecError) as e:
        compile_(snapshot, analyst, dataset="vendors", select=["vendor_name"], unmask=["vendor_name"])
    assert "not personal data" in issues(e)


def test_pii_filter_and_sort_blocked_without_entitlement(snapshot, analyst):
    with pytest.raises(SpecError) as e:
        compile_(snapshot, analyst, dataset="vendors", select=["vendor_name"],
                 filters=[{"column": "contact_phone", "op": "eq", "values": ["+91 9876543210"]}],
                 sort=[{"column": "bank_account_no"}])
    assert "filtering on personal data" in issues(e) and "sorting on personal data" in issues(e)


def test_restricted_dataset_needs_approval_unless_owner(snapshot, admin):
    as_analyst = replace(admin, role="analyst", pii_datasets=frozenset())
    q = compile_(snapshot, as_analyst, dataset="payroll", select=["pay_month", "net_pay"])
    assert any("restricted" in r for r in q.approval_reasons)
    assert compile_(snapshot, admin, dataset="payroll", select=["pay_month", "net_pay"]).approval_reasons == []


# ---------------------------------------------------------------- row-level policy
def test_row_policy_injected_on_base_and_joined(snapshot, south_analyst):
    q = compile_(snapshot, south_analyst, dataset="invoices", select=["invoice_number"], joins=["vendors"])
    assert 't0."cost_centre_id"::text = ANY(' in q.sql
    assert 't1."state"::text = ANY(' in q.sql
    assert ["Kerala", "Karnataka", "Tamil Nadu", "Telangana"] in q.params.values()


def test_row_policy_cannot_be_bypassed_by_spec(snapshot, south_analyst):
    """Even asking explicitly for Maharashtra keeps the policy predicate (result: zero rows)."""
    q = compile_(snapshot, south_analyst, dataset="vendors", select=["vendor_name"],
                 filters=[{"column": "state", "op": "eq", "values": ["Maharashtra"]}])
    assert 't0."state" = %(p1)s' in q.sql and 't0."state"::text = ANY(%(p2)s)' in q.sql


# ---------------------------------------------------------------- validation messages
def test_all_errors_reported_together(snapshot, analyst):
    with pytest.raises(SpecError) as e:
        compile_(snapshot, analyst, dataset="invoices", select=["invoice_number", "nope"],
                 filters=[{"column": "status", "op": "gte", "values": ["paid"]},
                          {"column": "total_amount", "op": "eq", "values": ["lots"]},
                          {"column": "invoice_number", "op": "contains", "values": ["INV"]}],
                 time_range={"column": "status", "preset": "last_7d"})
    msg = issues(e)
    assert "'nope' is not a column" in msg
    assert "'gte' needs a number or date column" in msg
    assert "is not a number" in msg
    assert "is not a date column" in msg
    assert len(e.value.issues) == 4                       # contains on text column is fine


def test_operator_arity_checked():
    with pytest.raises(ValidationError, match="takes 2 value"):
        QuerySpec(dataset="invoices", select=["invoice_id"],
                  filters=[{"column": "total_amount", "op": "between", "values": [1]}])


def test_row_cap_clamped_by_role(snapshot, analyst):
    q = compile_(snapshot, analyst, dataset="invoices", select=["invoice_id"], row_cap=900_000)
    assert q.row_cap == 100_000 and q.warnings


def test_duplicate_headers_disambiguated(snapshot, analyst):
    q = compile_(snapshot, analyst, dataset="invoices", select=["fiscal_year", "vendor_id", "vendors.is_active",
                                                                "cost_centres.is_active"],
                 joins=["vendors", "cost_centres"])
    assert [c.header for c in q.columns][2:] == ["Active", "Active (Cost Centres)"]


# ---------------------------------------------------------------- time windows
@pytest.mark.parametrize("preset,expected", [
    ("last_7d", (date(2026, 11, 22), date(2026, 11, 28))),
    ("current_month", (date(2026, 11, 1), date(2026, 11, 30))),
    ("prev_month", (date(2026, 10, 1), date(2026, 10, 31))),
    ("current_quarter", (date(2026, 10, 1), date(2026, 12, 31))),
    ("prev_quarter", (date(2026, 7, 1), date(2026, 9, 30))),
    ("current_fy", (date(2026, 4, 1), date(2027, 3, 31))),
    ("prev_fy", (date(2025, 4, 1), date(2026, 3, 31))),
])
def test_time_presets(preset, expected):
    assert resolve_time_window(TimeRange(preset=preset), TODAY) == expected


def test_fiscal_year_in_january():
    assert resolve_time_window(TimeRange(preset="current_fy"), date(2026, 1, 15)) == (date(2025, 4, 1), date(2026, 3, 31))


def test_spec_hash_stable():
    a = QuerySpec(dataset="invoices", select=["invoice_id"], filters=[{"column": "status", "op": "eq", "values": ["paid"]}])
    b = QuerySpec(**a.model_dump())
    assert a.spec_hash() == b.spec_hash() and len(a.spec_hash()) == 64


def test_open_ended_custom_dates_are_rejected_not_crashing(snapshot, analyst):
    """An LLM once sent end=9999-12-31 for 'more than 1 crore'; end + 1 day overflowed (OverflowError)."""
    with pytest.raises(SpecError) as e:
        compile_spec(QuerySpec(dataset="payments", select=["net_amount"],
                               time_range={"preset": "custom", "start": "2026-04-01", "end": "9999-12-31"}),
                     snapshot, analyst, today=TODAY)
    assert "outside 1990-2100" in str(e.value.issues)
