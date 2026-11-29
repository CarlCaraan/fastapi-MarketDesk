"""Initialize the single MarketDesk owner from a local terminal."""

import re
import warnings
from getpass import GetPassWarning, getpass

from argon2 import PasswordHasher
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, URL
from sqlalchemy.exc import SQLAlchemyError


def hash_pin(pin: str) -> str:
    if re.fullmatch(r"[0-9]{6}", pin) is None:
        raise ValueError("Use exactly six digits (0–9).")
    return PasswordHasher().hash(pin)


def create_owner(engine: Engine, pin_hash: str) -> bool:
    """First-time setup lang: kapag may owner na, hindi papalitan ang existing PIN."""
    with engine.begin() as connection:
        result = connection.execute(
            text("""
                INSERT INTO public.users (id, display_name, pin_hash)
                VALUES (1, 'Carl', :pin_hash)
                ON CONFLICT (id) DO NOTHING
                RETURNING id
            """),
            {"pin_hash": pin_hash},
        )
        return result.scalar_one_or_none() is not None


def main() -> int:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            pin = getpass("New MarketDesk PIN (6 digits): ")
            if pin != getpass("Confirm MarketDesk PIN: "):
                print("PINs did not match. Nothing was saved.")
                return 1
            stored_hash = hash_pin(pin)
            password = getpass("Local PostgreSQL admin password (postgres): ")
    except ValueError as error:
        print(error)
        return 1
    except (GetPassWarning, EOFError, KeyboardInterrupt):
        print("\nSetup cancelled. Use an interactive local terminal.")
        return 1

    if not password:
        print("A PostgreSQL admin password is required. Nothing was saved.")
        return 1

    engine = create_engine(
        URL.create("postgresql+psycopg", username="postgres", password=password,
                   host="127.0.0.1", port=5432, database="marketdesk"),
        connect_args={"connect_timeout": 3},
        hide_parameters=True,
    )
    try:
        created = create_owner(engine, stored_hash)
    except SQLAlchemyError:
        print("PIN setup failed. Check the PostgreSQL admin credentials and public.users table.")
        return 1
    finally:
        engine.dispose()

    if not created:
        print("The owner PIN is already set. Nothing was changed.")
        return 1
    print("MarketDesk owner PIN initialized. Only its hash was saved.")
    return 0


# Hindi lalabas ang terminal prompts kapag in-import lang ng tests ang file.
if __name__ == "__main__":
    raise SystemExit(main())
