"""Completed US daily candles and deterministic technical evidence."""

import json
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from math import isfinite
from statistics import fmean
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from .daily_calendar import last_scheduled_session, last_settled_calendar_day, require_consecutive_sessions

NY = ZoneInfo('America/New_York')
SOURCE = 'Yahoo Finance'
REQUIRED_SESSIONS = 50
MINIMUM_RELATIVE_VOLUME = 1.5


class IncompleteDailyCandle(ValueError):
    def __init__(self, session, historical, history=(), *, message='Latest daily candle is incomplete.'):
        super().__init__(message)
        self.session = session
        self.historical = historical
        self.history = history

    def observation_priority(self):
        return (self.session, self.historical[0].toordinal() if self.historical else 0, len(self.history))


def _validate_candle(values):
    if not all(type(value) in (int, float) and isfinite(value) and value > 0 for value in values):
        raise ValueError('One or more daily candles are missing valid prices or volume.')
    o, h, l, c, _ = values
    if not l <= min(o, c) <= max(o, c) <= h:
        raise ValueError('Daily candle prices do not reconcile.')


def _incomplete(session, rows, limit, **kwargs):
    history = []
    days = sorted((day for day in rows if day < session), reverse=True)[:limit]
    for day in days:
        try:
            _validate_candle(rows[day])
            cutoff = history[-1][0] - timedelta(days=1) if history else day
            require_consecutive_sessions([day], cutoff)
        except ValueError:
            if history:
                break
            continue
        history.append((day, rows[day]))
    historical = (history[0][0], history[0][1][3]) if history else None
    return IncompleteDailyCandle(session, historical, list(reversed(history)), **kwargs)


def completed_rows(payload, ticker: str, now: datetime, limit: int | None = REQUIRED_SESSIONS, *, require_settled_session=False):
    data = payload['chart']['result'][0]
    meta = data['meta']
    if (meta.get('symbol') != ticker or meta.get('currency') != 'USD'
            or meta.get('exchangeTimezoneName') != NY.key):
        raise ValueError('The price source could not verify US daily candles for this ticker.')
    if meta.get('dataGranularity', None if require_settled_session else '1d') != '1d':
        raise ValueError('The price source did not return daily candles.')
    local_now = now.astimezone(NY)
    today = local_now.date()
    regular_end = (meta.get('currentTradingPeriod') or {}).get('regular', {}).get('end')
    ended = (regular_end is not None and datetime.fromtimestamp(regular_end, NY).date() == today
             and now.timestamp() >= regular_end + 15 * 60)
    calendar_cutoff = last_settled_calendar_day(local_now) if require_settled_session else None
    if calendar_cutoff is not None and calendar_cutoff < today:
        ended = False
    dates = data['timestamp']
    raw = data['indicators']['quote'][0]
    rows = {}
    for timestamp, *values in zip(dates, *(raw[key] for key in ('open', 'high', 'low', 'close', 'volume')), strict=True):
        day = datetime.fromtimestamp(timestamp, NY).date()
        if day > today or (day == today and not ended):
            continue
        if day in rows:
            raise ValueError('The daily price history contains duplicate sessions.')
        rows[day] = values
    days = sorted(rows)
    if limit is not None:
        days = days[-limit:]
    if not days:
        raise ValueError('No completed daily candles are available.')
    last = days[-1]
    cutoff = today if ended else today - timedelta(days=1)
    if require_settled_session:
        expected = last_scheduled_session(calendar_cutoff)
        published = meta.get('regularMarketTime')
        if type(published) in (int, float) and isfinite(published):
            published_day = datetime.fromtimestamp(published, NY).date()
            if last < published_day <= cutoff:
                raise _incomplete(expected, rows, limit, message='Latest published regular session has no completed daily candle.')
        if expected not in rows:
            raise _incomplete(expected, rows, limit, message='Scheduled daily session is missing or out of order.')
        try:
            _validate_candle(rows[expected])
        except ValueError as error:
            raise _incomplete(expected, rows, limit) from error
        require_consecutive_sessions(days, calendar_cutoff)
    gap = (cutoff - last).days
    if gap > 7 or sum((last + timedelta(days=i)).weekday() < 5 for i in range(1, gap + 1)) > 1:
        raise ValueError('Latest completed daily candle is stale.')
    result = [(day, rows[day]) for day in days]

    for _, values in result:
        _validate_candle(values)
    return result


def summarize_daily(rows):
    window = rows[-REQUIRED_SESSIONS:]
    last = window[-1][0]
    candles = [values for _, values in window]
    _, _, _, close, volume = candles[-1]
    sma20 = fmean(row[3] for row in candles[-20:]) if len(candles) >= 20 else None
    sma50 = fmean(row[3] for row in candles) if len(candles) == REQUIRED_SESSIONS else None
    trend = None
    if sma50 is not None and sma20 is not None:
        trend = 'Uptrend' if close > sma20 > sma50 else 'Downtrend' if close < sma20 < sma50 else 'Mixed'
    prior = candles[-21:-1]  # Exclude the signal candle from both baselines.
    resistance = max((row[1] for row in prior), default=None)
    support = min((row[2] for row in prior), default=None)
    relative_volume = volume / fmean(row[4] for row in prior) if prior else None
    range_signal = None
    if resistance is not None and support is not None:
        range_signal = 'Breakout' if close > resistance else 'Breakdown' if close < support else 'Inside range'
    return {'source': SOURCE, 'session_date': last.isoformat(), 'close': close,
            'session_count': len(candles), 'required_sessions': REQUIRED_SESSIONS, 'prior_sessions': len(prior),
            'sma20': round(sma20, 4) if sma20 is not None else None,
            'sma50': round(sma50, 4) if sma50 is not None else None, 'trend': trend,
            'prior_20_high': resistance, 'prior_20_low': support,
            'range_signal': range_signal, 'relative_volume': round(relative_volume, 2) if relative_volume is not None else None,
            'volume_confirmed': len(prior) == 20 and relative_volume >= MINIMUM_RELATIVE_VOLUME}


def parse_daily(payload, ticker: str, now: datetime):
    return summarize_daily(completed_rows(payload, ticker, now))


def load_rows(ticker: str, *, period='6mo', limit=REQUIRED_SESSIONS, timeout=7, require_settled_session=False):
    incomplete = None
    for host in ('query2.finance.yahoo.com', 'query1.finance.yahoo.com'):
        try:
            url = f'https://{host}/v8/finance/chart/{quote(ticker, safe="")}?range={quote(period, safe="")}&interval=1d&includePrePost=false'
            with urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=timeout) as response:
                payload = json.loads(response.read(512 * 1024))
        except (OSError, HTTPException, ValueError):
            continue
        try:
            return completed_rows(payload, ticker, datetime.now(timezone.utc), limit,
                                  require_settled_session=require_settled_session)
        except IncompleteDailyCandle as error:
            if incomplete is None or error.observation_priority() > incomplete.observation_priority():
                incomplete = error
        except ValueError:
            if not require_settled_session:
                raise  # Preserve legacy endpoint behavior; the card can try the mirror.
        except (KeyError, IndexError, TypeError, OverflowError, OSError):
            continue
    if incomplete is not None:
        raise incomplete
    raise ValueError('Completed daily candles are unavailable from Yahoo Finance.')