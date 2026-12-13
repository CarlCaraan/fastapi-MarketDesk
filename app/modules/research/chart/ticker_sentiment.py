"""MarketDesk's price-based per-ticker proxy, not the CNN market index."""

from math import floor


def sentiment_band(score: int) -> str:
    if score <= 24:
        return 'extreme_fear'
    if score <= 44:
        return 'fear'
    if score <= 55:
        return 'neutral'
    if score <= 74:
        return 'greed'
    return 'extreme_greed'


def _points(value: float) -> int:
    return floor(max(0, min(100, value)) + .5)


def ticker_sentiment(closes, *, prior_low, prior_high):
    # Inputs are validated, consecutive completed USD candles. No AI scores or text.
    close = closes[-1]
    range_position = 100 * (close - prior_low) / (prior_high - prior_low) if prior_high > prior_low else (
        100 if close > prior_high else 0 if close < prior_low else 50)
    momentum = 50 + 1000 * (close / closes[-6] - 1)  # −5% → 0, 0% → 50, +5% → 100.
    changes = [right - left for left, right in zip(closes[-15:-1], closes[-14:])]
    gains = sum(max(change, 0) for change in changes)
    losses = sum(max(-change, 0) for change in changes)
    rsi = 100 * gains / (gains + losses) if gains or losses else 50  # Simple-window (Cutler) RSI.
    components = {'range_position': _points(range_position), 'momentum': _points(momentum), 'rsi14': _points(rsi)}
    score = _points(sum(components.values()) / len(components))
    return {'score': score, 'band': sentiment_band(score), 'components': components}