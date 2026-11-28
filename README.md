# DataPort

**Self-service data extracts for non-technical users.** An accounts user asks for data in plain English, reviews the columns, filters, SQL and preview rows, approves, and receives the extract by email, without raising a ticket with the data team.

> The LLM never writes executable SQL. It produces a structured **Query Spec**; a deterministic builder compiles that into SQL. This one decision is what makes the system safe, auditable and governable.

Status: **Phase 0: Data foundation** ✅

---

## Phase 0: what's here

```
dataport/
├── .env.example
└── backend/
    ├── requirements.txt
    ├── db/
    │   ├── migrations/            # versioned SQL, applied in order, immutable once applied
    │   │   ├── 001_foundation.sql     extensions + 4 schemas
    │   │   ├── 002_warehouse.sql      Finance + Payroll business tables
    │   │   ├── 003_catalog.sql        metadata catalog + refresh_stats()
    │   │   ├── 004_app.sql            users, access, requests, tamper-evident audit log
    │   │   └── 005_jobs.sql           Postgres job queue (SKIP LOCKED)
    │   └── catalog/catalog.yaml   # business metadata as code
    └── dbtools/
        ├── migrate.py             # migration runner with checksums
        ├── reader_role.py         # read-only extract role
        ├── seed/generator.py      # deterministic data generator (pure Python)
        ├── seed/load.py           # COPY bulk loader
        ├── load_catalog.py        # validates + loads catalog, profiles warehouse
        └── setup_all.py           # all of the above, in order
```

### Four schemas, one Postgres

| Schema | Holds |
|---|---|
| `warehouse` | Business data users extract. Read only through `dataport_reader`. |
| `catalog` | Domains, datasets, column descriptions, PII flags, date columns, curated joins, distinct-value index, embeddings |
| `app` | Users, domain access, row-level policies, PII entitlements, extract requests, audit log, LLM usage |
| `jobs` | Background job queue |

### The demo data

Generated deterministically (`--seed 42`): same seed, same data, every time. Covers **FY2024-25 to FY2026-27 (to 28 Nov 2026)**.

| Domain | Table | Rows | Notes |
|---|---|---|---|
| Finance | `cost_centres` | 24 | 8 departments × 3 regions |
| Finance | `vendors` | 500 | GSTIN with valid check digit, MSME flag, payment terms |
| Finance | `invoices` | 50,000 | CGST+SGST (Kerala) vs IGST, TDS 194C/194J, paid / partial / overdue / disputed |
| Finance | `payments` | ~48,000 | NEFT/RTGS/IMPS/cheque, UTR, TDS withheld, instalments |
| Finance | `gl_entries` | ~296,000 | Double-entry journals for every invoice, payment and payroll run |
| Payroll | `employees` | 600 | Restricted: PAN, bank account, phone (PII) |
| Payroll | `payroll` | ~14,700 | Basic/HRA/special, PF, professional tax, new-regime TDS |

**Built-in integrity** (verified):
- Every journal balances; the trial balance difference is **0.00**.
- The Accounts Payable GL balance equals total unpaid invoice amount **to the paisa**.
- `invoices.paid_amount` = sum of its payments, for all 50,000 invoices.

### Security built in from day one
- **PII never leaks through metadata:** PII sample values are masked, and PII columns are never added to the distinct-value index.
- **Read-only extract role:** SELECT on `warehouse` only, read-only transactions, 120 s statement timeout.
- **Tamper-evident audit log:** UPDATE, DELETE and TRUNCATE are blocked, and each row stores the SHA-256 of the previous row. `SELECT app.verify_audit_chain();` returns the first tampered row id, or NULL.
- **Catalog drift check:** the loader fails if any warehouse column is undescribed or a described column doesn't exist.

---

## Setup (Windows, Neon)

**Prerequisites:** Python 3.11+, and a Neon project with Postgres 17 in the Singapore region.

```powershell
cd dataport
copy .env.example .env
# edit .env: paste both Neon connection strings and set READER_DB_PASSWORD
python -c "import secrets; print(secrets.token_urlsafe(24))"   # use this as READER_DB_PASSWORD

cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

python -m dbtools.setup_all
```

That runs migrations, creates the reader role, generates and loads the data (about 70 MB of CSV, a few minutes over the network), loads the catalog, and profiles every column.

Then put the reader password into `READER_DATABASE_URL` in `.env`.

### Individual commands
```powershell
python -m dbtools.migrate --status
python -m dbtools.seed.generator --invoices 20000     # smaller dataset
python -m dbtools.seed.load --generate                # regenerate + reload warehouse
python -m dbtools.load_catalog                        # after editing catalog.yaml
```

### Check it worked (Neon SQL Editor)
```sql
SELECT code, row_count, sensitivity_level FROM catalog.dataset ORDER BY dataset_id;

-- books balance
SELECT sum(debit) - sum(credit) AS should_be_zero FROM warehouse.gl_entries;

-- fuzzy filter matching that Step 5 will use
SELECT value, similarity(value, 'Kerla') FROM catalog.distinct_value
 WHERE value % 'Kerla' ORDER BY 2 DESC LIMIT 3;

-- PII samples are masked
SELECT name, sample_values FROM catalog.column_meta WHERE is_pii LIMIT 5;
```

---

## Roadmap
| Phase | Deliverable |
|---|---|
| **P0** ✅ | Data foundation |
| P1 | FastAPI skeleton, JWT auth (analyst / approver / admin), catalog API |
| P2 | Query Spec → SQL builder (sqlglot AST) → validator → policy → preview |
| P3 | React UI: chat + review/edit screen |
| P4 | LangGraph: NL → Query Spec, filter resolver, SQL explainer, Confirm/Approve interrupts |
| P5 | Worker, CSV export, email via Mailpit, approvals, audit |
| P6 | Eval harness, diagrams, demo video |
