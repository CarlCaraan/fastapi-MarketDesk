from sqlalchemy import Connection, text


def lock_owner(db: Connection):
    return db.execute(text("""
        SELECT u.display_name, u.pin_hash, u.pin_changed_at,
               s.failed_attempts, s.blocked_until
        FROM auth.unlock_state s JOIN public.users u ON u.id = s.id
        WHERE s.id = 1 FOR UPDATE OF s
    """)).mappings().one_or_none()


def save_attempt(db: Connection, count, until):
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
    return db.execute(text("""
        SELECT u.display_name FROM auth.sessions s JOIN public.users u ON u.id = s.user_id
        WHERE s.token_hash = :digest AND s.expires_at > now()
          AND s.pin_changed_at = u.pin_changed_at
    """), {"digest": digest}).scalar_one_or_none()


def delete_session(db: Connection, digest: str):
    db.execute(text("DELETE FROM auth.sessions WHERE token_hash = :digest"), {"digest": digest})
