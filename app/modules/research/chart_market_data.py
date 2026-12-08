"""Independent daily market context; never inferred from a screenshot or the model."""

from statistics import fmean

from .candles import IncompleteDailyCandle, MINIMUM_RELATIVE_VOLUME, SOURCE, load_rows

PRIOR_SESSIONS = 20


def market_data_check(ticker):
    try:
        rows = load_rows(ticker, period='3mo', limit=PRIOR_SESSIONS + 1, timeout=2.5, require_settled_session=True)
    except IncompleteDailyCandle as error:
        historical = None
        if error.historical is not None:
            day, close = error.historical
            historical = {'session_date': day.isoformat(), 'close': close}
        return {'status': 'incomplete', 'source': SOURCE, 'session_date': error.session.isoformat(), 'historical': historical}
    except ValueError:
        return {'status': 'unavailable'}

    # Ang huling completed candle lang ang sinusuri. Huwag isama sa sariling baseline.
    day, (_, _, _, close, volume) = rows[-1]
    prior = [values for _, values in rows[:-1]]
    full_window = len(prior) == PRIOR_SESSIONS
    high = max((row[1] for row in prior), default=None)
    low = min((row[2] for row in prior), default=None)
    relative = volume / fmean(row[4] for row in prior) if prior else None
    return {
        'status': 'available' if full_window else 'limited',
        'five_session_return_pct': (close / prior[-5][3] - 1) * 100 if full_window else None,
        'source': SOURCE, 'session_date': day.isoformat(), 'close': close,
        'prior_sessions': len(prior), 'required_prior_sessions': PRIOR_SESSIONS,
        'prior_high': high, 'prior_low': low, 'relative_volume': relative,
        'volume_threshold': MINIMUM_RELATIVE_VOLUME,
        'relation': ('above' if close > high else 'below' if close < low else 'inside') if full_window else None,
        'volume_meets_threshold': relative >= MINIMUM_RELATIVE_VOLUME if full_window else None,
    }