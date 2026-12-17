# DataPort

**Self-service data extracts for non-technical users.** An accounts user asks for data in plain English, reviews the columns, filters, SQL and preview rows, approves, and receives the extract by email, without raising a ticket with the data team.
https://dataport-otg1.onrender.com/
> The LLM never writes executable SQL. It produces a structured **Query Spec**; a deterministic builder compiles that into SQL. This one decision is what makes the system safe, auditable and governable.

![DataPort assistant](docs/screenshots/assistant.png)

Status: **Phase 0: Data foundation** ✅ · **Phase 1: API + auth + catalog** ✅ · **Phase 2: Query engine** ✅ · **Phase 3: Web app** ✅ · **Phase 4: AI assistant** ✅ · **Phase 5: Delivery** ✅ · **Phase 6: Evaluation + insights** ✅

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

## Phase 1: API

```powershell
cd backend
.venv\Scripts\activate
pip install -r requirements-dev.txt
python -m dbtools.seed_users          # demo users (password = DEMO_USER_PASSWORD)
uvicorn app.main:app --reload         # -> http://localhost:8000/docs
pytest -v                             # unit + integration tests
```

### Demo users
| Email | Role | Sees |
|---|---|---|
| `analyst@dataport.local` | analyst | Finance |
| `approver@dataport.local` | approver | Owns Finance + Payroll: approves analysts' requests, own requests self-approved, unmasked vendor PII |
| `admin@dataport.local` | admin | Platform admin: catalog, new-data requests, users, insights. **Cannot query or approve data** |

### Endpoints
| Method | Path | Step |
|---|---|---|
| POST | `/api/auth/login` | OAuth2 password flow → JWT (60 min) |
| GET | `/api/auth/me` | Current user + domains |
| GET | `/api/catalog/domains` | 1: domains I can access |
| GET | `/api/catalog/datasets?domain=finance` | 2: dataset cards |
| GET | `/api/catalog/datasets/{code}` | 3: columns (masked PII samples) + allowed joins |
| GET | `/api/catalog/datasets/{code}/columns/{col}/values?q=` | 4: autocomplete (prefix → substring → trigram) |
| POST | `/api/catalog/datasets/{code}/columns/{col}/verify` | 5: exact / case fix / suggestions / format & type checks |
| GET | `/api/catalog/search?q=` | Find datasets and columns by business words and synonyms |

### Security decisions
- **Argon2id** password hashing. Unknown emails still run a full hash, so response time doesn't reveal which accounts exist; every failure returns the same message.
- **Login throttle:** 5 failures per email + IP in 15 minutes → HTTP 429.
- **JWT pinned to HS256** with issuer, audience and expiry required. `alg=none` and tampered tokens are rejected (see `tests/test_security.py`).
- The **user is reloaded from the DB on every request**, so deactivation and grant changes apply immediately.
- **404, not 403,** for datasets outside the caller's domains: the API never confirms that a restricted dataset exists.
- **Row-level policies apply to the catalog too:** autocomplete and verification never show values the user couldn't extract, and a hidden value reports as `not_found`.
- Every login, successful or failed, goes into the hash-chained audit log.
- Security headers on every response, no stack traces to clients, and CORS restricted to the frontend origin.
- **Sync psycopg with a connection pool:** psycopg's async mode doesn't work with Windows' default event loop. The pool re-checks connections after Neon's scale-to-zero, and prepared statements are disabled for Neon's PgBouncer.

## Phase 2: Query engine

```
QuerySpec (JSON) ──► compiler ──► SQL + bound params ──► sqlglot validator ──► run as dataport_reader
   no SQL inside      catalog-only identifiers            independent re-check    read-only role
                      policy injected                      fails closed            statement timeout
```

**Two independent safety layers**
1. **The compiler** (`app/query/compiler.py`) is safe by construction. It takes table and column names only from the catalog, sends every value as a typed bound parameter, and injects domain scoping, row-level predicates and PII masking that a spec cannot remove. Joins are many-to-one only.
2. **The validator** (`app/query/validator.py`) doesn't trust the compiler. It parses the final SQL with sqlglot and requires exactly one SELECT over the expected `warehouse` tables with an integer LIMIT within the role cap. No DML/DDL, `SELECT INTO`, subqueries, CTEs, UNION or `*` are allowed, and unknown functions are rejected (`pg_sleep`, `pg_read_file`, …). Anything it can't parse is rejected.

