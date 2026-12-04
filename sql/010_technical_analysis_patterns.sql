-- Run as a PostgreSQL administrator in marketdesk.
BEGIN;

CREATE SCHEMA IF NOT EXISTS technical_analysis;
CREATE TABLE IF NOT EXISTS technical_analysis.patterns (
    id uuid PRIMARY KEY,
    name text NOT NULL,
    category text NOT NULL CHECK (category IN ('bullish', 'bearish')),
    image text NOT NULL,
    setup text NOT NULL DEFAULT '',
    confirmation text NOT NULL DEFAULT '',
    invalidation text NOT NULL DEFAULT '',
    reference text NOT NULL DEFAULT ''
);
GRANT USAGE ON SCHEMA technical_analysis TO marketdesk_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON technical_analysis.patterns TO marketdesk_app;

COMMIT;
