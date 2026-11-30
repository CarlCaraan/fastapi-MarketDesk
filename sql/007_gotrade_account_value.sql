BEGIN;

CREATE TABLE IF NOT EXISTS portfolio.gotrade_account_value (
    id smallint PRIMARY KEY CHECK (id = 1),
    amount numeric(12, 2) CHECK (amount BETWEEN 0 AND 9999999999.99),
    currency text CHECK (currency IN ('USD', 'PHP')),
    CHECK ((amount IS NULL) = (currency IS NULL))
);

-- Keep one row even when unset so manual saves and withdrawals lock the same row.
INSERT INTO portfolio.gotrade_account_value (id) VALUES (1) ON CONFLICT DO NOTHING;
GRANT SELECT, UPDATE (amount, currency) ON portfolio.gotrade_account_value TO marketdesk_app;

-- NULL = not applied; 1 = applied to a USD snapshot; PHP stores the original reference rate.
ALTER TABLE portfolio.withdrawals ADD COLUMN IF NOT EXISTS applied_rate numeric(16, 8)
    CHECK (applied_rate > 0 AND applied_rate <= 1000000);

COMMIT;