**PII masking:** `'pii_' || left(hex(HMAC-SHA256(value, key)), 16)`. It's deterministic, so the same customer gives the same token across extracts and you can still match or deduplicate, but it can't be reversed without the server key. The key is set per transaction with `set_config(..., true)` and never appears in SQL text or logs. Users without a PII grant also can't **filter or sort** on PII columns, which blocks "guess the phone number" probing.

**Approvals** are needed for restricted datasets, unmasked PII, and more than `APPROVAL_ROW_THRESHOLD` rows. Rows are counted with a **bounded COUNT** (it stops at the cap + 1, under a statement timeout) rather than EXPLAIN guesses.

| Method | Path | Step |
|---|---|---|
| POST | `/api/query/compile` | 7: spec → SQL, plain-language summary, warnings (no data read) |
| POST | `/api/query/preview` | 8: SQL + bounded row count + first 20 rows + approval decision |

Try it in `/docs` → `POST /api/query/preview`:
```json
{
  "dataset": "invoices", "joins": ["vendors"],
  "select": ["invoice_number", "vendors.vendor_name", "vendors.contact_phone", "total_amount", "status"],
  "filters": [{"column": "status", "op": "in", "values": ["overdue", "disputed"]},
              {"column": "total_amount", "op": "gte", "values": ["5 lakh"]}],
  "time_range": {"preset": "current_fy"},
  "sort": [{"column": "total_amount", "direction": "desc"}]
}
```

## Phase 3: Web app

React 19 + TypeScript + Vite + Tailwind v4, in the brand palette (Midnight Black `#0A0A12`, Electric Blue `#3B6CF5`, Sunset Orange `#FF7A1A`).

```powershell
# terminal 1: API
cd backend; .venv\Scripts\activate; uvicorn app.main:app --reload
# terminal 2: web
cd frontend; npm install; npm run dev        # -> http://localhost:5173
```
The Vite dev server proxies `/api` to FastAPI, so the browser sees a single origin and no CORS setup is needed.

| Screen | What it does |
|---|---|
| Sign in | Demo account picker; JWT kept in memory + sessionStorage (per tab) |
| Dataset browser | Domain tabs → dataset cards with sensitivity, rows, owner, refresh |
| Columns | Search by business words or synonyms, PII/date/amount badges, sample values, add related datasets (many-to-one joins) |
| Filters | Autocomplete from the distinct-value index; **"Did you mean Kerala?"** on typos; amounts like `5 lakh` / `1.2 cr` parsed and shown as ₹ |
| Time period | Indian FY presets (This FY, Last quarter, …) or custom range on any date column |
| Review | Plain-language summary, **live SQL** (recompiled 350 ms after each edit), approval badge with reasons, preview of the first 20 real rows with masked PII |
| Assistant | Chat layout; connected to LangGraph in Phase 4 |

<p>
<img src="docs/screenshots/did-you-mean.png" width="49%"> <img src="docs/screenshots/pii-masked.png" width="49%">
</p>

## Phase 4: AI assistant (LangGraph)

The user types *"pending invoices from Kerla suppliers, biggest first"*. The assistant fills in the request editor: Vendor Invoices joined with Vendors, Payment Status ∈ {unpaid, overdue}, State = Kerala, this FY, sorted by amount. It explains what it did and waits for **"Looks good"**.

```mermaid
flowchart LR
    START --> ingest --> understand
    understand -->|build| resolve_filters
    understand -->|answer / clarify| respond
    resolve_filters -->|unresolved value| respond
    resolve_filters --> validate
    validate -->|compile error, max 2 repairs| understand
    validate --> explain --> respond --> await_user
    await_user -->|"interrupt(): user replies"| ingest
    await_user -->|"Looks good"| finalize --> END
```

| Node | LLM? | What it does |
|---|---|---|
| `understand` | yes | Maps business language to a **Query Spec** (JSON), using catalog context the user is allowed to see (descriptions, synonyms, allowed values) |
| `resolve_filters` | fallback only | Exact match, then case fix, then trigram suggestion (deterministic); the LLM is used only if those fail, and only values from the column's allowed list are accepted, so **invented values are discarded** |
| `validate` | no | The real compiler + sqlglot validator. Errors go back to `understand` for repair (max 2 rounds) |
| `explain` | yes | 2–4 plain-English sentences for the accounts user |
| `await_user` | no | `interrupt()`: **human-in-the-loop gate**. The graph pauses, and the state is checkpointed in Postgres (`PostgresSaver`), so conversations survive reloads and restarts |

