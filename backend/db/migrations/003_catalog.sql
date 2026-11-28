-- 003_catalog.sql
-- The heart of self-service: rich metadata lets non-technical users AND the LLM
-- assemble correct Query Specs without knowing SQL.
-- Business metadata is maintained as code (catalog/catalog.yaml) and loaded by dbtools.load_catalog.
-- Statistics (row counts, cardinality, samples, distinct values) are computed by
-- catalog.refresh_stats() straight from the warehouse.

CREATE TABLE catalog.domain (
    domain_id       SERIAL PRIMARY KEY,
    code            TEXT NOT NULL UNIQUE,           -- finance, payroll
    name            TEXT NOT NULL,
    description     TEXT NOT NULL
);

CREATE TABLE catalog.dataset (
    dataset_id          SERIAL PRIMARY KEY,
    domain_id           INT NOT NULL REFERENCES catalog.domain(domain_id),
    code                TEXT NOT NULL UNIQUE,       -- the name the Query Spec uses, e.g. invoices
    name                TEXT NOT NULL,
    description         TEXT NOT NULL,
    physical_schema     TEXT NOT NULL,
    physical_table      TEXT NOT NULL,
    primary_key         TEXT NOT NULL,
    source_system       TEXT NOT NULL,
    refresh_frequency   TEXT NOT NULL,
    owner               TEXT NOT NULL,
    sensitivity_level   TEXT NOT NULL CHECK (sensitivity_level IN ('internal', 'confidential', 'restricted')),
    default_date_column TEXT,                       -- used when a time range does not name a column
    row_count           BIGINT,
    stats_refreshed_at  TIMESTAMPTZ,
    UNIQUE (physical_schema, physical_table)
);

CREATE TABLE catalog.column_meta (
    column_id             SERIAL PRIMARY KEY,
    dataset_id            INT NOT NULL REFERENCES catalog.dataset(dataset_id) ON DELETE CASCADE,
    name                  TEXT NOT NULL,            -- physical column name
    display_name          TEXT NOT NULL,
    business_description  TEXT NOT NULL,
    data_type             TEXT NOT NULL,            -- read from information_schema at load time
    ordinal               INT NOT NULL,
    is_dimension          BOOLEAN NOT NULL DEFAULT FALSE,   -- categorical; filter by equality / IN
    is_measure            BOOLEAN NOT NULL DEFAULT FALSE,   -- numeric amount; filter by range
    is_date               BOOLEAN NOT NULL DEFAULT FALSE,   -- usable as a time_range column
    is_pii                BOOLEAN NOT NULL DEFAULT FALSE,   -- masked unless the user holds a PII entitlement
    is_identifier         BOOLEAN NOT NULL DEFAULT FALSE,   -- high-cardinality id: validated by format_regex
    format_regex          TEXT,
    unit                  TEXT,                     -- INR, %, days
    synonyms              TEXT[] NOT NULL DEFAULT '{}',     -- words business users actually say
    cardinality           BIGINT,
    null_fraction         REAL,
    sample_values         JSONB,                    -- PII samples are stored masked
    UNIQUE (dataset_id, name),
    CHECK (NOT (is_dimension AND is_measure))
);

-- Distinct values of low-cardinality, non-PII dimension columns.
-- Powers filter autocomplete and deterministic filter verification (Step 5).
CREATE TABLE catalog.distinct_value (
    column_id       INT NOT NULL REFERENCES catalog.column_meta(column_id) ON DELETE CASCADE,
    value           TEXT NOT NULL,
    frequency       BIGINT NOT NULL,
    PRIMARY KEY (column_id, value)
);
CREATE INDEX ix_distinct_value_trgm ON catalog.distinct_value USING gin (value gin_trgm_ops);

-- Curated joins. Only many_to_one joins are allowed in Query Specs (prevents row fan-out).
CREATE TABLE catalog.join_definition (
    join_id             SERIAL PRIMARY KEY,
    from_dataset_id     INT NOT NULL REFERENCES catalog.dataset(dataset_id) ON DELETE CASCADE,
    to_dataset_id       INT NOT NULL REFERENCES catalog.dataset(dataset_id) ON DELETE CASCADE,
    from_column         TEXT NOT NULL,
    to_column           TEXT NOT NULL,
    cardinality         TEXT NOT NULL CHECK (cardinality IN ('many_to_one', 'one_to_one', 'one_to_many')),
    description         TEXT NOT NULL,
    UNIQUE (from_dataset_id, to_dataset_id, from_column)
);

