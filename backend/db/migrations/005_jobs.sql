-- 005_jobs.sql
-- Postgres-only job queue. Workers claim jobs with FOR UPDATE SKIP LOCKED, so any
-- number of workers can poll the same table without double-processing a job.

CREATE TABLE jobs.job (
    job_id          BIGSERIAL PRIMARY KEY,
    kind            TEXT NOT NULL,                  -- e.g. run_extract, send_email, refresh_stats
    payload         JSONB NOT NULL DEFAULT '{}',
    status          TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'failed')),
    priority        INT NOT NULL DEFAULT 0,
    attempts        INT NOT NULL DEFAULT 0,
    max_attempts    INT NOT NULL DEFAULT 3,
    run_after       TIMESTAMPTZ NOT NULL DEFAULT now(),
    locked_at       TIMESTAMPTZ,
    locked_by       TEXT,
    last_error      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at     TIMESTAMPTZ
);
CREATE INDEX ix_job_ready ON jobs.job (priority DESC, job_id) WHERE status = 'queued';

-- Claim the next ready job for a worker (returns zero or one row).
CREATE OR REPLACE FUNCTION jobs.claim_next(p_worker TEXT)
RETURNS SETOF jobs.job LANGUAGE sql AS $$
    UPDATE jobs.job j
       SET status = 'running', locked_at = now(), locked_by = p_worker, attempts = j.attempts + 1
     WHERE j.job_id = (
             SELECT job_id FROM jobs.job
              WHERE status = 'queued' AND run_after <= now()
              ORDER BY priority DESC, job_id
              FOR UPDATE SKIP LOCKED
              LIMIT 1)
    RETURNING j.*;
$$;

-- Put jobs whose worker died (running too long) back in the queue, or fail them
-- once max_attempts is reached.
CREATE OR REPLACE FUNCTION jobs.requeue_stale(p_timeout INTERVAL DEFAULT interval '15 minutes')
RETURNS INT LANGUAGE sql AS $$
    WITH stale AS (
        UPDATE jobs.job
           SET status = CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'queued' END,
               last_error = 'worker timed out',
               locked_at = NULL, locked_by = NULL,
               finished_at = CASE WHEN attempts >= max_attempts THEN now() END
         WHERE status = 'running' AND locked_at < now() - p_timeout
        RETURNING 1)
    SELECT count(*)::int FROM stale;
$$;
