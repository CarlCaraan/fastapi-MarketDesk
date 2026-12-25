"""Price evidence and optional sector/market comparison data."""

import json
from functools import lru_cache
from time import monotonic
from urllib.parse import quote
from urllib.request import Request, urlopen

from .candles import REQUIRED_SESSIONS, load_rows, summarize_daily
from ..chart.short_setup import evaluate_short_setup

SECTOR_ETF = {
    'technology': 'XLK', 'health care': 'XLV', 'healthcare': 'XLV', 'financials': 'XLF', 'finance': 'XLF',
    'energy': 'XLE', 'utilities': 'XLU', 'industrials': 'XLI', 'real estate': 'XLRE',
    'basic materials': 'XLB', 'materials': 'XLB', 'consumer discretionary': 'XLY',
    'consumer staples': 'XLP', 'communication services': 'XLC', 'telecommunications': 'XLC',
}
MARKET_BENCHMARK = 'SPY'


@lru_cache(maxsize=128)
def _load_sector_benchmark(ticker, _hour):
    url = f'https://api.nasdaq.com/api/company/{quote(ticker, safe="")}/company-profile'
    with urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json'}), timeout=2.5) as response:
        profile = json.loads(response.read(128 * 1024))['data']
    if profile['Symbol']['value'] != ticker or not isinstance(profile['Sector']['value'], str):
        raise ValueError('Sector profile unavailable.')
    return SECTOR_ETF.get(profile['Sector']['value'].lower().strip(), MARKET_BENCHMARK)


def sector_benchmark(ticker, hour):
    try:
        return _load_sector_benchmark(ticker, hour)
    except (OSError, ValueError, KeyError, TypeError):
        return MARKET_BENCHMARK  # Never cached, so the next request can recover.


@lru_cache(maxsize=64)
def benchmark_prices(symbol, _session_date, _hour):
    try:
        return {day: values[3] for day, values in load_rows(symbol, timeout=2.5)}
    except ValueError:
        return {}


def load_daily(ticker):
    rows = load_rows(ticker)
    technical = summarize_daily(rows)
    if len(rows) >= REQUIRED_SESSIONS:
        hour, session = int(monotonic() // 3600), technical['session_date']
        symbol = sector_benchmark(ticker, hour)
        setup = evaluate_short_setup(rows, symbol, benchmark_prices(symbol, session, hour))
        if setup['relative_strength_pp'] is None and symbol != MARKET_BENCHMARK:
            setup = evaluate_short_setup(rows, MARKET_BENCHMARK, benchmark_prices(MARKET_BENCHMARK, session, hour))
        technical['short_setup'] = setup
    return technical