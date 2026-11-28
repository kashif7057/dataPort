-- 008_delivery.sql
-- Extract delivery bookkeeping + the channel the worker LISTENs on.
ALTER TABLE app.extract_request
    ADD COLUMN download_count INT NOT NULL DEFAULT 0,
    ADD COLUMN last_downloaded_at TIMESTAMPTZ,
    ADD COLUMN started_at TIMESTAMPTZ;

-- Wake the worker the moment a job is queued (no busy polling of the database).
CREATE OR REPLACE FUNCTION jobs.notify_new_job() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_notify('dataport_jobs', NEW.job_id::text);
    RETURN NEW;
END;
$$;
CREATE TRIGGER trg_job_notify AFTER INSERT ON jobs.job FOR EACH ROW EXECUTE FUNCTION jobs.notify_new_job();
