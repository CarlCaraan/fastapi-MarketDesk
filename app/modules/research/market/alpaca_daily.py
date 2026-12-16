"""Opt-in consolidated U.S. daily history from Alpaca's official market-data API."""

import json
import ssl
from datetime import datetime, time, timedelta
from http.client import HTTPException
from urllib import request
from urllib.error import HTTPError
from urllib.parse import urlencode

from app.modules.settings.alpaca_credentials import CredentialsUnavailable, load_credentials
from .candles import NY, _validate_candle
from .daily_calendar import FIRST_DATE, last_scheduled_session, last_settled_calendar_day, require_consecutive_sessions

SOURCE = 'Alpaca SIP'
_URL = 'https://data.alpaca.markets/v2/stocks/bars'
_MAX_BYTES = 512 * 1024


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward the API credentials, even to a same-host redirect.
        raise HTTPError(req.full_url, code, msg, headers, fp)


def load_backup_rows(ticker, now, *, limit, minimum, timeout=2.5):
    """Return only a verified, single-provider slice ending in the current settled session."""
    try:
        credentials = load_credentials()
        if credentials is None:
            return []
        key, secret = credentials
        target = last_scheduled_session(last_settled_calendar_day(now.astimezone(NY)))
        start = max(FIRST_DATE, target - timedelta(days=365))
        # Alpaca stamps each daily bar at New York midnight. Its inclusive end
        # therefore includes the settled day but cannot include a newer partial
        # bar, and is safely past the historical SIP 15-minute access threshold.
        params = urlencode(dict(symbols=ticker, timeframe='1Day', feed='sip', adjustment='split',
                                asof=target.isoformat(), sort='asc', limit=1000,
                                start=datetime.combine(start, time.min, NY).isoformat(),
                                end=datetime.combine(target, time.min, NY).isoformat()))
        req = request.Request(f'{_URL}?{params}', headers={'Accept': 'application/json',
                              'APCA-API-KEY-ID': key, 'APCA-API-SECRET-KEY': secret})
        opener = request.build_opener(request.ProxyHandler({}), _NoRedirect(),
                                      request.HTTPSHandler(context=ssl.create_default_context()))
        with opener.open(req, timeout=timeout) as response:
            raw = response.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            return []
        payload = json.loads(raw)
        bars = payload['bars']
        # At most a year for one symbol is well below the requested page size.
        # Do not trust truncated responses or data for an alternate symbol.
        if payload['next_page_token'] is not None or not isinstance(bars, dict) or set(bars) != {ticker}:
            return []
        rows = []
        for bar in bars[ticker]:
            stamp = datetime.fromisoformat(bar['t'])
            if stamp.utcoffset() is None:
                return []
            local = stamp.astimezone(NY)
            day = local.date()
            if local.time() != time.min or not start <= day <= target or (rows and rows[-1][0] >= day):
                return []
            values = tuple(bar[field] for field in ('o', 'h', 'l', 'c', 'v'))
            _validate_candle(values)
            rows.append((day, values))
        rows = rows[-limit:]
        if len(rows) < minimum:
            return []
        require_consecutive_sessions([day for day, _ in rows], target)
        return rows
    except (CredentialsUnavailable, OSError, HTTPException, ValueError, TypeError, KeyError, OverflowError):
        # Source failures cannot elevate the partial Yahoo session. Do not emit
        # the request, headers, body or transport exception containing secrets.
        return []
