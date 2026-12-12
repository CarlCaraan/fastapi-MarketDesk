"""Descriptive checks on validated daily USD candles; not strategy signals."""

from statistics import fmean


def _smooth(values, period, alpha):
    if len(values) < period:
        return []
    series = [fmean(values[:period])]
    for value in values[period:]:
        series.append(series[-1] + alpha * (value - series[-1]))
    return series


def _ema(values, period):
    return _smooth(values, period, 2 / (period + 1))


def _trend(current, prior):
    return 'Rising' if current > prior else 'Falling' if current < prior else 'Flat'


def _level(close, level):
    return 'Close above' if close > level else 'Close below' if close < level else 'Close at level'


def _result(label, value=None):
    return {'label': label, 'value': round(value, 6) if value is not None else None}


def _candlestick(candles):
    o, h, low, c, _ = candles[-1]
    prior_o, _, _, prior_c, _ = candles[-2]
    if prior_c < prior_o and c > o and o <= prior_c and c >= prior_o:
        return 'Bullish engulfing shape'
    body = abs(c - o)
    if body > 0 and min(o, c) - low >= 2 * body and h - max(o, c) <= body:
        return 'Hammer-like shape'
    return 'Neither pattern detected'


def daily_technical_checks(rows, *, prior_low, relative_volume, volume_threshold):
    candles = [values for _, values in rows]
    closes = [row[3] for row in candles]
    close = closes[-1]
    changes = [b - a for a, b in zip(closes, closes[1:])]
    gains = _smooth([max(0, change) for change in changes], 14, 1 / 14)
    losses = _smooth([max(0, -change) for change in changes], 14, 1 / 14)
    rsi = [100 * gain / (gain + loss) if gain or loss else 50 for gain, loss in zip(gains, losses)]
    ema12, ema26 = _ema(closes, 12), _ema(closes, 26)
    macd = [fast - slow for fast, slow in zip(ema12[26-12:], ema26)]
    signal = _ema(macd, 9)
    histogram = [line - average for line, average in zip(macd[9-1:], signal)]
    ema20 = _ema(closes, 20)
    true_ranges = [max(h - low, abs(h - prev), abs(low - prev))
                   for prev, (_, h, low, _, _) in zip(closes, candles[1:])]
    atr = _smooth(true_ranges, 14, 1 / 14)

    def sma(period):
        if len(closes) < period:
            return None
        level = fmean(closes[-period:])
        label = _level(close, level)
        if len(closes) > period:
            label += f' · {_trend(level, fmean(closes[-period-1:-1])).lower()} average'
        return _result(label, level)

    def macd_result():
        if not histogram:
            return None
        current = histogram[-1]
        previous = histogram[-2] if len(histogram) >= 2 else None
        if previous is not None and previous <= 0 < current:
            label = 'Bullish crossover'
        elif previous is not None and previous >= 0 > current:
            label = 'Bearish crossover'
        else:
            label = 'Above signal' if current > 0 else 'Below signal' if current < 0 else 'At signal'
            if previous is not None:
                label += f' · {_trend(current, previous).lower()} histogram'
        return _result(label, current)

    return {
        'support': _result('Closed below prior low' if close < prior_low else 'Tested prior low' if candles[-1][2] <= prior_low else 'Above prior low', prior_low) if prior_low is not None else None,
        'volume': _result('Meets threshold' if relative_volume >= volume_threshold else 'Below threshold', relative_volume) if relative_volume is not None else None,
        'rsi': _result(_trend(rsi[-1], rsi[-2]) if len(rsi) >= 2 else 'One reading', rsi[-1]) if rsi else None,
        'macd': macd_result(),
        'ema20': _result('Reclaimed EMA' if len(ema20) >= 2 and closes[-2] <= ema20[-2] and close > ema20[-1] else _level(close, ema20[-1]), ema20[-1]) if ema20 else None,
        'sma50': sma(50),
        'sma200': sma(200),
        'candlestick': _result(_candlestick(candles)) if len(candles) >= 2 else None,
        'atr': _result('Daily volatility', atr[-1]) if atr else None,
    }
