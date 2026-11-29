import os
from functools import lru_cache
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, URL

# Hanapin ang .env sa backend root kahit sa ibang folder patakbuhin ang API.
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


# Isang cached engine bawat Python process; hindi query results ang naka-cache.
@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Gumawa ng reusable SQLAlchemy engine (connection pool), hindi bagong pool bawat request."""
    # Kapag parehong may value, environment variable ang nauuna kaysa .env.
    settings = {**dotenv_values(ENV_FILE), **os.environ}
    password = settings.get("DB_PASSWORD")
    if not password:
        raise ValueError("DB_PASSWORD is required")

    # Separate fields para tama ang handling ng special characters sa password.
    url = URL.create(
        "postgresql+psycopg",
        username=settings.get("DB_USER", "marketdesk_app"),
        password=password,
        host=settings.get("DB_HOST", "127.0.0.1"),
        port=int(settings.get("DB_PORT") or "5432"),
        database=settings.get("DB_NAME", "marketdesk"),
    )
    return create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 3}, hide_parameters=True)