-- Embeddings over dataset/column descriptions. The model is part of the key so a
-- provider switch never mixes vectors from different models.
CREATE TABLE catalog.embedding (
    embedding_id    SERIAL PRIMARY KEY,
    object_type     TEXT NOT NULL CHECK (object_type IN ('dataset', 'column')),
    object_id       INT NOT NULL,
    model           TEXT NOT NULL,
    content         TEXT NOT NULL,                  -- the exact text that was embedded
    embedding       vector(1536) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (object_type, object_id, model)
);
CREATE INDEX ix_embedding_hnsw ON catalog.embedding USING hnsw (embedding vector_cosine_ops);

CREATE TABLE catalog.metadata_history (
    history_id      BIGSERIAL PRIMARY KEY,
    object_type     TEXT NOT NULL,
    object_key      TEXT NOT NULL,
    change          JSONB NOT NULL,
    changed_by      TEXT NOT NULL,
    changed_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- stats refresh
-- Computes row counts, cardinality, null fraction, sample values and distinct values
-- for every catalogued column. Safe to re-run (scheduled job later).
-- Rules:
--   * PII columns: samples are masked, distinct values are never stored.
--   * Identifier columns and dimensions above p_max_distinct: no distinct values (validated by format).
CREATE OR REPLACE FUNCTION catalog.refresh_stats(p_max_distinct INT DEFAULT 500)
RETURNS TABLE (dataset_code TEXT, row_count BIGINT, columns_profiled INT, distinct_values_stored BIGINT)
LANGUAGE plpgsql AS $$
DECLARE
    d        RECORD;
    c        RECORD;
    v_rows   BIGINT;
    v_card   BIGINT;
    v_nulls  BIGINT;
    v_sample JSONB;
    v_cols   INT;
    v_dv     BIGINT;
BEGIN
    FOR d IN SELECT * FROM catalog.dataset ORDER BY dataset_id LOOP
        EXECUTE format('SELECT count(*) FROM %I.%I', d.physical_schema, d.physical_table) INTO v_rows;
        UPDATE catalog.dataset SET row_count = v_rows, stats_refreshed_at = now()
         WHERE dataset_id = d.dataset_id;
        v_cols := 0;
        v_dv := 0;

        FOR c IN SELECT * FROM catalog.column_meta WHERE dataset_id = d.dataset_id ORDER BY ordinal LOOP
            EXECUTE format('SELECT count(DISTINCT %1$I), count(*) FILTER (WHERE %1$I IS NULL) FROM %2$I.%3$I',
                           c.name, d.physical_schema, d.physical_table)
               INTO v_card, v_nulls;

            IF c.is_pii THEN
                -- Masked, fixed-length samples: never reveal value or length.
                EXECUTE format($q$SELECT jsonb_agg(left(v, 2) || '••••••') FROM (
                                    SELECT DISTINCT %1$I::text AS v FROM %2$I.%3$I
                                     WHERE %1$I IS NOT NULL LIMIT 3) s$q$,
                               c.name, d.physical_schema, d.physical_table)
                   INTO v_sample;
            ELSE
                EXECUTE format($q$SELECT jsonb_agg(v ORDER BY n DESC, v) FROM (
                                    SELECT %1$I::text AS v, count(*) AS n FROM %2$I.%3$I
                                     WHERE %1$I IS NOT NULL GROUP BY %1$I
                                     ORDER BY count(*) DESC, %1$I::text LIMIT 5) s$q$,
                               c.name, d.physical_schema, d.physical_table)
                   INTO v_sample;
            END IF;

            UPDATE catalog.column_meta
               SET cardinality   = v_card,
                   null_fraction = CASE WHEN v_rows = 0 THEN 0 ELSE v_nulls::real / v_rows END,
                   sample_values = COALESCE(v_sample, '[]'::jsonb)
             WHERE column_id = c.column_id;

            DELETE FROM catalog.distinct_value WHERE column_id = c.column_id;
            IF c.is_dimension AND NOT c.is_pii AND NOT c.is_identifier AND v_card <= p_max_distinct THEN
                EXECUTE format($q$INSERT INTO catalog.distinct_value (column_id, value, frequency)
                                  SELECT $1, %1$I::text, count(*) FROM %2$I.%3$I
                                   WHERE %1$I IS NOT NULL GROUP BY %1$I$q$,
                               c.name, d.physical_schema, d.physical_table)
                  USING c.column_id;
                v_dv := v_dv + v_card;
            END IF;
            v_cols := v_cols + 1;
        END LOOP;

        dataset_code := d.code;
        row_count := v_rows;
        columns_profiled := v_cols;
        distinct_values_stored := v_dv;
        RETURN NEXT;
    END LOOP;
END;
$$;
