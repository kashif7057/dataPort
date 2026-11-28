-- 001_foundation.sql
-- Extensions and the four logical schemas. One Postgres engine, four schemas:
--   catalog   : metadata that makes self-service possible (datasets, columns, distinct values, joins, embeddings)
--   warehouse : the business data users extract (read-only to the extract role)
--   app       : application state and governance (users, requests, audit)
--   jobs      : background job queue (Postgres-only, SKIP LOCKED)

CREATE EXTENSION IF NOT EXISTS pg_trgm;   -- fuzzy matching for filter values ("Texs" -> "Texas")
CREATE EXTENSION IF NOT EXISTS vector;    -- pgvector, semantic search over catalog metadata

CREATE SCHEMA IF NOT EXISTS catalog;
CREATE SCHEMA IF NOT EXISTS warehouse;
CREATE SCHEMA IF NOT EXISTS app;
CREATE SCHEMA IF NOT EXISTS jobs;

COMMENT ON SCHEMA catalog   IS 'Metadata catalog: domains, datasets, columns, distinct values, join definitions, embeddings';
COMMENT ON SCHEMA warehouse IS 'Business data (seeded demo). Queried only through the read-only extract role';
COMMENT ON SCHEMA app       IS 'Application state and governance: users, access, extract requests, audit';
COMMENT ON SCHEMA jobs      IS 'Postgres-backed background job queue';
