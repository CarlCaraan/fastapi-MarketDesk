-- Run as a PostgreSQL administrator in marketdesk (not the runtime role).
BEGIN;
CREATE SCHEMA IF NOT EXISTS portfolio;
CREATE TABLE IF NOT EXISTS portfolio.trades (
    broker_order_id text PRIMARY KEY,
    symbol text NOT NULL,
    side text NOT NULL CHECK (side IN ('buy', 'sell')),
    trade_date date NOT NULL,
    currency text NOT NULL CHECK (currency = 'USD'),
    quantity numeric NOT NULL CHECK (quantity > 0),
    price numeric NOT NULL CHECK (price > 0),
    fees numeric NOT NULL CHECK (fees >= 0),
    gross numeric NOT NULL,
    net numeric NOT NULL CHECK (net = gross - fees),
    CHECK ((side = 'buy' AND net < 0) OR (side = 'sell' AND net > 0))
);
CREATE INDEX IF NOT EXISTS portfolio_trades_date_idx ON portfolio.trades (trade_date DESC);
GRANT USAGE ON SCHEMA portfolio TO marketdesk_app;
GRANT SELECT, INSERT ON portfolio.trades TO marketdesk_app;
COMMIT;
