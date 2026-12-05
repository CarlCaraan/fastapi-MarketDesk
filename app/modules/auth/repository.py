from sqlalchemy import Connection, text


def owner_name(db: Connection):
    return db.execute(text('SELECT display_name FROM public.users WHERE id = 1')).scalar_one_or_none()


def insert_owner(db: Connection, display_name: str, pin_hash: str):
    return db.execute(text('''
        INSERT INTO public.users (id, display_name, pin_hash) VALUES (1, :name, :pin_hash)
        ON CONFLICT (id) DO NOTHING RETURNING pin_changed_at
    '''), {'name': display_name, 'pin_hash': pin_hash}).scalar_one_or_none()


def rename_owner(db: Connection, display_name: str):
    db.execute(text('UPDATE public.users SET display_name = :name WHERE id = 1'), {'name': display_name})


def lock_owner(db: Connection):
    """Read the owner and lock the attempt row until the transaction ends."""
    # Kunin muna ang lock. Pagkatapos ng paghihintay, bagong statement ang
    # magbabasa ng PIN hash para makita ang pinakahuling committed change.
    attempts = db.execute(text("""
        SELECT failed_attempts, blocked_until FROM auth.unlock_state
        WHERE id = 1 FOR UPDATE
    """)).mappings().one_or_none()
    if attempts is None:
        return None
    owner = db.execute(text("""
        SELECT display_name, pin_hash, pin_changed_at FROM public.users WHERE id = 1
    """)).mappings().one_or_none()
    return {**owner, **attempts} if owner is not None else None


def save_attempt(db: Connection, count, until):
    # Sa DB ang attempt count at cooldown para shared ito sa lahat ng sessions.
    db.execute(text("""
        UPDATE auth.unlock_state SET failed_attempts = :count, blocked_until = :until WHERE id = 1
    """), {"count": count, "until": until})


def insert_session(db: Connection, digest, expires, pin_changed_at):
    db.execute(text("DELETE FROM auth.sessions WHERE expires_at <= now()"))
    db.execute(text("""
        INSERT INTO auth.sessions (token_hash, user_id, expires_at, pin_changed_at)
        VALUES (:digest, 1, :expires, :pin_changed_at)
    """), {"digest": digest, "expires": expires, "pin_changed_at": pin_changed_at})


def find_session(db: Connection, digest: str):
    """A session must be unexpired and tied to the current PIN version."""
    # now() is fixed at transaction start; check expiry at this query instead.
    return db.execute(text("""
        SELECT u.display_name FROM auth.sessions s JOIN public.users u ON u.id = s.user_id
        WHERE s.token_hash = :digest AND s.expires_at > statement_timestamp()
          AND s.pin_changed_at = u.pin_changed_at
    """), {"digest": digest}).scalar_one_or_none()


def update_owner_pin(db: Connection, pin_hash: str) -> None:
    """Update only the hash and its version; caller handles session revocation."""
    db.execute(text("""
        UPDATE public.users SET pin_hash = :pin_hash, pin_changed_at = clock_timestamp()
        WHERE id = 1
    """), {"pin_hash": pin_hash})


def delete_owner_sessions(db: Connection) -> None:
    db.execute(text("DELETE FROM auth.sessions WHERE user_id = 1"))


def delete_session(db: Connection, digest: str):
    db.execute(text("DELETE FROM auth.sessions WHERE token_hash = :digest"), {"digest": digest})
