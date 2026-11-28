-- 004_app.sql
-- Application state and governance.

CREATE TABLE app.users (
    user_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email           TEXT NOT NULL UNIQUE,
    full_name       TEXT NOT NULL,
    password_hash   TEXT NOT NULL,
    role            TEXT NOT NULL CHECK (role IN ('analyst', 'approver', 'admin')),
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Which domains a user may see (RBAC is domain-scoped).
CREATE TABLE app.user_domain_access (
    user_id         UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
    domain_id       INT NOT NULL REFERENCES catalog.domain(domain_id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, domain_id)
);

-- Row-level policy: the SQL builder injects  <column> IN (<allowed_values>)  for this user + dataset.
CREATE TABLE app.row_level_policy (
    policy_id       SERIAL PRIMARY KEY,
    user_id         UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
    dataset_id      INT NOT NULL REFERENCES catalog.dataset(dataset_id) ON DELETE CASCADE,
    column_name     TEXT NOT NULL,
    allowed_values  TEXT[] NOT NULL CHECK (cardinality(allowed_values) > 0),
    description     TEXT NOT NULL,
    UNIQUE (user_id, dataset_id, column_name)
);

-- Users who may see unmasked PII for a dataset. Everyone else gets HMAC-masked values.
CREATE TABLE app.pii_entitlement (
    user_id         UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
    dataset_id      INT NOT NULL REFERENCES catalog.dataset(dataset_id) ON DELETE CASCADE,
    granted_by      UUID REFERENCES app.users(user_id),
    granted_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, dataset_id)
);

-- One row per extract request, from first chat message to delivered file.
CREATE TABLE app.extract_request (
    request_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    request_no          BIGSERIAL UNIQUE,           -- human-friendly: DP-000123
    requested_by        UUID NOT NULL REFERENCES app.users(user_id),
    domain_id           INT REFERENCES catalog.domain(domain_id),
    dataset_id          INT REFERENCES catalog.dataset(dataset_id),
    nl_query            TEXT,                       -- what the user typed
    query_spec          JSONB,
    spec_hash           TEXT,                       -- sha256 of canonical spec JSON
    generated_sql       TEXT,
    sql_hash            TEXT,
    sql_explanation     TEXT,                       -- LLM-written, plain language
    estimated_rows      BIGINT,
    status              TEXT NOT NULL DEFAULT 'draft' CHECK (status IN (
                            'draft', 'confirmed', 'pending_approval', 'approved', 'rejected',
                            'queued', 'running', 'completed', 'failed', 'expired')),
    needs_approval      BOOLEAN NOT NULL DEFAULT FALSE,
    approval_reasons    TEXT[] NOT NULL DEFAULT '{}',
    approved_by         UUID REFERENCES app.users(user_id),
    approved_at         TIMESTAMPTZ,
    rejection_note      TEXT,
    row_count           BIGINT,
    file_path           TEXT,
    file_size_bytes     BIGINT,
    file_sha256         TEXT,
    download_expires_at TIMESTAMPTZ,
    error_message       TEXT,
    thread_id           TEXT,                       -- LangGraph thread for resumable HITL
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at        TIMESTAMPTZ
);
CREATE INDEX ix_request_user   ON app.extract_request (requested_by, created_at DESC);
CREATE INDEX ix_request_status ON app.extract_request (status);

