-- Fresh installs: run as administrator before 001_auth.sql. Creates no owner account.
BEGIN;
CREATE TABLE IF NOT EXISTS public.users (
    id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    display_name TEXT NOT NULL,
    pin_hash TEXT NOT NULL,
    pin_changed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
GRANT USAGE ON SCHEMA public TO marketdesk_app;
GRANT SELECT ON public.users TO marketdesk_app;
COMMIT;