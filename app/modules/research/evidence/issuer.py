"""Bounded issuer identity lookup for the currently selected ticker only."""

import json
import re
from functools import lru_cache
from time import monotonic
from urllib.parse import quote
from urllib.request import Request, urlopen


def issuer_names(ticker: str) -> tuple[str, ...]:
    return _load_names(ticker, int(monotonic() // 600))


@lru_cache(maxsize=64)
def _load_names(ticker: str, _cache_window: int) -> tuple[str, ...]:
    url = f'https://query2.finance.yahoo.com/v8/finance/chart/{quote(ticker, safe="")}?range=1d&interval=1d'
    try:
        with urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=3) as response:
            payload = json.loads(response.read(128 * 1024))
        meta = payload['chart']['result'][0]['meta']
        if meta['symbol'] != ticker or meta['instrumentType'] not in ('EQUITY', 'ETF'):
            return ()
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return ()
    names = set()
    for field in ('longName', 'shortName'):
        value = meta.get(field)
        if not isinstance(value, str) or not 4 <= len(value) <= 120:
            continue
        name = ' '.join(value.split())
        short = re.sub(r'[\s,]+(?:incorporated|corporation|corp|inc|ltd|limited|plc)\.?$', '', name, flags=re.I)
        names.update(n for n in (name, short) if len(n) >= 4 and any(c.isalpha() for c in n))
    return tuple(sorted(names, key=lambda value: (-len(value), value)))