**Safety:** the LLM only ever produces a spec. Domain scoping, row-level policies, PII masking, joins and limits are still enforced by the compiler, so a prompt-injected or confused model can't widen access. Threads are owned per user (`app.chat_thread`); anyone else gets a 404.

**Provider-agnostic:** `app/ai/llm.py` talks to **Groq** (default: `openai/gpt-oss-120b`), **OpenAI** or **Anthropic** over plain HTTPS, with retries and backoff. Every call logs tokens, cost and latency to `app.llm_usage`:
```sql
SELECT node, count(*), sum(prompt_tokens + completion_tokens) AS tokens, round(sum(cost_usd), 5) AS usd
FROM app.llm_usage GROUP BY node;
```

**Tests:** `tests/test_agent.py` and `tests/test_chat_api.py` run the real catalog, compiler and LangGraph with a **scripted fake LLM**, so there's no API key and no cost. `tests/test_llm.py` covers provider formats, retries and JSON parsing.

## Phase 5: Delivery

```
Request extract ─► pending_approval ──approve──► queued ─► running ─► completed ─► expired (24 h)
      │                  └──reject──► rejected        worker: recompile with current permissions,
      └─(no approval needed)──► queued                 COPY … TO STDOUT as dataport_reader
```

**Run everything** (4 terminals):
```powershell
mailpit                                   # email inbox -> http://localhost:8025
cd backend; .venv\Scripts\activate; uvicorn app.main:app --reload
cd backend; .venv\Scripts\activate; python -m app.worker
cd frontend; npm run dev                  # -> http://localhost:5173
```
Mailpit is a single `.exe` from github.com/axllent/mailpit/releases (`mailpit-windows-amd64.zip`).