-- Status history of each request (who moved it, when, why).
CREATE TABLE app.request_event (
    event_id        BIGSERIAL PRIMARY KEY,
    request_id      UUID NOT NULL REFERENCES app.extract_request(request_id) ON DELETE CASCADE,
    from_status     TEXT,
    to_status       TEXT NOT NULL,
    actor_id        UUID REFERENCES app.users(user_id),
    note            TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_request_event_req ON app.request_event (request_id, event_id);

CREATE TABLE app.notification (
    notification_id BIGSERIAL PRIMARY KEY,
    user_id         UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
    request_id      UUID REFERENCES app.extract_request(request_id) ON DELETE CASCADE,
    title           TEXT NOT NULL,
    body            TEXT NOT NULL,
    read_at         TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_notification_user ON app.notification (user_id, created_at DESC);

-- LLM token + cost accounting (powers the "LLM cost per successful extract" metric).
CREATE TABLE app.llm_usage (
    usage_id            BIGSERIAL PRIMARY KEY,
    request_id          UUID REFERENCES app.extract_request(request_id) ON DELETE SET NULL,
    thread_id           TEXT,
    node                TEXT NOT NULL,              -- LangGraph node name
    provider            TEXT NOT NULL,
    model               TEXT NOT NULL,
    prompt_tokens       INT NOT NULL,
    completion_tokens   INT NOT NULL,
    cost_usd            NUMERIC(12,6) NOT NULL,
    latency_ms          INT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- audit log
-- Append-only AND tamper-evident: every row stores the hash of the previous row,
-- so editing or deleting history (even as a superuser bypassing the trigger)
-- breaks the chain and is detectable with app.verify_audit_chain().
CREATE SEQUENCE app.audit_log_seq;
CREATE TABLE app.audit_log (
    audit_id        BIGINT PRIMARY KEY,             -- assigned by the trigger, under the chain lock
    occurred_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor_id        UUID,
    actor_email     TEXT,
    action          TEXT NOT NULL,                  -- e.g. request.submitted, request.approved, extract.downloaded
    request_id      UUID,
    details         JSONB NOT NULL DEFAULT '{}',
    prev_hash       TEXT NOT NULL,
    row_hash        TEXT NOT NULL
);
CREATE INDEX ix_audit_request ON app.audit_log (request_id);

CREATE OR REPLACE FUNCTION app.audit_log_chain() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- Serialise writers so the chain has no forks.
    PERFORM pg_advisory_xact_lock(hashtext('app.audit_log'));
    -- Take the id under the lock so chain order == id order even with concurrent writers.
    NEW.audit_id := nextval('app.audit_log_seq');
    SELECT row_hash INTO NEW.prev_hash FROM app.audit_log ORDER BY audit_id DESC LIMIT 1;
    NEW.prev_hash := COALESCE(NEW.prev_hash, repeat('0', 64));
    NEW.row_hash := encode(sha256(convert_to(
        NEW.prev_hash || '|' || NEW.audit_id || '|' || extract(epoch FROM NEW.occurred_at) || '|' ||
        COALESCE(NEW.actor_id::text, '') || '|' || NEW.action || '|' ||
        COALESCE(NEW.request_id::text, '') || '|' || NEW.details::text, 'UTF8')), 'hex');
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION app.audit_log_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'app.audit_log is append-only (% blocked)', TG_OP;
END;
$$;

CREATE TRIGGER trg_audit_chain     BEFORE INSERT ON app.audit_log
    FOR EACH ROW EXECUTE FUNCTION app.audit_log_chain();
CREATE TRIGGER trg_audit_no_update BEFORE UPDATE OR DELETE ON app.audit_log
    FOR EACH ROW EXECUTE FUNCTION app.audit_log_immutable();
CREATE TRIGGER trg_audit_no_trunc  BEFORE TRUNCATE ON app.audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION app.audit_log_immutable();

-- Returns the first audit_id whose hash does not match, or NULL if the chain is intact.
CREATE OR REPLACE FUNCTION app.verify_audit_chain() RETURNS BIGINT LANGUAGE plpgsql AS $$
DECLARE
    r       RECORD;
    v_prev  TEXT := repeat('0', 64);
BEGIN
    FOR r IN SELECT * FROM app.audit_log ORDER BY audit_id LOOP
        IF r.prev_hash <> v_prev OR r.row_hash <> encode(sha256(convert_to(
               r.prev_hash || '|' || r.audit_id || '|' || extract(epoch FROM r.occurred_at) || '|' ||
               COALESCE(r.actor_id::text, '') || '|' || r.action || '|' ||
               COALESCE(r.request_id::text, '') || '|' || r.details::text, 'UTF8')), 'hex') THEN
            RETURN r.audit_id;
        END IF;
        v_prev := r.row_hash;
    END LOOP;
    RETURN NULL;
END;
$$;
