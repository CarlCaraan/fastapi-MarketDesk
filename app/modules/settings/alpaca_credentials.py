"""Resolve the stored Alpaca preference without caching credentials or contacting Alpaca."""
import os

import dotenv
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core import database, dpapi
from .schemas import is_alpaca_header_value

# Stable, field-specific DPAPI context labels (not encryption keys).
_KEY_CONTEXT = b'MarketDesk:Alpaca:key-id:v1'
_SECRET_CONTEXT = b'MarketDesk:Alpaca:secret-key:v1'
_READ = text('''
    SELECT key_ciphertext, secret_ciphertext FROM settings.alpaca_credentials WHERE id = 1
''')
_WRITE = text('''
    INSERT INTO settings.alpaca_credentials (id, key_ciphertext, secret_ciphertext)
    VALUES (1, :key, :secret)
    ON CONFLICT (id) DO UPDATE SET key_ciphertext = EXCLUDED.key_ciphertext,
                                 secret_ciphertext = EXCLUDED.secret_ciphertext
''')


class CredentialsUnavailable(Exception):
    """Persistence or DPAPI failed; never use legacy credentials in this state."""


def _read_preference():
    with database.get_engine().connect() as db:
        return db.execute(_READ).one_or_none()


def _legacy_credentials() -> tuple[str, str] | None:
    settings = dotenv.dotenv_values(database.ENV_FILE, interpolate=False)
    key = (os.environ.get('MARKETDESK_ALPACA_KEY_ID', settings.get('MARKETDESK_ALPACA_KEY_ID')) or '').strip()
    secret = (os.environ.get('MARKETDESK_ALPACA_SECRET_KEY', settings.get('MARKETDESK_ALPACA_SECRET_KEY')) or '').strip()
    return (key, secret) if is_alpaca_header_value(key) and is_alpaca_header_value(secret) else None


def load_credentials() -> tuple[str, str] | None:
    try:
        row = _read_preference()
        if row is None:
            return _legacy_credentials()
        key_blob, secret_blob = row
        if key_blob is None and secret_blob is None:
            return None
        key = dpapi.decrypt(key_blob, _KEY_CONTEXT).decode('ascii')
        secret = dpapi.decrypt(secret_blob, _SECRET_CONTEXT).decode('ascii')
        if not (is_alpaca_header_value(key) and is_alpaca_header_value(secret)):
            raise CredentialsUnavailable
        return key, secret
    except (SQLAlchemyError, OSError, ValueError, TypeError):
        raise CredentialsUnavailable from None


def _write_preference(key: bytes | None, secret: bytes | None) -> None:
    with database.get_engine().begin() as db:
        db.execute(_WRITE, {'key': key, 'secret': secret})


def save_credentials(key: str, secret: str) -> None:
    try:
        _write_preference(dpapi.encrypt(key.encode('ascii'), _KEY_CONTEXT),
                          dpapi.encrypt(secret.encode('ascii'), _SECRET_CONTEXT))
    except (SQLAlchemyError, OSError, ValueError):
        raise CredentialsUnavailable from None


def remove_credentials() -> None:
    try:
        _write_preference(None, None)
    except (SQLAlchemyError, OSError, ValueError):
        raise CredentialsUnavailable from None
