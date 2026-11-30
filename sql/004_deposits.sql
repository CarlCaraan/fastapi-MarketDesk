-- Apply as database administrator against marketdesk, after 002_portfolio.sql.
BEGIN;
CREATE TABLE IF NOT EXISTS portfolio.deposits (
    id uuid PRIMARY KEY,
    date date NOT NULL,
    amount_php numeric(12,2) NOT NULL CHECK (amount_php > 0),
    usd_php numeric NOT NULL CHECK (usd_php > 0),
    fx_date date NOT NULL CHECK (fx_date <= date),
    amount_usd numeric NOT NULL CHECK (amount_usd >= 0)
);
GRANT SELECT, INSERT, UPDATE, DELETE ON portfolio.deposits TO marketdesk_app;
COMMIT;
