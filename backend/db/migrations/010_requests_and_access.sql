-- 010_requests_and_access.sql
-- New-data requests can now ask for a COLUMN in an existing dataset, not only a new dataset.
ALTER TABLE app.dataset_request
    ADD COLUMN kind TEXT NOT NULL DEFAULT 'dataset' CHECK (kind IN ('dataset', 'column')),
    ADD COLUMN dataset_id INT REFERENCES catalog.dataset(dataset_id);

ALTER TABLE app.dataset_request
    ADD CONSTRAINT dataset_request_column_needs_dataset CHECK (kind = 'dataset' OR dataset_id IS NOT NULL);
