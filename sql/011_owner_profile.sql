-- Run as administrator in marketdesk. Does not change the saved owner or PIN.
BEGIN;
GRANT INSERT (id, display_name, pin_hash), UPDATE (display_name) ON public.users TO marketdesk_app;
COMMIT;