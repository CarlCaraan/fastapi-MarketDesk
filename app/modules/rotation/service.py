"""Category rotation from completed daily closes. Rules screen for review; they are not predictions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.client import HTTPException
from statistics import median
from threading import Lock
from time import monotonic

from app.modules.research.chart.technical_checks import daily_technical_checks
from app.modules.research.market import alpaca_daily, candles
from app.modules.research.market.daily_calendar import last_scheduled_session, last_settled_calendar_day
from .categories import BENCHMARK, CATEGORIES, COMPANIES, TRACKED

STRENGTH_SESSIONS = 60
RECENT_SESSIONS = 20
NEUTRAL_POINTS = 1  # Gaps under one percentage point are too small to call.
MINIMUM_STOCKS = 3  # A category needs a majority of its five stocks.
MAX_RSI = 70
MAX_ABOVE_AVERAGE = 5
RETRY_SECONDS = 600
TRENDS = {'Uptrend': 'bullish', 'Downtrend': 'bearish', 'Mixed': 'mixed'}

_lock = Lock()
_cache = None


class RotationUnavailable(Exception):
    pass


def _load(symbol, now):
    try:
        # Same window as AI Research so RSI agrees between the two pages.
        return candles.load_rows(symbol, period='1y', limit=201, timeout=2.5, require_settled_session=True), candles.SOURCE
    except (ValueError, HTTPException, OSError):
        rows = alpaca_daily.load_backup_rows(symbol, now, limit=201, minimum=STRENGTH_SESSIONS + 1)
        return rows, alpaca_daily.SOURCE if rows else None


def _change(rows, sessions):
    return (rows[-1][1][3] / rows[-1 - sessions][1][3] - 1) * 100


def measure_stock(rows, benchmark):
    window = STRENGTH_SESSIONS + 1
    if len(rows) < window or [day for day, _ in rows[-window:]] != [day for day, _ in benchmark[-window:]]:
        return None
    daily = candles.summarize_daily(rows)
    checks = daily_technical_checks(rows, prior_low=None, relative_volume=None, volume_threshold=None)
    return {
        'trend': TRENDS[daily['trend']],
        'strength': _change(rows, STRENGTH_SESSIONS) - _change(benchmark, STRENGTH_SESSIONS),
        'recent': _change(rows, RECENT_SESSIONS) - _change(benchmark, RECENT_SESSIONS),
        'rsi': checks['rsi']['value'],
        'above_average_pct': (daily['close'] / daily['sma20'] - 1) * 100,
    }


def category_status(strength, recent):
    if abs(strength) < NEUTRAL_POINTS or abs(recent) < NEUTRAL_POINTS:
        return 'neutral'
    if strength > 0:
        return 'leading' if recent > 0 else 'weakening'
    return 'improving' if recent > 0 else 'lagging'


def _rounded(values):
    return {key: round(value, 1) if isinstance(value, float) else value for key, value in values.items()}


def build_rotation(prices, holdings=(), watchlist=()):
    """Status uses the five curated stocks only, so personal lists never move a category."""
    benchmark = prices.get(BENCHMARK) or []
    if len(benchmark) <= STRENGTH_SESSIONS:
        raise RotationUnavailable
    owned = tuple(dict.fromkeys((*holdings, *watchlist)))
    measured = {symbol: measure_stock(prices.get(symbol) or [], benchmark) for symbol in dict.fromkeys((*COMPANIES, *owned))}

    def describe(symbol):
        return {'symbol': symbol, 'name': COMPANIES.get(symbol) or TRACKED.get(symbol, (symbol,))[0],
                'holding': symbol in holdings, 'watchlist': symbol in watchlist}

    def listing(symbols):
        available = sorted((symbol for symbol in symbols if measured[symbol]),
                           key=lambda symbol: measured[symbol]['strength'], reverse=True)
        return available, {
            'stocks': [{**describe(symbol), **_rounded(measured[symbol])} for symbol in available],
            # The count lets the page tell a new listing from a failed download.
            'unavailable': [{**describe(symbol), 'sessions': len(prices.get(symbol) or [])} for symbol in symbols if not measured[symbol]],
        }

    categories, favorable, placed = [], {}, set()
    for key, name, description, symbols in CATEGORIES:
        extra = tuple(symbol for symbol in owned if symbol not in symbols and key in TRACKED.get(symbol, ('', ()))[1])
        available, listed = listing(symbols + extra)
        placed.update(symbols + extra)
        scored = [measured[symbol] for symbol in symbols if measured[symbol]]
        strength = recent = status = None
        if len(scored) >= MINIMUM_STOCKS:
            strength, recent = (median(stock[field] for stock in scored) for field in ('strength', 'recent'))
            status = category_status(strength, recent)
            if status in ('leading', 'improving'):
                for symbol in available:
                    favorable.setdefault(symbol, []).append(name)
        leader = available[0] if available and measured[available[0]]['strength'] > 0 else None
        categories.append(_rounded({'key': key, 'name': name, 'description': description, 'status': status,
                                    'strength': strength, 'recent': recent, 'leader': leader, **listed}))
    review, extended = [], []
    for symbol, names in favorable.items():
        stock = measured[symbol]
        if stock['trend'] != 'bullish' or stock['recent'] <= 0:
            continue
        calm = stock['rsi'] < MAX_RSI and stock['above_average_pct'] <= MAX_ABOVE_AVERAGE
        (review if calm else extended).append({**describe(symbol), 'categories': names, **_rounded(stock)})
    for group in (review, extended):
        group.sort(key=lambda item: item['strength'], reverse=True)
    _, outside = listing(tuple(symbol for symbol in owned if symbol not in placed))
    return {'session_date': benchmark[-1][0].isoformat(), 'benchmark': BENCHMARK, 'required_sessions': STRENGTH_SESSIONS + 1,
            'categories': categories, 'outside': outside, 'review': review, 'extended': extended}


def load_rotation(holdings=(), watchlist=()):
    """Download each symbol once per settled session; retry a failed symbol after ten minutes."""
    global _cache
    now = datetime.now(timezone.utc)
    try:
        session = last_scheduled_session(last_settled_calendar_day(now.astimezone(candles.NY)))
    except ValueError:
        raise RotationUnavailable from None
    symbols = tuple(dict.fromkeys((BENCHMARK, *COMPANIES, *holdings, *watchlist)))
    with _lock:
        if _cache is None or _cache[0] != session:
            _cache = session, {}
        saved = _cache[1]
        # Saved entries are (rows, source, time loaded).
        missing = [symbol for symbol in symbols if symbol not in saved
                   or (not saved[symbol][0] and monotonic() >= saved[symbol][2] + RETRY_SECONDS)]
        if missing:
            with ThreadPoolExecutor(max_workers=8) as pool:
                for symbol, (rows, source) in zip(missing, pool.map(lambda symbol: _load(symbol, now), missing)):
                    saved[symbol] = rows, source, monotonic()
        loaded = {symbol: saved[symbol] for symbol in symbols}
    result = build_rotation({symbol: rows for symbol, (rows, _, _) in loaded.items()}, holdings, watchlist)
    result['sources'] = sorted({source for _, source, _ in loaded.values() if source})
    return result
