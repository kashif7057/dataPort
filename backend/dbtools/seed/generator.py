"""Deterministic generator for the demo warehouse (Finance + Payroll).

    python -m dbtools.seed.generator                 # writes CSVs to backend/.seed_out
    python -m dbtools.seed.generator --invoices 20000 --employees 300

Pure Python, no third-party dependencies. The same --seed always produces identical
data, so the dataset is reproducible: the code is the backup.

Design notes
* All money is computed in integer paise, so every total, tax split and GL journal
  balances exactly (no float rounding drift).
* Realistic AP behaviour: payment terms, MSME vendors paid faster, late payers,
  partial payments in two instalments, disputed and overdue invoices.
* Indian context: GSTIN with a valid check digit, CGST+SGST for intra-state (Kerala)
  vs IGST for inter-state, TDS u/s 194C/194J, April-March fiscal year,
  new-regime income tax on salaries (simplified), PF and professional tax.
* Every invoice and payment is posted to a double-entry general ledger.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import string
from bisect import bisect_left
from collections import defaultdict
from datetime import date, timedelta
from itertools import accumulate
from pathlib import Path

from . import reference as ref

AS_OF = date(2026, 11, 28)          # "today" for the dataset; fixed so output is reproducible
START = date(2024, 4, 1)            # FY2024-25 start
GSTIN_CHARS = string.digits + string.ascii_uppercase


# ---------------------------------------------------------------- small helpers
def fiscal_year(d: date) -> str:
    start = d.year if d.month >= 4 else d.year - 1
    return f"FY{start}-{str(start + 1)[2:]}"


def fiscal_period(d: date) -> int:
    return (d.month - 4) % 12 + 1


def rupees(paise: int) -> str:
    sign = "-" if paise < 0 else ""
    paise = abs(paise)
    return f"{sign}{paise // 100}.{paise % 100:02d}"


def month_end(d: date) -> date:
    nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return nxt - timedelta(days=1)


def last_working_day(d: date) -> date:
    d = month_end(d)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


def gstin_check_digit(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        prod = GSTIN_CHARS.index(ch) * (1 if i % 2 == 0 else 2)
        total += prod // 36 + prod % 36
    return GSTIN_CHARS[(36 - total % 36) % 36]


class Gen:
    def __init__(self, seed: int):
        self.rng = random.Random(seed)

    # identifiers ---------------------------------------------------
    def pan(self, holder: str, name_initial: str) -> str:
        r = self.rng
        return ("".join(r.choices(string.ascii_uppercase, k=3)) + holder + name_initial.upper()
                + f"{r.randint(1, 9999):04d}" + r.choice(string.ascii_uppercase))

    def gstin(self, state_code: str, pan: str) -> str:
        first14 = f"{state_code}{pan}{self.rng.randint(1, 9)}Z"
        return first14 + gstin_check_digit(first14)

    def phone(self) -> str:
        return f"+91 {self.rng.choice('6789')}{self.rng.randint(0, 999_999_999):09d}"

    def bank_account(self) -> str:
        return str(self.rng.randint(10**10, 10**14 - 1))

    def ifsc(self) -> str:
        return f"{self.rng.choice(ref.BANK_IFSC_PREFIXES)}{self.rng.randint(0, 999_999):06d}"

    def person(self) -> tuple[str, str]:
        return self.rng.choice(ref.FIRST_NAMES), self.rng.choice(ref.LAST_NAMES)

    def date_between(self, a: date, b: date) -> date:
        return a + timedelta(days=self.rng.randint(0, max((b - a).days, 0)))


# ---------------------------------------------------------------- cost centres
def build_cost_centres() -> list[dict]:
    rows, i = [], 1
    for dept in ref.DEPARTMENTS:
        for region, rc, _state in ref.REGIONS:
            rows.append({
                "cost_centre_id": i,
                "code": f"CC-{ref.DEPT_CODES[dept]}-{rc}",
                "name": f"{dept} - {region}",
                "department": dept,
                "region": region,
                "is_active": True,
            })
            i += 1
    return rows


def cost_centre_lookup(ccs: list[dict]) -> dict[tuple[str, str], int]:
    return {(c["department"], c["region"]): c["cost_centre_id"] for c in ccs}


def state_region(state_code: str) -> str:
    if state_code in ("32", "29", "33", "36"):
        return "South"
    if state_code in ("27", "24"):
        return "West"
    return "North"


# ---------------------------------------------------------------- vendors
def build_vendors(g: Gen, n: int) -> list[dict]:
    r = g.rng
    cats = list(ref.VENDOR_CATEGORY_WEIGHTS)
    states = ref.STATES
    used_names: set[str] = set()
    vendors = []
    for vid in range(1, n + 1):
        cat = r.choices(cats, weights=[ref.VENDOR_CATEGORY_WEIGHTS[c] for c in cats])[0]
        state, scode, cities, _w = r.choices(states, weights=[s[3] for s in states])[0]
        city = r.choice(cities)
        suffixes = ref.VENDOR_CATEGORIES[cat][0]
        name = f"{r.choice(ref.VENDOR_NAME_PREFIXES)} {r.choice(suffixes)}"
        if name in used_names:
            name = f"{name} {city}"
        while name in used_names:
            name = f"{r.choice(ref.VENDOR_NAME_PREFIXES)} {name}"
        used_names.add(name)
        if not name.endswith("LLP"):
            name += " Pvt Ltd"

        pan = g.pan("C" if not name.endswith("LLP") else "F", name[0])
        msme = r.random() < 0.35
        terms = r.choices([15, 30, 45, 60, 90], weights=[10, 40, 25, 20, 5])[0]
        if msme:
            terms = min(terms, 45)   # MSMED Act: MSME suppliers must be paid within 45 days
        first, last = g.person()
        onboarded = (g.date_between(date(2018, 1, 1), date(2024, 3, 31)) if r.random() < 0.8
                     else g.date_between(START, date(2026, 6, 30)))
        vendors.append({
            "vendor_id": vid,
            "vendor_code": f"V{vid:05d}",
            "vendor_name": name,
            "category": cat,
            "gstin": g.gstin(scode, pan),
            "pan": pan,
            "state": state,
            "state_code": scode,
            "city": city,
            "contact_name": f"{first} {last}",
            "contact_email": f"{first.lower()}.{last.lower()}@{name.split()[0].lower()}{vid}.co.in",
            "contact_phone": g.phone(),
            "bank_account_no": g.bank_account(),
            "ifsc": g.ifsc(),
            "payment_terms_days": terms,
            "msme_registered": msme,
            "onboarded_on": onboarded,
            "is_active": r.random() < 0.92,
            # generator-only attributes (not written to CSV)
            "_activity": r.paretovariate(1.3),
            "_late_bias": r.gauss(4, 6),         # some vendors' invoices are habitually paid late
            "_inv_style": r.choice(["INV", "TI", "BILL", "".join(w[0] for w in name.split()[:2])]),
        })
    return vendors


# ---------------------------------------------------------------- invoices, payments, GL
def invoice_dates(g: Gen, n: int) -> list[date]:
    days, weights = [], []
    d = START
    while d <= AS_OF:
        w = 1.0 if d.weekday() < 5 else 0.15
        if (month_end(d) - d).days < 3:
            w *= 1.8          # month-end rush
        if d.month == 3:
            w *= 1.4          # fiscal year-end
        days.append(d)
        weights.append(w)
        d += timedelta(days=1)
    return sorted(g.rng.choices(days, weights=weights, k=n))


def build_ap(g: Gen, vendors: list[dict], ccs: list[dict], n_invoices: int):
    r = g.rng
    cc_of = cost_centre_lookup(ccs)
    vendor_cum = list(accumulate(v["_activity"] for v in vendors))
    invoices, payments, journals = [], [], []
    inv_counter: dict[tuple[int, str], int] = defaultdict(int)
    po_counter: dict[str, int] = defaultdict(int)
    payment_id = 0

    def pick_vendor(d: date) -> dict:
        for _ in range(10):
            v = vendors[bisect_left(vendor_cum, r.random() * vendor_cum[-1])]
            if v["onboarded_on"] <= d:
                return v
        return v

    for inv_id, inv_date in enumerate(invoice_dates(g, n_invoices), start=1):
        v = pick_vendor(inv_date)
        cat = v["category"]
        _suf, gst_rate, tds_sec, tds_rate, mu, sd, (exp_code, _exp_name) = ref.VENDOR_CATEGORIES[cat]
        fy = fiscal_year(inv_date)

        region = state_region(v["state_code"]) if r.random() < 0.8 else r.choice(["South", "West", "North"])
        cc_id = cc_of[(r.choice(ref.CATEGORY_DEPARTMENTS[cat]), region)]

        inv_counter[(v["vendor_id"], fy)] += 1
        inv_no = f"{v['_inv_style']}/{fy[2:]}/{inv_counter[(v['vendor_id'], fy)]:05d}"
        po = None
        if r.random() < 0.7:
            po_counter[fy] += 1
            po = f"PO-{fy[2:]}-{po_counter[fy]:06d}"

        taxable = int(min(max(r.lognormvariate(mu, sd), 500), 5e7)) * 100   # whole rupees, in paise
        tax = round(taxable * gst_rate / 100)
        if v["state_code"] == ref.COMPANY_STATE_CODE:
            cgst, sgst, igst = tax // 2, tax - tax // 2, 0
        else:
            cgst, sgst, igst = 0, 0, tax
        total = taxable + tax
        tds = round(taxable * tds_rate / 100)

        received = min(inv_date + timedelta(days=r.randint(0, 6)), AS_OF)
        due = inv_date + timedelta(days=v["payment_terms_days"])

        # ---- payment behaviour
        settled, last_paid, status = 0, None, None
        roll = r.random()
        if roll < 0.025 and (AS_OF - inv_date).days > 20:
            status = "disputed"
        elif roll < 0.055 and due < AS_OF - timedelta(days=30):
            status = "overdue"                                        # chronic non-payment
        else:
            delay = r.gauss(-3 if v["msme_registered"] else v["_late_bias"], 10)
            pay_date = max(due + timedelta(days=round(delay)), received + timedelta(days=2))
            if pay_date <= AS_OF:
                instalments = [(pay_date, total, tds)]
                if r.random() < 0.06:                                 # two instalments
                    frac = r.uniform(0.4, 0.7)
                    first, first_tds = round(total * frac), round(tds * frac)
                    second_date = pay_date + timedelta(days=r.randint(15, 60))
                    instalments = [(pay_date, first, first_tds)]
                    if second_date <= AS_OF:
                        instalments.append((second_date, total - first, tds - first_tds))
                for p_date, gross, p_tds in instalments:
                    payment_id += 1
                    net = gross - p_tds
                    if net > 2_00_000_00:
                        mode = "RTGS" if r.random() < 0.85 else "NEFT"
                    else:
                        mode = r.choices(["NEFT", "IMPS", "CHEQUE"], weights=[70, 20, 10])[0]
                    utr = (f"CHQ{payment_id:07d}" if mode == "CHEQUE"
                           else f"HDFC{mode[0]}{p_date:%y%m%d}{payment_id:08d}")
                    payments.append({
                        "payment_id": payment_id, "invoice_id": inv_id, "vendor_id": v["vendor_id"],
                        "payment_date": p_date, "gross_amount": rupees(gross), "tds_amount": rupees(p_tds),
                        "net_amount": rupees(net), "payment_mode": mode, "utr_reference": utr,
                        "bank_account": ref.COMPANY_BANK_ACCOUNT, "fiscal_year": fiscal_year(p_date),
                    })
                    lines = [("2100", None, gross, 0), ("1010", None, 0, net)]
                    if p_tds:
                        lines.append(("2210", None, 0, p_tds))
                    journals.append((p_date, "AP_PAYMENT", utr,
                                     f"Payment to {v['vendor_name']} against {inv_no}", lines))
                    settled += gross
                    last_paid = p_date
                status = "paid" if settled == total else "partially_paid"
            else:
                status = "overdue" if due < AS_OF else "unpaid"

        invoices.append({
            "invoice_id": inv_id, "invoice_number": inv_no, "vendor_id": v["vendor_id"],
            "cost_centre_id": cc_id, "po_number": po, "category": cat,
            "description": r.choice(ref.INVOICE_DESCRIPTIONS[cat]),
            "invoice_date": inv_date, "received_date": received, "due_date": due, "fiscal_year": fy,
            "taxable_amount": rupees(taxable), "gst_rate": f"{gst_rate}.00",
            "cgst_amount": rupees(cgst), "sgst_amount": rupees(sgst), "igst_amount": rupees(igst),
            "total_amount": rupees(total), "tds_section": tds_sec, "tds_rate": f"{tds_rate}.00",
            "paid_amount": rupees(settled), "status": status, "last_payment_date": last_paid,
        })

        lines = [(exp_code, cc_id, taxable, 0)]
        if cgst:
            lines += [("1410", None, cgst, 0), ("1411", None, sgst, 0)]
        if igst:
            lines.append(("1412", None, igst, 0))
        lines.append(("2100", None, 0, total))
        journals.append((received, "AP_INVOICE", f"{v['vendor_code']}:{inv_no}",
                         f"{cat} invoice {inv_no} from {v['vendor_name']}", lines))

    return invoices, payments, journals


# ---------------------------------------------------------------- payroll
def income_tax_new_regime(annual_income: int) -> int:
    """Simplified new-regime tax (FY2025-26 slabs) in rupees, incl. 4% cess and 87A rebate."""
    taxable = max(annual_income - 75_000, 0)          # standard deduction
    if taxable <= 12_00_000:
        return 0
    slabs = [(4_00_000, 0), (8_00_000, 5), (12_00_000, 10), (16_00_000, 15),
             (20_00_000, 20), (24_00_000, 25), (float("inf"), 30)]
    tax, lower = 0.0, 0
    for upper, rate in slabs:
        if taxable > lower:
            tax += (min(taxable, upper) - lower) * rate / 100
        lower = upper
    return round(tax * 1.04)


def build_payroll(g: Gen, ccs: list[dict], n_employees: int):
    r = g.rng
    cc_of = cost_centre_lookup(ccs)
    region_state = {reg: st for reg, _c, st in ref.REGIONS}
    dept_weights = {"Operations": 25, "Sales": 18, "IT": 15, "Finance": 10, "Procurement": 8,
                    "Marketing": 8, "HR": 6, "Administration": 10}
    employees, payroll, journals = [], [], []
    used_pans: set[str] = set()
    last_payroll_month = date(AS_OF.year, AS_OF.month, 1) if last_working_day(AS_OF) <= AS_OF \
        else add_months(date(AS_OF.year, AS_OF.month, 1), -1)
    agg = defaultdict(lambda: [0, 0, 0, 0, 0])     # (pay_month, cc) -> gross, net, pf, pt, tds (paise)
    payroll_id = 0

    for eid in range(1, n_employees + 1):
        first, last = g.person()
        dept = r.choices(list(dept_weights), weights=list(dept_weights.values()))[0]
        region = r.choices(["South", "West", "North"], weights=[60, 25, 15])[0]
        desig, grade, lo, hi, _w = r.choices(ref.DESIGNATIONS, weights=[d[4] for d in ref.DESIGNATIONS])[0]
        ctc_now = r.uniform(lo, hi) * 1_00_000
        increment = r.uniform(0.05, 0.12)
        doj = (g.date_between(date(2015, 1, 1), date(2024, 3, 31)) if r.random() < 0.7
               else g.date_between(START, date(2026, 10, 15)))
        exit_d = None
        if r.random() < 0.15:
            exit_d = g.date_between(max(doj + timedelta(days=90), START), AS_OF - timedelta(days=30))
            if exit_d <= doj:
                exit_d = None
        pan = g.pan("P", last[0])
        while pan in used_pans:
            pan = g.pan("P", last[0])
        used_pans.add(pan)
        cc_id = cc_of[(dept, region)]
        state = region_state[region]

        employees.append({
            "employee_id": eid, "emp_code": f"E{eid:05d}", "full_name": f"{first} {last}",
            "email": f"{first.lower()}.{last.lower()}{eid}@dataport-demo.in", "phone": g.phone(),
            "pan": pan, "bank_account_no": g.bank_account(), "ifsc": g.ifsc(),
            "department": dept, "designation": desig, "grade": grade, "cost_centre_id": cc_id,
            "work_state": state, "date_of_joining": doj, "exit_date": exit_d,
            "employment_status": "exited" if exit_d else "active",
        })

        month = max(date(doj.year, doj.month, 1), START)
        end = min(date(exit_d.year, exit_d.month, 1), last_payroll_month) if exit_d else last_payroll_month
        while month <= end:
            fy_start = month.year if month.month >= 4 else month.year - 1
            ctc = ctc_now / (1 + increment) ** max(2026 - fy_start, 0)
            gross = round(ctc / 12 * 0.92)                     # rupees; rest is employer PF/gratuity
            basic = round(gross * 0.40)
            hra = round(basic * 0.50)
            special = gross - basic - hra
            pf = round(min(basic, 15_000) * 0.12)
            pt = 0 if state == "Delhi" or gross < 15_000 else 200   # Delhi levies no professional tax
            tds = round(income_tax_new_regime(gross * 12) / 12)
            net = gross - pf - pt - tds
            paid_on = last_working_day(month)
            payroll_id += 1
            payroll.append({
                "payroll_id": payroll_id, "employee_id": eid, "pay_month": month,
                "fiscal_year": fiscal_year(month),
                "basic_pay": rupees(basic * 100), "hra": rupees(hra * 100),
                "special_allowance": rupees(special * 100), "gross_pay": rupees(gross * 100),
                "pf_employee": rupees(pf * 100), "professional_tax": rupees(pt * 100),
                "tds": rupees(tds * 100), "net_pay": rupees(net * 100), "paid_on": paid_on,
            })
            a = agg[(month, cc_id)]
            for i, val in enumerate((gross, net, pf, pt, tds)):
                a[i] += val * 100
            month = add_months(month, 1)

    cc_code = {c["cost_centre_id"]: c["code"] for c in ccs}
    for (month, cc_id), (gross, net, pf, pt, tds) in sorted(agg.items()):
        label = f"{month:%b %Y}"
        lines = [("6100", cc_id, gross, 0), ("2300", None, 0, net)]
        lines += [(acct, None, 0, amt) for acct, amt in (("2220", pf), ("2230", pt), ("2210", tds)) if amt]
        journals.append((month_end(month), "PAYROLL", f"PAY-{month:%Y%m}-{cc_code[cc_id]}",
                         f"Salary accrual {label} - {cc_code[cc_id]}", lines))
        journals.append((last_working_day(month), "PAYROLL_PAYMENT", f"SALPAY-{month:%Y%m}-{cc_code[cc_id]}",
                         f"Salary disbursement {label} - {cc_code[cc_id]}",
                         [("2300", None, net, 0), ("1010", None, 0, net)]))
    return employees, payroll, journals


def build_gl(journals: list) -> list[dict]:
    rows, entry_id = [], 0
    journals.sort(key=lambda j: (j[0], j[1], j[2]))
    for journal_id, (d, source_type, source_ref, narration, lines) in enumerate(journals, start=1):
        assert sum(l[2] for l in lines) == sum(l[3] for l in lines), f"unbalanced journal {source_ref}"
        for acct, cc_id, debit, credit in lines:
            entry_id += 1
            name, atype = ref.GL_ACCOUNTS[acct]
            rows.append({
                "entry_id": entry_id, "journal_id": journal_id, "entry_date": d,
                "fiscal_year": fiscal_year(d), "fiscal_period": fiscal_period(d),
                "account_code": acct, "account_name": name, "account_type": atype,
                "cost_centre_id": cc_id, "debit": rupees(debit), "credit": rupees(credit),
                "source_type": source_type, "source_ref": source_ref, "narration": narration,
            })
    return rows


# ---------------------------------------------------------------- output
def write_csv(path: Path, rows: list[dict]) -> None:
    cols = [k for k in rows[0] if not k.startswith("_")]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for row in rows:
            out = []
            for c in cols:
                val = row[c]
                if val is None:
                    out.append("")                       # COPY csv: empty unquoted = NULL
                elif isinstance(val, bool):
                    out.append("true" if val else "false")
                else:
                    out.append(str(val))
            w.writerow(out)


# Load order respects foreign keys.
TABLES = ["cost_centres", "vendors", "invoices", "payments", "gl_entries", "employees", "payroll"]


def generate(out_dir: Path, seed: int = 42, n_vendors: int = 500, n_invoices: int = 50_000,
             n_employees: int = 600) -> dict[str, int]:
    g = Gen(seed)
    ccs = build_cost_centres()
    vendors = build_vendors(g, n_vendors)
    invoices, payments, ap_journals = build_ap(g, vendors, ccs, n_invoices)
    employees, payroll, pay_journals = build_payroll(g, ccs, n_employees)
    gl = build_gl(ap_journals + pay_journals)

    out_dir.mkdir(parents=True, exist_ok=True)
    data = {"cost_centres": ccs, "vendors": vendors, "invoices": invoices, "payments": payments,
            "gl_entries": gl, "employees": employees, "payroll": payroll}
    counts = {}
    for name in TABLES:
        write_csv(out_dir / f"{name}.csv", data[name])
        counts[name] = len(data[name])
    manifest = {"seed": seed, "as_of": AS_OF.isoformat(), "start": START.isoformat(), "counts": counts}
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return counts


def main() -> None:
    from ..config import SEED_OUT_DIR

    p = argparse.ArgumentParser(description="Generate deterministic demo warehouse CSVs.")
    p.add_argument("--out", type=Path, default=SEED_OUT_DIR)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--vendors", type=int, default=500)
    p.add_argument("--invoices", type=int, default=50_000)
    p.add_argument("--employees", type=int, default=600)
    a = p.parse_args()
    counts = generate(a.out, a.seed, a.vendors, a.invoices, a.employees)
    for t, n in counts.items():
        print(f"  {t:<14}{n:>9,}")
    print(f"CSV files written to {a.out}")


if __name__ == "__main__":
    main()