| Piece | How |
|---|---|
| Submit | Server-side re-compile + re-validate + bounded row count; approval needed for restricted data, unmasked PII or > 50,000 rows; max 5 active requests per user |
| Approvals | Approvers own their domain: they approve analysts' requests and their own requests are self-approved (audited). Admins can't approve; **can't approve your own request**; guarded state transitions (`UPDATE … WHERE status = 'pending_approval'`), so double approval gets a 409 |
| Worker | `jobs.claim_next()` with `FOR UPDATE SKIP LOCKED`; wakes on **`LISTEN/NOTIFY`** (a trigger on `jobs.job`) instead of busy polling; retries with backoff; requeues stale jobs; reconnects after Neon scale-to-zero |
| Export | Recompiled with the requester's **current** permissions; `COPY (…) TO STDOUT` as `dataport_reader` in a read-only transaction with a 10-minute timeout; UTF-8 BOM (so Excel shows ₹ correctly); atomic write + SHA-256 |
| Delivery | Email has **no data and no attachment**, only a link. Download requires login, **requester only** (approvers don't get the data), expires after 24 h (the file is then deleted) |
| Audit | `request.submitted/approved/rejected/cancelled`, `extract.completed/failed/downloaded/expired`, each with spec/SQL hashes |

> **Neon tip:** the worker keeps a connection open; stop it when you're not demoing to save free compute hours. `python -m app.worker --once` processes the queue and exits.

<p><img src="docs/screenshots/approvals.png" width="49%"> <img src="docs/screenshots/my-requests.png" width="49%"></p>

## Phase 6: Measuring it

### Assistant evaluation
`backend/evals/golden.yaml` holds **30 realistic accounts requests**, each with the spec it must produce: filters, synonyms ("pending", "fully settled"), Indian amounts (lakh/crore), fiscal-year time windows, joins, typos ("Tamilnadu", "Logistcs"), metadata questions, and **safety cases** (payroll access, prompt injection, PII probing).

```powershell
cd backend; .venv\Scripts\activate
python -m evals.run              # real LLM; ~90 calls, a few US cents on Groq
python -m evals.run --case lakh  # a single case
```
Each case passes only if **every** check passes (dataset, joins, columns, each filter's column + values + operator, time window, sort). The script writes `evals/reports/eval-<timestamp>.md` with accuracy by category, median/p90 latency, tokens and cost per request.

### Insights (admin)
The success metrics from *01-Vision-and-Scope*, computed live: **% self-served**, **median time to delivery**, **assistant first-try rate**, **LLM cost per extract (₹)**, plus governance checks (audit-chain integrity, validator rejections, failed logins) and LLM usage per agent step.

<img src="docs/screenshots/insights.png" width="80%">

## Phase 7: Admin console and layout

### Roles, separated
| Role | Builds extracts | Approves | Manages metadata |
|---|---|---|---|
| analyst | ✅ | – | – |
| approver | ✅ | ✅ (own domain, never own requests) | – |
| admin | – (403 from `/api/query`, `/api/chat`, `POST /api/requests`) | – | ✅ |

The admin role runs the **data platform** and never sees business rows, which is enforced by the API (`DataUser` dependency), not just hidden in the UI. Migration `009_admin.sql` also removes admin PII grants.

### Who approves what
| Request by | Personal data | Restricted dataset / > 50k rows |
|---|---|---|
| Analyst | Masked. *Ask to unmask* a column → the domain's approver must approve; the worker unmasks only for an approved request | Approver of the domain |
| Approver (domain owner) | Can unmask directly | Self-approved |

### Admin console
- **Catalog editor**: edit dataset name, description, owner, refresh, sensitivity; per column the display name, business description, synonyms, unit, format regex and flags. Every edit is validated (regex compiles, dimension ≠ measure, date flag only on date columns, unknown fields rejected), written to `catalog.metadata_history` with before/after, audited, and the compiler's catalog snapshot is invalidated. Flagging a column PII deletes its value index and samples at once and queues a re-profile.
- **Refresh stats** runs `catalog.refresh_stats()` as a background `refresh_stats` job.
- **Export catalog.yaml**: the catalog stays code. Edits made in the UI are exported in the loader's format so they can be committed; re-running `load_catalog` otherwise overwrites them.
- **Data requests**: any data user can ask for a dataset that isn't in the catalog (*My requests → Request new data*). Admins triage it (open → in progress → available / declined with a required note); the requester gets an email and sees the note.
- **Data requests** can ask for a **new dataset** or **a column in an existing dataset** (also from the column picker: *Missing a column?*). Adding a column stays a code change: migration → `catalog.yaml` → `load_catalog` (which refuses a mismatch).
- **Users & access** (read-only): domains, personal-data access, each row-level policy with its **exact allowed values**, and **Check rows visible**: per dataset, how many rows this user can see out of the total, computed by compiling a one-column query with the user's real policy (the same compiler as their extracts) and counting it. Admins see counts, never rows.

| Method | Path | Who |
|---|---|---|
| POST / GET | `/api/dataset-requests` | data users |
| GET, PATCH | `/api/admin/dataset-requests[/{id}]` | admin |
| PATCH | `/api/admin/catalog/datasets/{code}[/columns/{name}]` | admin |
| POST | `/api/admin/catalog/refresh-stats` | admin |
| GET | `/api/admin/catalog/history`, `/api/admin/catalog/export`, `/api/admin/users` | admin |
| GET | `/api/admin/users/{id}/visibility` | admin (row counts per dataset under that user's policy) |

### Workspace layout
- Dataset list collapses to a rail; the assistant panel is **drag-resizable** (double-click resets, arrow keys work) or hidden; **full-screen chat** and an editor-only **focus mode** (Esc leaves both). The layout is remembered in the browser.
- **Mobile**: Datasets / Request / Assistant tabs and a menu for navigation; when the assistant fills a request, an "Open in editor" card jumps to it.
- The logo returns to the role's home (Build request, or Insights for admins).
- **Light and dark themes** (toggle in the header, remembered; light by default). Light = *Linen / Navy / Amber* (60/30/10), dark = *Harbour* (deep navy / steel blue / amber). Colours are role tokens (`ink`, `surface`, `fg`, `blue` = primary, `orange` = accent, `on-primary`, `on-accent`) switched by `html[data-theme]` in `index.css`.
- Animated landing page (live ask → spec → SQL demo, moving background, scrolling examples), all disabled under `prefers-reduced-motion`.

<img src="docs/screenshots/admin-catalog.png" width="49%"> <img src="docs/screenshots/chat-fullscreen.png" width="49%">
<img src="docs/screenshots/mobile.png" width="98%">

### Staying on topic
The assistant only helps with DataPort data. The prompt gives it a `decline` action for anything else (general knowledge, sport, coding, writing, jokes), and the reply for it is a **fixed text**, so the model's own words are never shown for an off-topic message. A second, deterministic check turns any free-text answer to a message that shares no word with the catalog (dataset/column names, synonyms, DataPort terms) into a decline, even if the model tried to answer. Requests for totals or rankings get the row-level extract that contains them, with a note that DataPort extracts rows. Five off-topic cases were added to the evals (35 total).

## Phase 8: Summaries ("what", not "why")

DataPort now answers **what** questions: totals, counts, averages, rankings and trends for any period and filters. It still doesn't answer **why** ("why did spend go up?" gets the most useful *what* breakdown, with a note that it can't explain causes).

The Query Spec gained four optional parts; the AI still only fills JSON and the compiler still writes all SQL:

| Spec field | SQL | Example |
|---|---|---|
| `group_by` (with `grain`: day/week/month/quarter/year/**fy**) | `GROUP BY`, `date_trunc`, Indian FY label | revenue by month / per financial year |
| `measures` (sum, count, count_distinct, avg, min, max) | aggregates | total invoice value, number of vendors |
| `measure_filters` | `HAVING` | vendors whose overdue total > 25 lakh |
| `windows` (rank, dense_rank, row_number, share_of_total, running_total, change_vs_previous, pct_change_vs_previous, moving_avg_3) with `partition_by` and `top` | window functions; top-N per group = one generated derived table | top 3 vendors **in each state**, running total, % change vs last month |

Safety rules for summaries:
- **No grouping by, or totals over, personal data** the user can't see unmasked.
- **Small groups are hidden on restricted data** (payroll): `HAVING COUNT(1) >= 5`, so an "average salary" can't single out one person.
- **Approval is judged on rows read, not rows returned**: a summary that reads more than `APPROVAL_SCAN_THRESHOLD` (250,000) source rows needs an approver, even if it returns 3 lines.
- The sqlglot validator still fails closed; the only nesting it accepts is the compiler's one derived table for top-N, and everything inside it is checked like any query.
- **No lowest/highest of a number in restricted data** except for the domain owner: the highest net pay of a department is one person's salary however big the group. Averages and totals are fine.

Other limits:
- **Assistant rate limit**: 30 messages per user per 10 minutes (`CHAT_RATE_LIMIT`, `CHAT_RATE_WINDOW_SECONDS`), counted from `app.llm_usage` so it holds across API processes; the 31st gets a 429 and a pointer to the editor.

**Known limitation (by design for this project): differencing.** Two summaries that differ by one person, e.g. a department's total pay with and without one grade, can still reveal that person's value even with a minimum group size. Real defences (differential privacy noise, query auditing that tracks overlapping groups) are out of scope; the owner-only rule on restricted data and the audit log of every query are the mitigations here.

In the editor, *Columns* has a **List rows / Summarise** switch; Summarise shows Group by, Totals, Rankings & trends and "Only show groups where". The assistant fills the same fields from questions like "top 3 vendors in each state by spend this FY". Eight summary cases were added to the evals (43 total).

## Roadmap
| Phase | Deliverable |
|---|---|
| **P0** ✅ | Data foundation |
| **P1** ✅ | FastAPI, JWT auth (analyst / approver / admin), catalog API |
| **P2** ✅ | Query Spec → compiler → sqlglot validator → policy → bounded count + preview |
| **P3** ✅ | React UI: dataset browser, request editor, live SQL, preview, approval badge, chat layout |
| **P4** ✅ | LangGraph assistant: NL → Query Spec, filter resolver, repair loop, explainer, confirm gate, Postgres checkpoints |
| **P5** ✅ | Requests, approval workflow, background worker (LISTEN/NOTIFY, COPY as reader), CSV delivery, Mailpit email |
| **P6** ✅ | Assistant evaluation (30 golden cases), Insights dashboard |
| **P7** ✅ | Admin console (catalog editor, data requests, users), role separation, resizable/full-screen/mobile layout, animated landing, light/dark themes, off-topic guard |
| **P8** ✅ | Summaries: GROUP BY, totals, HAVING, window functions, top-N per group, small-group suppression, approval on rows read, owner-only min/max on restricted data, assistant rate limit · *next: VPS deployment, demo video* |
