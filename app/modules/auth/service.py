import math
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from secrets import token_urlsafe

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from app.core.database import get_engine
from . import repository

SESSION_SECONDS = 8 * 60 * 60
MAX_ATTEMPTS = 5
COOLDOWN = timedelta(minutes=5)
_hasher = PasswordHasher()


class InvalidPin(Exception):
    pass


class OwnerUnavailable(Exception):
    pass


class UnlockBlocked(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


def _digest(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def unlock(pin: str) -> tuple[str, str]:
    with get_engine().begin() as db:
        owner = repository.lock_owner(db)
        if owner is None:
            raise OwnerUnavailable
        now = datetime.now(timezone.utc)
        until = owner['blocked_until']
        if until and until > now:
            raise UnlockBlocked(math.ceil((until - now).total_seconds()))
        try:
            _hasher.verify(owner['pin_hash'], pin)
        except VerifyMismatchError:
            failures = 1 if until else owner['failed_attempts'] + 1
            blocked = failures >= MAX_ATTEMPTS
            repository.save_attempt(db, failures, now + COOLDOWN if blocked else None)
        else:
            repository.save_attempt(db, 0, None)
            token = token_urlsafe(32)
            repository.insert_session(db, _digest(token), now + timedelta(seconds=SESSION_SECONDS), owner['pin_changed_at'])
            return token, owner['display_name']
    # Commit failed attempts before signalling them to HTTP.
    if blocked:
        raise UnlockBlocked(int(COOLDOWN.total_seconds()))
    raise InvalidPin


def get_session(token: str | None) -> str | None:
    if not token or len(token) != 43:
        return None
    with get_engine().connect() as db:
        return repository.find_session(db, _digest(token))


def logout(token: str | None) -> None:
    if token and len(token) == 43:
        with get_engine().begin() as db:
            repository.delete_session(db, _digest(token))
