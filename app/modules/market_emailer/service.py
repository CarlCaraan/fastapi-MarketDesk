from sqlalchemy import text

from app.core.database import get_engine
from .schemas import EmailerSettings


def load_settings():
    with get_engine().connect() as db:
        return db.execute(text("SELECT NULLIF(settings - 'watchlist', '{}'::jsonb) FROM public.market_emailer_settings WHERE id = 1")).scalar_one_or_none()


def save_settings(settings: EmailerSettings):
    # Iisang shared row: unang save ang insert, susunod ay update.
    with get_engine().begin() as db:
        return db.execute(text('''
            INSERT INTO public.market_emailer_settings (id, settings) VALUES (1, CAST(:settings AS jsonb))
            ON CONFLICT (id) DO UPDATE SET settings = market_emailer_settings.settings || EXCLUDED.settings
            RETURNING settings - 'watchlist'
        '''), {'settings': settings.model_dump_json()}).scalar_one()
