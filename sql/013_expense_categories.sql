-- Run as PostgreSQL administrator after 012_expenses.sql.
BEGIN;
ALTER TABLE portfolio.expenses
    DROP CONSTRAINT IF EXISTS expenses_category_check,
    ADD CONSTRAINT expenses_category_check
        CHECK (category IN ('Food', 'Transport', 'Bills', 'Shopping', 'Loan', 'Rent', 'Other'));
COMMIT;
