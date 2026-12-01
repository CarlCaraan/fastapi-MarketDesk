-- Run as a PostgreSQL administrator after 002_portfolio.sql.
BEGIN;

CREATE TABLE IF NOT EXISTS portfolio.report_history (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    action text NOT NULL CHECK (action IN ('scan', 'import')),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    files_scanned integer NOT NULL CHECK (files_scanned >= 0),
    imported integer NOT NULL CHECK (imported >= 0),
    CHECK (action = 'import' OR imported = 0)
);
GRANT SELECT, INSERT ON portfolio.report_history TO marketdesk_app;

COMMIT;