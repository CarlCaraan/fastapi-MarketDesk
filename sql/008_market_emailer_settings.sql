BEGIN;

-- Iisang settings row para sa single-owner MarketDesk workspace.
CREATE TABLE IF NOT EXISTS public.market_emailer_settings (
    id smallint PRIMARY KEY CHECK (id = 1),
    settings jsonb NOT NULL CHECK (jsonb_typeof(settings) = 'object')
);
GRANT SELECT, INSERT, UPDATE ON public.market_emailer_settings TO marketdesk_app;

COMMIT;
