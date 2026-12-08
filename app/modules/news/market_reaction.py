"""Observed U.S. equity trading near an RSS publication time, not causal attribution.

Use the last complete pre-publication bar's close and the last of three complete
post-publication bars' close. The endpoints are bar boundaries, not trade times.
A 5-minute bucket containing publication in its interior is excluded entirely:
its close could reflect post-publication trading and its volume mixes both sides.
At an exact boundary no bucket straddles publication. Report volume only for the
three post-publication buckets. Prices are Yahoo's unadjusted USD intraday closes.
Relative volume compares that total with the median for the same Eastern-time
window across the five preceding full sessions; skip early closes and holidays,
and leave the baseline and ratio null if any matched window is unavailable.
"""

import json
import re
from contextlib import closing
from datetime import datetime, time, timedelta, timezone
from http.client import HTTPException, HTTPSConnection
from math import isfinite
from statistics import median
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from ..research.daily_calendar import EARLY_CLOSES, FIRST_DATE, HOLIDAYS, LAST_DATE

NY = ZoneInfo('America/New_York')
SOURCE = 'Yahoo Finance'
BAR = timedelta(minutes=5)
POST_BARS = 3
SETTLE = timedelta(minutes=20)
RETENTION = timedelta(days=60)
SYMBOL = re.compile(r'[A-Z][A-Z0-9]{0,7}(?:-[A-Z][A-Z0-9]?)?')
EXCHANGES = ('NMS', 'NGM', 'NCM', 'NYQ', 'ASE', 'PCX', 'BTS')
CHART_HOST = 'query2.finance.yahoo.com'
SOCKET_TIMEOUT = 4
MAX_BODY = 256 * 1024
BASELINE_SESSIONS = 5
BASELINE_LOOKBACK_DAYS = 14


class ObservationUnavailable(ValueError):
    """A safe, user-facing explanation for missing observed market data."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _load_chart(ticker, start, end):
    params = urlencode({'period1': int(start.timestamp()), 'period2': int(end.timestamp()),
                        'interval': '5m', 'includePrePost': 'false'})
    # Direct HTTPS has no environment proxies, redirect handler, retry or caller URL.
    try:
        with closing(HTTPSConnection(CHART_HOST, timeout=SOCKET_TIMEOUT)) as conn:
            conn.request('GET', f'/v8/finance/chart/{ticker}?{params}', headers={
                'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json', 'Accept-Encoding': 'identity',
            })
            with closing(conn.getresponse()) as response:
                if response.status == 429:
                    raise ObservationUnavailable('Yahoo Finance is rate limiting intraday data (HTTP 429).')
                if response.status != 200:
                    raise ObservationUnavailable(f'Yahoo Finance intraday data is unavailable (HTTP {response.status}).')
                body = response.read(MAX_BODY + 1)
    except TimeoutError as exc:
        raise ObservationUnavailable('The Yahoo Finance intraday request timed out.') from exc
    except (OSError, HTTPException) as exc:
        raise ObservationUnavailable('Could not connect to Yahoo Finance for intraday data.') from exc
    if len(body) > MAX_BODY:
        raise ObservationUnavailable('The Yahoo Finance intraday response exceeded the size limit.')
    try:
        return json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise ObservationUnavailable('Yahoo Finance returned an invalid intraday response.') from exc


def _read_rows(payload, ticker):
    try:
        chart = payload['chart']
        if chart['error'] is not None or len(chart['result']) != 1:
            raise ValueError
        data = chart['result'][0]
        meta = data['meta']
        if (meta.get('symbol') != ticker or meta.get('currency') != 'USD'
                or meta.get('exchangeTimezoneName') != NY.key or meta.get('dataGranularity') != '5m'
                or meta.get('instrumentType') != 'EQUITY' or meta.get('exchangeName') not in EXCHANGES):
            raise ObservationUnavailable('Yahoo Finance could not verify exact U.S. equity 5-minute data for this ticker.')
        raw, = data['indicators']['quote']
        stamps = data['timestamp']
        if (not isinstance(stamps, list) or any(type(v) is not int for v in stamps)
                or any(a >= b for a, b in zip(stamps, stamps[1:]))):
            raise ObservationUnavailable('Yahoo Finance returned invalid or out-of-order 5-minute bars.')
        columns = [raw[key] for key in ('open', 'high', 'low', 'close', 'volume')]
        if not all(isinstance(col, list) for col in columns):
            raise ValueError
        return dict(zip(stamps, zip(*columns, strict=True), strict=True))
    except ObservationUnavailable:
        raise
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise ObservationUnavailable('Yahoo Finance did not return a usable intraday chart.') from exc


def _bar(rows, stamp):
    o, h, l, c, v = rows.get(int(stamp.timestamp()), (None,) * 5)
    try:
        prices_ok = all(type(value) in (int, float) and isfinite(value) and value > 0
                        for value in (o, h, l, c))
    except OverflowError:
        prices_ok = False
    if not prices_ok or not l <= min(o, c) <= max(o, c) <= h or type(v) is not int or not 0 < v < 2**63:
        raise ObservationUnavailable('Required regular-session 5-minute bars are missing or invalid.')
    return c, v


def _session(day):
    if not FIRST_DATE <= day <= LAST_DATE:
        raise ObservationUnavailable('U.S. market calendar coverage is unavailable for the publication date.')
    if day.weekday() >= 5 or day.isoformat() in HOLIDAYS:
        return None
    close_hour = 13 if day.isoformat() in EARLY_CLOSES else 16
    return datetime.combine(day, time(9, 30), NY), datetime.combine(day, time(close_hour), NY)


def published_outside_regular_hours(published_at: datetime) -> bool:
    """Check the schedule without looking up any prices or implying issuer verification."""
    if not isinstance(published_at, datetime) or published_at.utcoffset() is None:
        return False
    try:
        local = published_at.astimezone(NY)
        session = _session(local.date())
    except (ValueError, OverflowError, ObservationUnavailable):
        return False
    return session is None or not session[0] <= local < session[1]


def published_in_premarket(published_at: datetime) -> bool:
    """Label a scheduled session's 04:00–09:30 ET premarket without market I/O."""
    if not isinstance(published_at, datetime) or published_at.utcoffset() is None:
        return False
    try:
        local = published_at.astimezone(NY)
        session = _session(local.date())
    except (ValueError, OverflowError, ObservationUnavailable):
        return False
    return session is not None and time(4) <= local.time() < session[0].time()


