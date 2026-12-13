"""Experimental daily setup, kept separate from the main decision formula."""

from statistics import fmean

from ..market.candles import MINIMUM_RELATIVE_VOLUME

SWING_SESSIONS = 5
ATR_SESSIONS = 14
RELATIVE_SESSIONS = 20
ATR_BUFFER = 0.25


def evaluate_short_setup(rows, benchmark_symbol, benchmark_closes):
    if len(rows) <= RELATIVE_SESSIONS:
        return None
    window = rows[-(RELATIVE_SESSIONS + 1):]
    _, (_, _, _, close, volume) = window[-1]
    prior = [values for _, values in window[:-1]]
    swing = prior[-SWING_SESSIONS:]
    swing_high, swing_low = max(row[1] for row in swing), min(row[2] for row in swing)
    # Use only the 14 true ranges before the signal candle, with one earlier close as anchor.
    atr = fmean(max(row[1] - row[2], abs(row[1] - prev[3]), abs(row[2] - prev[3]))
                for prev, row in zip(prior[-ATR_SESSIONS-1:-1], prior[-ATR_SESSIONS:], strict=True))
    bullish_level = swing_high + ATR_BUFFER * atr
    bearish_level = swing_low - ATR_BUFFER * atr
    relative_volume = volume / fmean(row[4] for row in prior)
    relative_strength = None
    if all(day in benchmark_closes for day, _ in window):
        first_date, first = window[0]
        last_date, _ = window[-1]
        relative_strength = 100 * (close / first[3] - benchmark_closes[last_date] / benchmark_closes[first_date])
    signal = 'No short-range setup'
    if relative_strength is None:
        signal = 'Benchmark unavailable'
    elif relative_volume >= MINIMUM_RELATIVE_VOLUME:
        if close > bullish_level and relative_strength > 0:
            signal = 'Bullish setup'
        elif close < bearish_level and relative_strength < 0:
            signal = 'Bearish setup'
    return {'signal': signal, 'swing_high': swing_high, 'swing_low': swing_low, 'atr14': round(atr, 4),
            'bullish_level': bullish_level, 'bearish_level': bearish_level,
            'relative_volume': round(relative_volume, 2), 'benchmark': benchmark_symbol,
            'relative_strength_pp': round(relative_strength, 4) if relative_strength is not None else None}