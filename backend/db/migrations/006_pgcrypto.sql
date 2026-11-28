-- 006_pgcrypto.sql
-- HMAC for PII masking: 'pii_' || substr(encode(hmac(value, key, 'sha256'), 'hex'), 1, 16)
-- The key is supplied per session (SET LOCAL dataport.pii_key) and never stored in SQL text.
CREATE EXTENSION IF NOT EXISTS pgcrypto;
