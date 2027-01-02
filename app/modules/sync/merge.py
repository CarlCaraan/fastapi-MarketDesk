"""Merge the records here with the sync files of the owner's other devices.

Each record counts the changes of every device. If one side knows all changes of the other, it wins.
If neither does, both changed the record, and the owner decides. No clock is used.
MarketMind has the same rules in rust/core/src/sync.rs, and both pass tests/fixtures/sync-cases.json.
"""
from copy import deepcopy

MANY_DELETED = 10
TABLES = {'trade', 'deposit', 'withdrawal', 'value', 'target', 'expense', 'watch', 'pattern', 'news', 'emailer'}
# One side can write 100, and the other 100.00.
AMOUNTS = ('amount', 'amount_php', 'amount_usd', 'applied_rate', 'fees', 'gross', 'net', 'price', 'quantity', 'usd_php')
# What the owner typed, without what an app added. Other tables may have equal records.
TYPED = {'deposit': ('date', 'amount_php'), 'withdrawal': ('date', 'amount_usd'), 'expense': None}


def merge_records(data: dict) -> dict:
    """Return the new book, the changes to write here, and the questions for the owner."""
    data = deepcopy(data)
    device, book, now = data['device'], data['book'], data['now']
    others, choices = data['others'], data['choices']
    if not device:
        raise ValueError('sync: no device')
    for key, value in now.items():
        _check(key, value)
    for records in [book, *(other['records'] for other in others)]:
        for key, record in records.items():
            _check(key, record['value'])
            if not all(type(count) is int and count >= 0 for count in record['versions'].values()):
                raise ValueError('sync: wrong versions')
    for answers in choices.values():
        for answer in answers:
            _plain_amounts(answer.get('mine'))
            _plain_amounts(answer.get('theirs'))

    met_others = any(name != device for record in book.values() for name in record['versions'])
    _note_changes(book, now, device)
    duplicates = _settle_duplicates(book, others, choices, device)
    waiting = {pair['theirs'] for pair in duplicates}
    # A later file can settle a conflict with an earlier one, so go on until nothing moves.
    moved = True
    while moved:
        moved = False
        for other in others:
            for key, theirs in sorted(other['records'].items()):
                if key not in waiting and _take_newer(book, key, theirs):
                    moved = True
    conflicts, differing_trades = _decide_all(book, others, choices, device)

    changes = {key: record['value'] for key, record in sorted(book.items()) if now.get(key) != record['value']}
    deleted = sum(value is None for value in changes.values())
    return {
        'book': book, 'changes': changes, 'conflicts': conflicts, 'duplicates': duplicates,
        'differing_trades': sorted(differing_trades),
        'ask': bool(changes) and (not met_others or deleted >= MANY_DELETED),
    }


def _note_changes(book, now, device):
    """Count what the owner changed here since the last sync. A missing trade is put back instead."""
    for key in book.keys() | now.keys():
        value = now.get(key)
        record = book.setdefault(key, {'value': None, 'versions': {}})
        if record['value'] != value and not (_is_trade(key) and value is None):
            record['value'] = value
            _count(record, device)


def _take_newer(book, key, theirs) -> bool:
    if _is_trade(key) and theirs['value'] is None:
        return False
    mine = book.get(key)
    if mine is None:
        book[key] = deepcopy(theirs)
        return True
    if _knows(mine, theirs):
        return False
    if mine['value'] != theirs['value']:
        if not _knows(theirs, mine):
            return False
        mine['value'] = deepcopy(theirs['value'])
    _join(mine, theirs)
    return True


def _decide_all(book, others, choices, device):
    conflicts, differing_trades = [], set()
    for other in others:
        for key, theirs in sorted(other['records'].items()):
            mine = book.get(key)
            if mine is None or mine['value'] == theirs['value'] or _knows(mine, theirs):
                continue
            if _is_trade(key):
                if theirs['value'] is not None:
                    differing_trades.add(key)
                continue
            # An answer counts only for exactly the two values that the owner saw.
            answer = next((a for a in choices.get(key, []) if a['take'] in ('mine', 'theirs')
                           and a['mine'] == mine['value'] and a['theirs'] == theirs['value']), None)
            if answer is None:
                conflicts.append({'key': key, 'device': other['device'],
                                  'mine': mine['value'], 'theirs': theirs['value']})
                continue
            mine['value'] = deepcopy(answer[answer['take']])
            _join(mine, theirs)
            _count(mine, device)
    return conflicts, differing_trades


def _settle_duplicates(book, others, choices, device):
    """Return the pairs without an answer. Of two equal records, every device keeps the smaller key."""
    waiting, used = [], set()
    for other in others:
        for key, theirs in sorted(other['records'].items()):
            typed = _typed(key, theirs['value'])
            if key in book or key in used or typed is None:
                continue
            own = next((own for own, record in sorted(book.items())
                        if own not in used and own not in other['records']
                        and all(name == device for name in record['versions'])
                        and _typed(own, record['value']) == typed), None)
            if own is None:
                continue
            used |= {key, own}
            answer = next((a for a in choices.get(own, []) if a['take'] in ('same', 'both') and a['with'] == key), None)
            if answer is None:
                waiting.append({'device': other['device'], 'mine': own, 'theirs': key})
            elif answer['take'] == 'same':
                book[key] = deepcopy(theirs)
                extra = book[max(key, own)]
                extra['value'] = None
                _count(extra, device)
    return waiting


def _typed(key, value):
    table = key.split('/', 1)[0]
    if table not in TYPED or value is None:
        return None
    fields = TYPED[table]
    return table, value if fields is None else {name: value.get(name) for name in fields}


def _is_trade(key):
    return key.startswith('trade/')


def _knows(mine, theirs):
    return all(mine['versions'].get(name, -1) >= count for name, count in theirs['versions'].items())


def _join(mine, theirs):
    for name, count in theirs['versions'].items():
        mine['versions'][name] = max(mine['versions'].get(name, 0), count)


def _count(record, device):
    record['versions'][device] = record['versions'].get(device, 0) + 1


def _check(key, value):
    table, _, name = key.partition('/')
    if table not in TABLES or not name or not (value is None or isinstance(value, dict)):
        raise ValueError('sync: an unknown record')
    _plain_amounts(value)


def _plain_amounts(value):
    if not isinstance(value, dict):
        return
    for name in AMOUNTS:
        amount = value.get(name)
        if isinstance(amount, str) and '.' in amount:
            value[name] = amount.rstrip('0').rstrip('.')
