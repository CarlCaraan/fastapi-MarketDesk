-- Run as PostgreSQL administrator in marketdesk after 002_portfolio.sql.
BEGIN;
CREATE TABLE IF NOT EXISTS portfolio.expenses (
    id uuid PRIMARY KEY,
    start_date date NOT NULL,
    description text NOT NULL CHECK (char_length(btrim(description)) BETWEEN 1 AND 255),
    amount numeric(12,2) NOT NULL CHECK (amount > 0 AND amount <> 'NaN'::numeric),
    category text NOT NULL CHECK (category IN ('Food', 'Transport', 'Bills', 'Shopping', 'Other')),
    repeat text NOT NULL CHECK (repeat IN ('none', 'daily', 'weekly', 'monthly', 'quarterly', 'yearly')),
    end_date date CHECK (end_date >= start_date)
);
CREATE INDEX IF NOT EXISTS expenses_start_date_idx ON portfolio.expenses (start_date);
GRANT SELECT, INSERT, DELETE ON portfolio.expenses TO marketdesk_app;
COMMIT;
