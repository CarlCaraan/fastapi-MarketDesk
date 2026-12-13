"""Matched-session market context; price co-movement does not establish cause."""
import csv
from datetime import datetime, timedelta
from functools import lru_cache
from http.client import HTTPException
from math import isfinite
from urllib.request import urlopen

CBOE_VIX = 'https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv'


def parse_vix(raw):
    values = {}
    for row in csv.DictReader(raw.splitlines()):
        try:
            day = datetime.strptime(row['DATE'], '%m/%d/%Y').date()
            value = float(row['CLOSE'])
            if isfinite(value) and value > 0:
                values[day] = value
        except (KeyError, TypeError, ValueError):
            continue
    return values


@lru_cache(maxsize=4)
def _vix(today, _hour):
    start = today - timedelta(days=28)
    max_bytes = 1024 * 1024
    with urlopen(CBOE_VIX, timeout=4) as response:
        raw = response.read(max_bytes + 1)
    if len(raw) > max_bytes:
        return {}
    return {day: close for day, close in parse_vix(raw.decode('utf-8-sig')).items() if start <= day <= today}


def load_vix(today, hour):
    try:
        return _vix(today, hour)
    except (OSError, HTTPException, ValueError):
        return {}


def sentiment_snapshot(stock, spy, qqq, sector_symbol, sector_rows, equal_weight, vix):
    anchor = next((rows for rows in (stock, spy, qqq, sector_rows, equal_weight) if len(rows) >= 2), [])
    if not anchor:
        return None
    days = [day for day, _ in anchor[-6:]]

    def returns(rows):
        matched = [day for day, _ in rows[-6:]]
        if len(matched) < 2 or matched[-2:] != days[-2:]:
            return None
        def change(sessions):
            return (rows[-1][1][3] / rows[-1 - sessions][1][3] - 1) * 100
        return {'one': change(1), 'five': change(5) if len(days) == 6 and days == matched else None}

    def gap(left, right):
        if left is None or right is None:
            return None
        return {key: left[key] - right[key] if left[key] is not None and right[key] is not None else None
                for key in ('one', 'five')}

    selected, broad, nasdaq, sector, rsp = (returns(rows) for rows in (stock, spy, qqq, sector_rows, equal_weight))
    read = None
    if selected and broad and nasdaq:
        if selected['one'] >= 0:
            read = 'stock_not_down'
        elif broad['one'] < 0 and nasdaq['one'] < 0:
            read = 'decline_alongside_market'
        elif broad['one'] >= 0 and nasdaq['one'] >= 0:
            read = 'stock_down_market_held_up'
        else:
            read = 'mixed_benchmarks'
    close, previous_close = vix.get(days[-1]), vix.get(days[-2])
    return {
        'session': days[-1].isoformat(), 'previous_session': days[-2].isoformat(),
        'five_start': days[0].isoformat() if len(days) == 6 else None,
        'stock': selected, 'broad': broad, 'nasdaq': nasdaq,
        'sector': {'symbol': sector_symbol, **sector} if sector_symbol and sector else None,
        'sector_gap': gap(selected, sector), 'breadth_gap': gap(rsp, broad),
        'vix': {'close': close, 'point_change': close - previous_close if previous_close is not None else None} if close is not None else None,
        'market_read': read,
    }
