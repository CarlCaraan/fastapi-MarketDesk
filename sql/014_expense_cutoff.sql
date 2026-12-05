-- Run as PostgreSQL administrator after 012_expenses.sql.
BEGIN;
ALTER TABLE portfolio.expenses
    DROP CONSTRAINT IF EXISTS expenses_repeat_check,
    ADD CONSTRAINT expenses_repeat_check
        CHECK (repeat IN ('none', 'daily', 'weekly', 'semimonthly', 'monthly', 'quarterly', 'yearly'));
COMMIT;