def _window(ticker, published_at, now):
    if not isinstance(ticker, str) or not SYMBOL.fullmatch(ticker):
        raise ObservationUnavailable('A supported U.S. equity ticker is required.')
    try:
        if not isinstance(published_at, datetime) or published_at.utcoffset() is None:
            raise ValueError
        published = published_at.astimezone(timezone.utc)
        local = published.astimezone(NY)
    except (ValueError, OverflowError) as exc:
        raise ObservationUnavailable('A valid timezone-aware RSS publication time is required.') from exc
    if published > now:
        raise ObservationUnavailable('The RSS publication time is in the future.')
    session = _session(local.date())
    if session is None:
        raise ObservationUnavailable('There is no scheduled U.S. regular session on the RSS publication date.')
    market_open, market_close = session
    if not market_open <= local < market_close:
        raise ObservationUnavailable('The RSS publication time is outside U.S. regular trading hours.')
    pre_close = local.replace(minute=local.minute // 5 * 5, second=0, microsecond=0)
    post_open = pre_close if pre_close == local else pre_close + BAR
    end = post_open + POST_BARS * BAR
    if pre_close - BAR < market_open or end > market_close:
        raise ObservationUnavailable('The observation window does not fit inside one U.S. regular session.')
    if (pre_close - BAR).astimezone(timezone.utc) < now - RETENTION:
        raise ObservationUnavailable('The observation window is outside Yahoo Finance intraday retention.')
    if now < end.astimezone(timezone.utc) + SETTLE:
        raise ObservationUnavailable('Waiting for the post-publication bars to complete and settle (20 minutes after the window).')
    return local, pre_close, post_open, end


def _matched_windows(post_open, now):
    candidates = []
    for offset in range(1, BASELINE_LOOKBACK_DAYS + 1):
        candidate = post_open - timedelta(days=offset)  # Same civil time in ET across DST.
        day = candidate.date()
        if day < FIRST_DATE or candidate.astimezone(timezone.utc) < now - RETENTION:
            break
        if _session(day) is None or day.isoformat() in EARLY_CLOSES:
            continue
        candidates.append(candidate)
        if len(candidates) == BASELINE_SESSIONS:
            return candidates
    return []


def _post_bars(rows, post_open):
    return [_bar(rows, post_open + i * BAR) for i in range(POST_BARS)]


def _baseline_volume(rows, matches):
    try:
        return median(sum(volume for _, volume in _post_bars(rows, stamp)) for stamp in matches) if matches else None
    except ObservationUnavailable:
        return None


def measure_observed(ticker: str, published_at: datetime) -> tuple[dict | None, str | None]:
    """Return an observation or a user-facing reason why no observation is available."""
    try:
        now = _utc_now()
        local, pre_close, post_open, end = _window(ticker, published_at, now)
        matches = _matched_windows(post_open, now)
        start = matches[-1] if matches else pre_close - BAR
        # Yahoo can report zero volume in the first requested bucket. Request
        # one extra bucket as a lead-in, never as part of the measurement.
        if (start - BAR).astimezone(timezone.utc) >= now - RETENTION:
            start -= BAR
        payload = _load_chart(ticker, start, end)
        rows = _read_rows(payload, ticker)
        start_price, _ = _bar(rows, pre_close - BAR)
        post = _post_bars(rows, post_open)
        end_price = post[-1][0]
        change = (end_price / start_price - 1) * 100
        if not isfinite(change):
            raise ObservationUnavailable('Required regular-session 5-minute bars contain invalid prices.')
        volume = sum(shares for _, shares in post)
        baseline = _baseline_volume(rows, matches)
        return {
            'ticker': ticker, 'source': SOURCE, 'publication_at': local.isoformat(),
            'start_at': pre_close.isoformat(), 'end_at': end.isoformat(),
            'start_price': start_price, 'end_price': end_price,
            'change_pct': change,
            'volume': volume,
            'baseline_volume': baseline, 'relative_volume': volume / baseline if baseline is not None else None,
        }, None
    except ObservationUnavailable as exc:
        return None, str(exc)
