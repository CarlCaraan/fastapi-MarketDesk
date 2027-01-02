"""Every record that syncs, as one dictionary, and the changes back into PostgreSQL.

A record has the same fields here and in MarketMind. Amounts are decimal strings. A pattern has the
SHA-256 of its picture in place of the picture.
"""
from base64 import b64decode, b64encode
from datetime import UTC, date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.modules.technical_analysis.defaults import is_system_default
from app.modules.technical_analysis.images import validate_image

# The table, its key, and its other columns.
SQL = {
    'trade': ('portfolio.trades', 'broker_order_id',
              ('symbol', 'side', 'trade_date', 'currency', 'quantity', 'price', 'fees', 'gross', 'net')),
    'deposit': ('portfolio.deposits', 'id', ('date', 'amount_php', 'usd_php', 'fx_date', 'amount_usd')),
    'withdrawal': ('portfolio.withdrawals', 'id', ('date', 'amount_usd', 'applied_rate')),
    'target': ('portfolio.target', 'id', ('amount', 'currency')),
    'expense': ('portfolio.expenses', 'id',
                ('start_date', 'description', 'amount', 'category', 'repeat', 'end_date')),
    'pattern': ('technical_analysis.patterns', 'id',
                ('name', 'category', 'image', 'setup', 'confirmation', 'invalidation', 'reference')),
    'news': ('settings.saved_news', 'url', ('title', 'source', 'published_at', 'summary', 'saved_at')),
}
DATES = {'trade_date', 'date', 'fx_date', 'start_date', 'end_date'}
TIMES = {'published_at', 'saved_at'}
NUMBERS = {'quantity', 'price', 'fees', 'gross', 'net', 'amount', 'amount_php', 'usd_php', 'amount_usd', 'applied_rate'}
PICTURES = {b'\x89PNG': 'png', b'\xff\xd8\xff': 'jpeg', b'RIFF': 'webp'}


class WrongRecord(ValueError):
    """A record of another device that cannot be saved here."""


def read(db: Connection) -> tuple[dict[str, dict], dict[str, bytes]]:
    """The records, and the pictures by their SHA-256."""
    records, pictures = {}, {}
    for table, (name, key, columns) in SQL.items():
        for row in db.execute(text(f'SELECT {key}, {", ".join(columns)} FROM {name}')).mappings():
            if table == 'pattern' and is_system_default(row['id']):
                continue
            value = {column: _plain(row[column]) for column in columns}
            if table == 'pattern':
                picture = b64decode(row['image'].partition(',')[2])
                value['image'] = picture_name(picture)
                pictures[value['image']] = picture
            records[f'{table}/{row[key]}'] = value
    account = db.execute(text('SELECT amount, currency FROM portfolio.gotrade_account_value WHERE id = 1')).mappings().one()
    if account['amount'] is not None:
        records['value/1'] = {name: _plain(value) for name, value in account.items()}
    emailer = dict(_emailer(db))
    for symbol in emailer.pop('watchlist', None) or []:
        records[f'watch/{symbol}'] = {}
    if emailer:
        records['emailer/1'] = emailer
    return records, pictures


def write(db: Connection, changes: dict[str, dict | None], pictures: dict[str, bytes]) -> None:
    """Write all changes or raise. The caller owns the transaction, and a trade is only ever added."""
    emailer = dict(_emailer(db))
    watchlist = set(emailer.pop('watchlist', None) or [])
    before = dict(emailer), set(watchlist)
    for path, value in changes.items():
        table, _, key = path.partition('/')
        if table == 'watch':
            (watchlist.discard if value is None else watchlist.add)(key)
        elif table == 'emailer':
            emailer = value or {}
        elif table == 'value':
            db.execute(text('UPDATE portfolio.gotrade_account_value SET amount = :amount, currency = :currency WHERE id = 1'),
                       {name: (value or {}).get(name) for name in ('amount', 'currency')})
        else:
            _write_row(db, table, key, value, pictures)
    if (emailer, watchlist) != before:
        db.execute(text('''
            INSERT INTO public.market_emailer_settings (id, settings) VALUES (1, CAST(:settings AS jsonb))
            ON CONFLICT (id) DO UPDATE SET settings = EXCLUDED.settings
        '''), {'settings': json.dumps({**emailer, **({'watchlist': sorted(watchlist)} if watchlist else {})})})


def _write_row(db, table, key, value, pictures):
    name, key_column, columns = SQL[table]
    if table in ('deposit', 'withdrawal', 'expense', 'pattern'):
        try:
            key = UUID(key)
        except ValueError:
            raise WrongRecord(table) from None
    if table == 'pattern' and is_system_default(key):
        raise WrongRecord(table)
    if value is None:
        if table == 'trade':
            raise WrongRecord(table)
        db.execute(text(f'DELETE FROM {name} WHERE {key_column} = :key'), {'key': key})
        return
    if set(value) != set(columns):
        raise WrongRecord(table)
    fields = {column: _typed(column, value[column]) for column in columns}
    if table == 'pattern':
        fields['image'] = _data_url(pictures.get(value['image'], b''), value['image'])
    update = 'ON CONFLICT DO NOTHING' if table == 'trade' else (
        f'ON CONFLICT ({key_column}) DO UPDATE SET ' + ', '.join(f'{column} = EXCLUDED.{column}' for column in columns))
    db.execute(text(f'INSERT INTO {name} ({key_column}, {", ".join(columns)}) '
                    f'VALUES (:key, {", ".join(":" + column for column in columns)}) {update}'), {'key': key, **fields})


def picture_name(picture: bytes) -> str:
    return sha256(picture).hexdigest()


def _emailer(db):
    return db.execute(text('SELECT settings FROM public.market_emailer_settings WHERE id = 1')).scalar_one_or_none() or {}


def _plain(value):
    if isinstance(value, Decimal):
        amount = format(value, 'f')
        return amount.rstrip('0').rstrip('.') if '.' in amount else amount
    if isinstance(value, datetime):
        return time_text(value)
    return value.isoformat() if isinstance(value, date) else value


def time_text(value: datetime) -> str:
    """As Java writes an instant in milliseconds: no fraction when it is zero."""
    value = value.astimezone(UTC)
    return value.isoformat(timespec='milliseconds').replace('+00:00', 'Z').replace('.000Z', 'Z')


def _typed(column, value):
    try:
        if value is None or not isinstance(value, str):
            if value is not None or column not in ('end_date', 'applied_rate'):
                raise ValueError
            return None
        if '\x00' in value:
            raise ValueError
        if column in DATES:
            return date.fromisoformat(value)
        if column in TIMES:
            moment = datetime.fromisoformat(value)
            if moment.tzinfo is None:
                raise ValueError
            return moment
        if column in NUMBERS:
            amount = Decimal(value)
            if not amount.is_finite():
                raise ValueError
            return amount
        return value
    except (ValueError, ArithmeticError):
        raise WrongRecord(column) from None


def _data_url(picture: bytes, name: str) -> str:
    kind = next((kind for start, kind in PICTURES.items() if picture.startswith(start)), None)
    if kind is None or picture_name(picture) != name:
        raise WrongRecord('image')
    data_url = f'data:image/{kind};base64,' + b64encode(picture).decode('ascii')
    try:
        validate_image(data_url)
    except ValueError:
        raise WrongRecord('image') from None
    return data_url
