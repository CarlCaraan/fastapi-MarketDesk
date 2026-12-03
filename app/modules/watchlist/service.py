import json

from sqlalchemy import text

from app.core.database import get_engine


def load_watchlist() -> list[str]:
    with get_engine().connect() as db:
        return db.execute(text("SELECT settings -> 'watchlist' FROM public.market_emailer_settings WHERE id = 1")).scalar_one_or_none() or []


def save_watchlist(symbols: list[str]) -> list[str]:
    # Merge only the watchlist key to preserve existing email preferences.
    with get_engine().begin() as db:
        return db.execute(text('''
            INSERT INTO public.market_emailer_settings (id, settings)
            VALUES (1, jsonb_build_object('watchlist', CAST(:symbols AS jsonb)))
            ON CONFLICT (id) DO UPDATE SET settings = market_emailer_settings.settings || EXCLUDED.settings
            RETURNING settings -> 'watchlist'
        '''), {'symbols': json.dumps(symbols)}).scalar_one()