-- Run as postgres in marketdesk. Preserves the existing public.users table and PIN.
BEGIN;
CREATE SCHEMA IF NOT EXISTS auth;

CREATE TABLE IF NOT EXISTS auth.unlock_state (
    id SMALLINT PRIMARY KEY CHECK (id = 1),
    failed_attempts SMALLINT NOT NULL DEFAULT 0 CHECK (failed_attempts BETWEEN 0 AND 5),
    blocked_until TIMESTAMPTZ
);
INSERT INTO auth.unlock_state (id) VALUES (1) ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS auth.sessions (
    token_hash TEXT PRIMARY KEY,
    user_id SMALLINT NOT NULL REFERENCES public.users (id) ON DELETE CASCADE,
    expires_at TIMESTAMPTZ NOT NULL,
    pin_changed_at TIMESTAMPTZ NOT NULL
);

GRANT USAGE ON SCHEMA auth TO marketdesk_app;
GRANT SELECT, UPDATE (failed_attempts, blocked_until) ON auth.unlock_state TO marketdesk_app;
GRANT SELECT, INSERT, DELETE ON auth.sessions TO marketdesk_app;
COMMIT;
