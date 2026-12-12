"""Measured market and policy-rate context, not a cause attribution."""
import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from http.client import HTTPException

from time import monotonic
from urllib.request import urlopen

from .candles import load_rows
from .market_data import MARKET_BENCHMARK, sector_benchmark


def market_snapshot(stock, market, sector_symbol, sector_rows):
    if len(stock) < 2:
        return None
    days = [day for day, _ in stock[-2:]]
    def change(rows):
        return (rows[-1][1][3] / rows[-2][1][3] - 1) * 100
    def aligned(rows):
        return len(rows) >= 2 and [day for day, _ in rows[-2:]] == days
    return dict(session=days[1].isoformat(), previous_session=days[0].isoformat(), stock_pct=change(stock),
                prior_five_pct=(stock[-2][1][3] / stock[-7][1][3] - 1) * 100 if len(stock) >= 7 else None,
                prior_five_start=stock[-7][0].isoformat() if len(stock) >= 7 else None,
                market_pct=change(market) if aligned(market) else None,
                sector={'symbol': sector_symbol, 'pct': change(sector_rows)} if sector_symbol and aligned(sector_rows) else None)


def rate_snapshot(raw, today):
    values = {}
    for row in csv.DictReader(raw.splitlines()):
        try:
            day = date.fromisoformat(row['observation_date'])
            rate = Decimal(row['DFEDTARU'])
            if today - timedelta(days=400) <= day <= today and rate.is_finite() and 0 <= rate <= 30:
                values[day] = rate
        except (InvalidOperation, KeyError, TypeError, ValueError):
            continue
    if not values:
        return None
    rows = sorted(values.items())
    day, rate = rows[-1]
    change = next(((b_day, b - a) for (a_day, a), (b_day, b) in reversed(list(zip(rows, rows[1:])))
                   if b_day - a_day == timedelta(days=1) and b != a), None)
    return dict(rate=float(rate), as_of=day.isoformat(), change_date=change[0].isoformat() if change else None,
                change_bp=float(change[1] * 100) if change else None)


@lru_cache(maxsize=4)
def _rate(today, _hour):
    start = (today.replace(day=1) - timedelta(days=62)).replace(day=1)
    url = f'https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFEDTARU&cosd={start.isoformat()}'
    with urlopen(url, timeout=5) as response:
        raw = response.read(65537)
    return rate_snapshot(raw.decode('utf-8-sig'), today) if len(raw) <= 65536 else None


def _safe_rate(today, hour):
    try:
        return _rate(today, hour)
    except (OSError, ValueError, HTTPException):
        return None


def _prices(symbol):
    try:
        return load_rows(symbol, period='1mo', limit=7, timeout=2.5, require_settled_session=True)
    except (ValueError, HTTPException, OSError):
        return []


def load_context(ticker, sic=None):
    hour = int(monotonic() // 3600)
    with ThreadPoolExecutor(max_workers=4) as pool:
        stock = pool.submit(_prices, ticker)
        broad = pool.submit(_prices, MARKET_BENCHMARK)
        rate = pool.submit(_safe_rate, date.today(), hour)
        try:
            # SEC SIC 3674 is the semiconductor industry. Use a sector proxy only when identified.
            sector = 'SOXX' if sic == '3674' else sector_benchmark(ticker, hour)
        except HTTPException:
            sector = MARKET_BENCHMARK
        # The market proxy is never relabelled as a sector ETF.
        sector_rows = _prices(sector) if sector != MARKET_BENCHMARK else []
        return {'market': market_snapshot(stock.result(), broad.result(), sector, sector_rows), 'fed': rate.result()}
