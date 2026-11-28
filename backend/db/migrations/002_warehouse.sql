-- 002_warehouse.sql
-- Demo business data for two domains:
--   Finance (Accounts Payable + General Ledger): cost_centres, vendors, invoices, payments, gl_entries
--   Payroll (restricted):                         employees, payroll
-- All money is NUMERIC(14,2) in INR. Fiscal year runs April -> March.

-- ---------------------------------------------------------------- shared
CREATE TABLE warehouse.cost_centres (
    cost_centre_id   INT PRIMARY KEY,
    code             TEXT NOT NULL UNIQUE,          -- e.g. CC-FIN-S
    name             TEXT NOT NULL,
    department       TEXT NOT NULL,
    region           TEXT NOT NULL CHECK (region IN ('South', 'West', 'North')),
    is_active        BOOLEAN NOT NULL DEFAULT TRUE
);

-- ---------------------------------------------------------------- finance
CREATE TABLE warehouse.vendors (
    vendor_id           INT PRIMARY KEY,
    vendor_code         TEXT NOT NULL UNIQUE,       -- V00001
    vendor_name         TEXT NOT NULL,
    category            TEXT NOT NULL,
    gstin               TEXT NOT NULL UNIQUE,       -- 15 chars, embeds the PAN
    pan                 TEXT NOT NULL,
    state               TEXT NOT NULL,
    state_code          TEXT NOT NULL,              -- GST state code, '32' = Kerala
    city                TEXT NOT NULL,
    contact_name        TEXT NOT NULL,
    contact_email       TEXT NOT NULL,
    contact_phone       TEXT NOT NULL,
    bank_account_no     TEXT NOT NULL,
    ifsc                TEXT NOT NULL,
    payment_terms_days  INT NOT NULL CHECK (payment_terms_days IN (15, 30, 45, 60, 90)),
    msme_registered     BOOLEAN NOT NULL,
    onboarded_on        DATE NOT NULL,
    is_active           BOOLEAN NOT NULL
);

CREATE TABLE warehouse.invoices (
    invoice_id          BIGINT PRIMARY KEY,
    invoice_number      TEXT NOT NULL,              -- vendor's own numbering, e.g. INV/2025-26/00421
    vendor_id           INT NOT NULL REFERENCES warehouse.vendors(vendor_id),
    cost_centre_id      INT NOT NULL REFERENCES warehouse.cost_centres(cost_centre_id),
    po_number           TEXT,
    category            TEXT NOT NULL,
    description         TEXT NOT NULL,
    invoice_date        DATE NOT NULL,
    received_date       DATE NOT NULL,
    due_date            DATE NOT NULL,
    fiscal_year         TEXT NOT NULL,              -- FY2025-26
    taxable_amount      NUMERIC(14,2) NOT NULL,
    gst_rate            NUMERIC(5,2) NOT NULL,
    cgst_amount         NUMERIC(14,2) NOT NULL,
    sgst_amount         NUMERIC(14,2) NOT NULL,
    igst_amount         NUMERIC(14,2) NOT NULL,
    total_amount        NUMERIC(14,2) NOT NULL,
    tds_section         TEXT,                       -- 194C / 194J / NULL
    tds_rate            NUMERIC(5,2) NOT NULL,
    paid_amount         NUMERIC(14,2) NOT NULL,     -- settled so far (bank payment + TDS withheld)
    status              TEXT NOT NULL CHECK (status IN ('paid', 'partially_paid', 'unpaid', 'overdue', 'disputed')),
    last_payment_date   DATE,
    UNIQUE (vendor_id, invoice_number),
    CHECK (total_amount = taxable_amount + cgst_amount + sgst_amount + igst_amount)
);
CREATE INDEX ix_invoices_invoice_date ON warehouse.invoices (invoice_date);
CREATE INDEX ix_invoices_due_date     ON warehouse.invoices (due_date);
CREATE INDEX ix_invoices_vendor       ON warehouse.invoices (vendor_id);
CREATE INDEX ix_invoices_status       ON warehouse.invoices (status);
CREATE INDEX ix_invoices_cost_centre  ON warehouse.invoices (cost_centre_id);

