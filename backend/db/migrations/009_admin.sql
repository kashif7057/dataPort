-- 009_admin.sql
-- Requests for NEW data (a dataset that isn't in the catalog yet). Users raise them,
-- platform admins triage them. Separate from extract requests on purpose.
CREATE TABLE app.dataset_request (
    dataset_request_id  BIGSERIAL PRIMARY KEY,
    requested_by        UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
    domain_id           INT REFERENCES catalog.domain(domain_id),
    title               TEXT NOT NULL,
    description         TEXT NOT NULL,
    justification       TEXT,
    example_columns     TEXT,
    status              TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'in_progress', 'done', 'declined')),
    admin_note          TEXT,
    handled_by          UUID REFERENCES app.users(user_id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_dataset_request_status ON app.dataset_request (status, created_at DESC);

-- Platform admins manage metadata; they never read business data.
DELETE FROM app.pii_entitlement e USING app.users u WHERE e.user_id = u.user_id AND u.role = 'admin';
