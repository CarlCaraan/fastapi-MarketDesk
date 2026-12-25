"""Independent daily market context; never inferred from a screenshot or the model."""

from datetime import datetime, timezone
from statistics import fmean

from ..market import alpaca_daily
from ..market.candles import IncompleteDailyCandle, MINIMUM_RELATIVE_VOLUME, SOURCE, load_rows
from .ticker_sentiment import ticker_sentiment
from .technical_checks import daily_technical_checks

PRIOR_SESSIONS = 20


def _sentiment(rows):
    if len(rows) != PRIOR_SESSIONS + 1:
        return None
    prior = [values for _, values in rows[:-1]]
    return ticker_sentiment([values[3] for _, values in rows],
                            prior_low=min(row[2] for row in prior), prior_high=max(row[1] for row in prior))


def market_data_check(ticker):
    incomplete = []
    for period, limit in (('1y', 201), ('3mo', PRIOR_SESSIONS + 1)):
        try:
            rows = load_rows(ticker, period=period, limit=limit, timeout=2.5, require_settled_session=True)
            break
        except IncompleteDailyCandle as error:
            incomplete.append(error)
        except ValueError:
            continue
    else:
        backup = alpaca_daily.load_backup_rows(ticker, datetime.now(timezone.utc), limit=201, minimum=PRIOR_SESSIONS + 1)
        if backup and all(backup[-1][0] == error.session for error in incomplete):
            return _summarize(backup, alpaca_daily.SOURCE)
        if not incomplete:
            return {'status': 'unavailable'}
        error = max(incomplete, key=IncompleteDailyCandle.observation_priority)
        historical = None
        if error.historical is not None:
            day, close = error.historical
            historical = {'session_date': day.isoformat(), 'close': close}
            score = _sentiment(error.history[-(PRIOR_SESSIONS + 1):])
            if score is not None and error.history[-1][0] == day:
                historical['fear_greed'] = score
        return {'status': 'incomplete', 'source': SOURCE, 'session_date': error.session.isoformat(),
                'historical': historical, 'historical_preview': _summarize(error.history, SOURCE) if error.history else None}

    return _summarize(rows, SOURCE)


def _summarize(rows, source):
    # Ang huling completed candle lang ang sinusuri. Huwag isama sa sariling baseline.
    day, (_, _, _, close, volume) = rows[-1]
    recent = rows[-(PRIOR_SESSIONS + 1):]
    prior = [values for _, values in recent[:-1]]
    full_window = len(prior) == PRIOR_SESSIONS
    high = max((row[1] for row in prior), default=None)
    low = min((row[2] for row in prior), default=None)
    relative = volume / fmean(row[4] for row in prior) if prior else None
    return {
        'status': 'available' if full_window else 'limited',
        'five_session_return_pct': (close / prior[-5][3] - 1) * 100 if full_window else None,
        'five_start': recent[-6][0].isoformat() if len(recent) >= 6 else None,
        'previous_session': recent[-2][0].isoformat() if len(recent) >= 2 else None,
        'source': source, 'session_date': day.isoformat(), 'close': close,
        'prior_sessions': len(prior), 'required_prior_sessions': PRIOR_SESSIONS,
        'prior_high': high, 'prior_low': low, 'relative_volume': relative,
        # Longer context for the 20-session dip; includes the completed session.
        'window_high': max(values[1] for _, values in rows), 'window_sessions': len(rows),
        'volume_threshold': MINIMUM_RELATIVE_VOLUME,
        'relation': ('above' if close > high else 'below' if close < low else 'inside') if full_window else None,
        'volume_meets_threshold': relative >= MINIMUM_RELATIVE_VOLUME if full_window else None,
        'fear_greed': _sentiment(recent),
        'technical_checks': daily_technical_checks(rows, prior_low=low if full_window else None,
                                                   relative_volume=relative if full_window else None,
                                                   volume_threshold=MINIMUM_RELATIVE_VOLUME),
    }