CREATE TABLE warehouse.payments (
    payment_id          BIGINT PRIMARY KEY,
    invoice_id          BIGINT NOT NULL REFERENCES warehouse.invoices(invoice_id),
    vendor_id           INT NOT NULL REFERENCES warehouse.vendors(vendor_id),
    payment_date        DATE NOT NULL,
    gross_amount        NUMERIC(14,2) NOT NULL,     -- amount settled against the invoice
    tds_amount          NUMERIC(14,2) NOT NULL,     -- withheld and paid to the government
    net_amount          NUMERIC(14,2) NOT NULL,     -- actually transferred to the vendor
    payment_mode        TEXT NOT NULL CHECK (payment_mode IN ('NEFT', 'RTGS', 'IMPS', 'CHEQUE')),
    utr_reference       TEXT NOT NULL UNIQUE,
    bank_account        TEXT NOT NULL,              -- our paying account
    fiscal_year         TEXT NOT NULL,
    CHECK (net_amount = gross_amount - tds_amount)
);
CREATE INDEX ix_payments_payment_date ON warehouse.payments (payment_date);
CREATE INDEX ix_payments_invoice      ON warehouse.payments (invoice_id);
CREATE INDEX ix_payments_vendor       ON warehouse.payments (vendor_id);

CREATE TABLE warehouse.gl_entries (
    entry_id            BIGINT PRIMARY KEY,
    journal_id          BIGINT NOT NULL,            -- lines of one journal balance (sum debit = sum credit)
    entry_date          DATE NOT NULL,
    fiscal_year         TEXT NOT NULL,
    fiscal_period       INT NOT NULL CHECK (fiscal_period BETWEEN 1 AND 12),   -- 1 = April
    account_code        TEXT NOT NULL,
    account_name        TEXT NOT NULL,
    account_type        TEXT NOT NULL CHECK (account_type IN ('asset', 'liability', 'expense')),
    cost_centre_id      INT REFERENCES warehouse.cost_centres(cost_centre_id),
    debit               NUMERIC(14,2) NOT NULL DEFAULT 0,
    credit              NUMERIC(14,2) NOT NULL DEFAULT 0,
    source_type         TEXT NOT NULL CHECK (source_type IN ('AP_INVOICE', 'AP_PAYMENT', 'PAYROLL', 'PAYROLL_PAYMENT')),
    source_ref          TEXT NOT NULL,
    narration           TEXT NOT NULL,
    CHECK (debit >= 0 AND credit >= 0 AND (debit = 0 OR credit = 0))
);
CREATE INDEX ix_gl_entry_date ON warehouse.gl_entries (entry_date);
CREATE INDEX ix_gl_account    ON warehouse.gl_entries (account_code);
CREATE INDEX ix_gl_journal    ON warehouse.gl_entries (journal_id);
CREATE INDEX ix_gl_period     ON warehouse.gl_entries (fiscal_year, fiscal_period);

-- ---------------------------------------------------------------- payroll (restricted)
CREATE TABLE warehouse.employees (
    employee_id         INT PRIMARY KEY,
    emp_code            TEXT NOT NULL UNIQUE,       -- E00001
    full_name           TEXT NOT NULL,
    email               TEXT NOT NULL UNIQUE,
    phone               TEXT NOT NULL,
    pan                 TEXT NOT NULL UNIQUE,
    bank_account_no     TEXT NOT NULL,
    ifsc                TEXT NOT NULL,
    department          TEXT NOT NULL,
    designation         TEXT NOT NULL,
    grade               TEXT NOT NULL,
    cost_centre_id      INT NOT NULL REFERENCES warehouse.cost_centres(cost_centre_id),
    work_state          TEXT NOT NULL,
    date_of_joining     DATE NOT NULL,
    exit_date           DATE,
    employment_status   TEXT NOT NULL CHECK (employment_status IN ('active', 'exited'))
);

CREATE TABLE warehouse.payroll (
    payroll_id          BIGINT PRIMARY KEY,
    employee_id         INT NOT NULL REFERENCES warehouse.employees(employee_id),
    pay_month           DATE NOT NULL,              -- first day of the month
    fiscal_year         TEXT NOT NULL,
    basic_pay           NUMERIC(14,2) NOT NULL,
    hra                 NUMERIC(14,2) NOT NULL,
    special_allowance   NUMERIC(14,2) NOT NULL,
    gross_pay           NUMERIC(14,2) NOT NULL,
    pf_employee         NUMERIC(14,2) NOT NULL,
    professional_tax    NUMERIC(14,2) NOT NULL,
    tds                 NUMERIC(14,2) NOT NULL,
    net_pay             NUMERIC(14,2) NOT NULL,
    paid_on             DATE NOT NULL,
    UNIQUE (employee_id, pay_month),
    CHECK (gross_pay = basic_pay + hra + special_allowance),
    CHECK (net_pay = gross_pay - pf_employee - professional_tax - tds)
);
CREATE INDEX ix_payroll_month ON warehouse.payroll (pay_month);
