-- Apply as PostgreSQL administrator to marketdesk; not as marketdesk_app.
BEGIN;
CREATE SCHEMA IF NOT EXISTS settings;
REVOKE ALL ON SCHEMA settings FROM PUBLIC;

-- No row means legacy opt-in can apply. A row with two NULLs disables it.
CREATE TABLE IF NOT EXISTS settings.alpaca_credentials (
    id smallint PRIMARY KEY CHECK (id = 1),
    key_ciphertext bytea,
    secret_ciphertext bytea,
    CHECK ((key_ciphertext IS NULL AND secret_ciphertext IS NULL) OR
           (key_ciphertext IS NOT NULL AND secret_ciphertext IS NOT NULL AND
            octet_length(key_ciphertext) > 0 AND octet_length(secret_ciphertext) > 0))
);
REVOKE ALL ON TABLE settings.alpaca_credentials FROM PUBLIC;
GRANT USAGE ON SCHEMA settings TO marketdesk_app;
GRANT SELECT, INSERT ON settings.alpaca_credentials TO marketdesk_app;
GRANT UPDATE (key_ciphertext, secret_ciphertext) ON settings.alpaca_credentials TO marketdesk_app;
COMMIT;
