-- Run as PostgreSQL administrator in marketdesk after 014_expense_cutoff.sql.
BEGIN;
GRANT UPDATE (start_date, description, amount, category, repeat, end_date)
    ON portfolio.expenses TO marketdesk_app;
COMMIT;
