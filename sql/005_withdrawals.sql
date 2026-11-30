-- Apply as administrator to marketdesk after 002_portfolio.sql.
BEGIN;
CREATE TABLE IF NOT EXISTS portfolio.withdrawals (
    id uuid PRIMARY KEY,
    date date NOT NULL,
    amount_usd numeric(12,2) NOT NULL CHECK (amount_usd > 0 AND amount_usd <= 1000000000)
);
GRANT SELECT, INSERT, UPDATE, DELETE ON portfolio.withdrawals TO marketdesk_app;
COMMIT;
