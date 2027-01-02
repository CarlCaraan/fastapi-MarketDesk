"""One backup file of all records, in the same form as a backup of MarketMind, so each app can restore both."""
import json
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import Connection

from . import records
from .sealed import NeedsNewerApp, NotAFile

DB_VERSION = 1
# The tables of MarketMind, and their columns in order.
TABLES = {
    'account_value': ('id', 'amount', 'currency'),
    'app_settings': ('name', 'value'),
    'deposits': ('id', 'date', 'amount_php', 'usd_php', 'fx_date', 'amount_usd'),
    'emailer_settings': ('id', 'settings'),
    'expenses': ('id', 'start_date', 'description', 'amount', 'category', 'repeat', 'end_date'),
    'patterns': ('id', 'name', 'category', 'image', 'setup', 'confirmation', 'invalidation', 'reference'),
    'portfolio_target': ('id', 'amount', 'currency'),
    'report_history': ('id', 'action', 'occurred_at', 'files_scanned', 'imported'),
    'saved_news': ('url', 'title', 'source', 'published_at', 'summary', 'saved_at'),
    'trades': ('broker_order_id', 'symbol', 'side', 'trade_date', 'currency', 'quantity', 'price', 'fees', 'gross', 'net'),
    'watchlist': ('symbol',),
    'withdrawals': ('id', 'date', 'amount_usd', 'applied_rate'),
}
NAMES = {'value': 'account_value', 'deposit': 'deposits', 'emailer': 'emailer_settings', 'expense': 'expenses',
         'pattern': 'patterns', 'target': 'portfolio_target', 'news': 'saved_news', 'trade': 'trades',
         'watch': 'watchlist', 'withdrawal': 'withdrawals'}


def make(db: Connection) -> dict[str, bytes]:
    found, pictures = records.read(db)
    rows = {name: [] for name in TABLES}
    files = {}
    for path, value in found.items():
        table, _, key = path.partition('/')
        name = NAMES[table]
        if table in ('value', 'target', 'emailer'):
            key = 1
        if table == 'emailer':
            value = {'settings': json.dumps(value)}
        if table == 'pattern':
            picture = f'{uuid4()}.img'
            files[f'images/{picture}'] = pictures[value['image']]
            value = {**value, 'image': picture}
        rows[name].append([key, *(value[column] for column in TABLES[name][1:])])
    for row in db.execute(text('SELECT id, action, occurred_at, files_scanned, imported FROM portfolio.report_history')):
        rows['report_history'].append(
            [row.id, row.action, records.time_text(row.occurred_at), row.files_scanned, row.imported])
    tables = {name: {'columns': list(columns), 'rows': rows[name]} for name, columns in TABLES.items()}
    # MarketMind keeps its own settings when it restores a backup from here.
    head = {'made_by': 'MarketDesk', 'db_version': DB_VERSION, 'tables': tables}
    return {'records.json': json.dumps(head).encode(), **files}


def read(files: dict[str, bytes]) -> tuple[dict[str, dict], dict[str, bytes]]:
    """The records of a backup of either app, and the pictures by their SHA-256."""
    try:
        saved = json.loads(files['records.json'])
        if saved['db_version'] > DB_VERSION:
            raise NeedsNewerApp
        found, pictures = {}, {}
        for table, name in NAMES.items():
            columns = saved['tables'][name]['columns']
            for row in saved['tables'][name]['rows']:
                value = dict(zip(columns, row, strict=True))
                key = value.pop(TABLES[name][0])
                if table == 'emailer':
                    value = json.loads(value['settings'])
                if table == 'value' and value['amount'] is None:
                    continue
                if table == 'pattern':
                    picture = files.get(f'images/{value["image"]}')
                    if picture is None:
                        continue  # MarketMind also leaves out a picture that it lost.
                    value['image'] = records.picture_name(picture)
                    pictures[value['image']] = picture
                found[f'{table}/{key}'] = value
        return found, pictures
    except (KeyError, TypeError, ValueError, AttributeError):
        raise NotAFile from None
