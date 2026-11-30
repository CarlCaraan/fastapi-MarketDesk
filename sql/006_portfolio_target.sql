BEGIN;

-- One shared target for the local single-owner workspace.
CREATE TABLE IF NOT EXISTS portfolio.target (
    id smallint PRIMARY KEY CHECK (id = 1),
    amount numeric(12, 2) NOT NULL CHECK (amount > 0 AND amount <= 1000000000),
    currency text NOT NULL CHECK (currency IN ('PHP', 'USD'))
);

GRANT SELECT, INSERT, UPDATE ON portfolio.target TO marketdesk_app;

COMMIT;
