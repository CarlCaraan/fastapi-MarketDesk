import math
from datetime import datetime, timedelta, timezone
from hmac import digest
from secrets import token_bytes, token_urlsafe

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from app.core.database import get_engine
from . import repository

SESSION_SECONDS = 8 * 60 * 60
MAX_ATTEMPTS = 5
COOLDOWN = timedelta(minutes=5)
_hasher = PasswordHasher()
# Local single-process app: bagong key tuwing start, kaya invalid na ang lumang sessions.
_session_key = token_bytes(32)


class InvalidPin(Exception):
    pass


class SessionExpired(Exception):
    pass


class UnchangedPin(Exception):
    pass


class OwnerUnavailable(Exception):
    pass


class OwnerAlreadyConfigured(Exception):
    pass


def owner_name() -> str | None:
    with get_engine().connect() as db:
        return repository.owner_name(db)


def setup_owner(display_name: str, pin: str) -> tuple[str, str]:
    if owner_name() is not None:
        raise OwnerAlreadyConfigured
    pin_hash = _hasher.hash(pin)
    with get_engine().begin() as db:
        # The singleton ID and ON CONFLICT prevent a competing setup from replacing the owner.
        version = repository.insert_owner(db, display_name, pin_hash)
        if version is None:
            raise OwnerAlreadyConfigured
        repository.save_attempt(db, 0, None)
        token = token_urlsafe(32)
        expires = datetime.now(timezone.utc) + timedelta(seconds=SESSION_SECONDS)
        repository.insert_session(db, _digest(token), expires, version)
    return token, display_name


def rename_owner(token: str | None, display_name: str) -> str:
    if not token or len(token) != 43:
        raise SessionExpired
    with get_engine().begin() as db:
        if repository.lock_owner(db) is None or repository.find_session(db, _digest(token)) is None:
            raise SessionExpired
        repository.rename_owner(db, display_name)
    return display_name


class UnlockBlocked(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


def _digest(token: str) -> str:
    # Digest ang sine-save sa DB; opaque token lang ang nasa browser cookie.
    return digest(_session_key, token.encode(), 'sha256').hex()


def _verify_attempt(db, owner, pin: str):
    """Return a failure for the caller to raise only after database commit."""
    now = datetime.now(timezone.utc)
    until = owner['blocked_until']
    if until and until > now:
        raise UnlockBlocked(math.ceil((until - now).total_seconds()))
    # I-compare sa hash; hindi kailangang i-store o i-unhash ang PIN.
    try:
        _hasher.verify(owner['pin_hash'], pin)
    except VerifyMismatchError:
        # After a cooldown expires, the next failure counts as attempt one.
        failures = 1 if until else owner['failed_attempts'] + 1
        blocked = failures >= MAX_ATTEMPTS
        repository.save_attempt(db, failures, now + COOLDOWN if blocked else None)
        return UnlockBlocked(int(COOLDOWN.total_seconds())) if blocked else InvalidPin()
    return None


def unlock(pin: str) -> tuple[str, str]:
    """Verify the PIN and issue an opaque token, storing only its digest."""
    with get_engine().begin() as db:
        owner = repository.lock_owner(db)
        if owner is None:
            raise OwnerUnavailable
        failure = _verify_attempt(db, owner, pin)
        if failure is None:
            repository.save_attempt(db, 0, None)
            token = token_urlsafe(32)
            expires = datetime.now(timezone.utc) + timedelta(seconds=SESSION_SECONDS)
            repository.insert_session(db, _digest(token), expires, owner['pin_changed_at'])
            return token, owner['display_name']
    # Raising inside `begin()` would roll back the failed-attempt counter.
    raise failure


def change_pin(token: str | None, current_pin: str, new_pin: str) -> None:
    """Re-authenticate, replace the PIN hash, and sign out every session."""
    if not token or len(token) != 43:
        raise SessionExpired
    with get_engine().begin() as db:
        # Use the same lock as unlock; check the session *after* taking it so
        # a concurrent PIN change cannot leave a stale token authorized.
        owner = repository.lock_owner(db)
        if owner is None or repository.find_session(db, _digest(token)) is None:
            raise SessionExpired
        failure = _verify_attempt(db, owner, current_pin)
        if failure is None:
            if current_pin == new_pin:
                raise UnchangedPin
            # Hash update, reset and session revocation succeed or roll back together.
            repository.update_owner_pin(db, _hasher.hash(new_pin))
            repository.save_attempt(db, 0, None)
            repository.delete_owner_sessions(db)
            return
    raise failure


def get_session(token: str | None) -> str | None:
    """I-convert ang cookie token sa digest para mahanap ang active session."""
    if not token or len(token) != 43:
        return None
    with get_engine().connect() as db:
        return repository.find_session(db, _digest(token))


def logout(token: str | None) -> None:
    # Burahin ang session sa DB para hindi na magamit ang lumang cookie.
    if token and len(token) == 43:
        with get_engine().begin() as db:
            repository.delete_session(db, _digest(token))
