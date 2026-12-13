import os
import re
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from dotenv import dotenv_values
from pydantic import ValidationError

from app.core import database

from .schemas import SecContact, is_contact_email


_CONTACT_FILE = 'sec-contact.local.json'
_LEGACY_VAR = 'MARKETDESK_SEC_USER_AGENT'
# Legacy contact may be bare, after a descriptive label, or in a final <...>/(...) suffix.
_LEGACY_CONTACT = re.compile(r'(?:(?:[^@<>()]+ )?(?:<([^ <>]+)>|\(([^ ()]+)\))|(?:[^@<>()]+ )?([^ <>]+))')
_FILE_LOCK = Lock()


class ContactUnavailable(Exception):
    """The local setting could not be read or saved safely."""


def _legacy_email() -> str | None:
    value = os.getenv(_LEGACY_VAR) or dotenv_values(database.ENV_FILE, interpolate=False).get(_LEGACY_VAR)
    if not value or not all(' ' <= char <= '~' for char in value):
        return None
    match = _LEGACY_CONTACT.fullmatch(value.strip(' '))
    if match and value.count('@') == 1:
        candidate = next(part for part in match.groups() if part is not None)
        if is_contact_email(candidate):
            return candidate
    return None


def load_sec_contact() -> SecContact:
    try:
        with _FILE_LOCK:
            try:
                raw = database.ENV_FILE.with_name(_CONTACT_FILE).read_bytes()
            except FileNotFoundError:
                return SecContact(email=_legacy_email())
        return SecContact.model_validate_json(raw)
    except (OSError, UnicodeError, ValidationError):
        # Do not fall back to the legacy address if a saved preference cannot be read.
        raise ContactUnavailable from None


def save_sec_contact(contact: SecContact) -> None:
    target = database.ENV_FILE.with_name(_CONTACT_FILE)
    temporary = None
    try:
        with NamedTemporaryFile(mode='wb', dir=target.parent, prefix='.sec-contact-', suffix='.tmp', delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(contact.model_dump_json().encode('ascii'))
        with _FILE_LOCK:
            os.replace(temporary, target)
    except OSError:
        raise ContactUnavailable from None
    finally:
        if temporary is not None:
            with suppress(OSError):
                temporary.unlink()
