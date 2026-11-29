-- Run as a PostgreSQL administrator in marketdesk after 001_auth.sql.
-- This is safe to re-run and does not change the PIN or any stored data.
BEGIN;
GRANT UPDATE (pin_hash, pin_changed_at) ON public.users TO marketdesk_app;
COMMIT;
