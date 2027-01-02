-- Run as an administrator after 016_alpaca_credentials.sql. Google Drive backup and sync, and saved news.
BEGIN;
-- The Google token and the sync key are encrypted by Windows for the current user, as the Alpaca keys are.
-- state has this installation's ID and what it knew after its last sync.
CREATE TABLE IF NOT EXISTS settings.drive_sync (
    id smallint PRIMARY KEY CHECK (id = 1),
    token_ciphertext bytea,
    key_ciphertext bytea,
    state jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(state) = 'object')
);
REVOKE ALL ON TABLE settings.drive_sync FROM PUBLIC;
INSERT INTO settings.drive_sync (id) VALUES (1) ON CONFLICT DO NOTHING;
GRANT SELECT, UPDATE (token_ciphertext, key_ciphertext, state) ON settings.drive_sync TO marketdesk_app;

-- Saved news was in the browser before, where it could not sync or be backed up.
CREATE TABLE IF NOT EXISTS settings.saved_news (
    url text PRIMARY KEY CHECK (url ~ '^https?://'),
    title text NOT NULL,
    source text NOT NULL,
    published_at timestamptz NOT NULL,
    summary text NOT NULL,
    saved_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON TABLE settings.saved_news FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON settings.saved_news TO marketdesk_app;

-- A target that was removed on another device is removed here too.
GRANT DELETE ON portfolio.target TO marketdesk_app;
COMMIT;
