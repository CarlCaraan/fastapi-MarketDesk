"""Compare the experimental setup with the technical portion of the 20-session rule.

Run from BackEnd: python -m scripts.research_backtest MSFT AMD WMT SNDK NVDA JPM XOM
"""

import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import fmean
from time import monotonic

from app.modules.research.market.candles import REQUIRED_SESSIONS, load_rows, summarize_daily
from app.modules.research.market.market_data import MARKET_BENCHMARK, sector_benchmark
from app.modules.research.chart.short_setup import evaluate_short_setup

HORIZON = 5


def evaluate_history(rows, benchmark, prices):
    groups = {'baseline_20': [], 'short_5': [], 'short_only': []}
    eligible = 0
    for i in range(REQUIRED_SESSIONS - 1, len(rows) - HORIZON):
        visible = rows[i + 1 - REQUIRED_SESSIONS:i + 1]
        short = evaluate_short_setup(visible, benchmark, prices)
        if short['relative_strength_pp'] is None:
            continue  # Same eligible windows for both methods.
        eligible += 1
        daily = summarize_daily(visible)
        baseline = 0
        if daily['volume_confirmed']:
            baseline = {('Uptrend', 'Breakout'): 1, ('Downtrend', 'Breakdown'): -1}.get(
                (daily['trend'], daily['range_signal']), 0)
        alternative = {'Bullish setup': 1, 'Bearish setup': -1}.get(short['signal'], 0)
        entry, exit_close = rows[i + 1][1][0], rows[i + HORIZON][1][3]
        for group, direction, high, low in (
            ('baseline_20', baseline, daily['prior_20_high'], daily['prior_20_low']),
            ('short_5', alternative, short['swing_high'], short['swing_low']),
            ('short_only', alternative if not baseline else 0, short['swing_high'], short['swing_low']),
        ):
            if direction:
                signed_return = direction * (exit_close / entry - 1)
                reentered = exit_close <= high if direction == 1 else exit_close >= low
                groups[group].append((direction, signed_return, reentered))
    return eligible, groups


def metrics(events):
    n = len(events)
    return {'signals': n, 'bullish': sum(d > 0 for d, _, _ in events),
            'bearish': sum(d < 0 for d, _, _ in events),
            'positive_directional_moves': sum(r > 0 for _, r, _ in events),
            'positive_directional_pct': round(100 * sum(r > 0 for _, r, _ in events) / n, 2) if n else None,
            'back_inside_or_through_range_at_exit': sum(reentered for _, _, reentered in events),
            'mean_directional_price_change_pct': round(100 * fmean(r for _, r, _ in events), 3) if n else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tickers', nargs='+')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    all_events = {'baseline_20': [], 'short_5': [], 'short_only': []}
    history = {}
    samples = {}
    errors = {}
    hour = int(monotonic() // 3600)
    for ticker in dict.fromkeys(t.upper() for t in args.tickers):
        try:
            rows = load_rows(ticker, period='2y', limit=None)
            symbol = sector_benchmark(ticker, hour)
            for candidate in dict.fromkeys((symbol, MARKET_BENCHMARK)):
                try:
                    if candidate not in history:
                        history[candidate] = {day: values[3] for day, values in load_rows(candidate, period='2y', limit=None)}
                    symbol = candidate
                    break
                except ValueError:
                    continue
            else:
                raise ValueError('Benchmark history unavailable.')
            eligible, groups = evaluate_history(rows, symbol, history[symbol])
            if not eligible:
                raise ValueError('Insufficient overlapping completed sessions.')
            samples[ticker] = {'benchmark': symbol, 'first_loaded': rows[0][0].isoformat(),
                               'last_loaded': rows[-1][0].isoformat(), 'eligible_sessions': eligible,
                               'metrics': {name: metrics(events) for name, events in groups.items()}}
            for name, events in groups.items():
                all_events[name].extend(events)
        except ValueError as error:
            errors[ticker] = str(error)
    if not samples:
        raise SystemExit(f'No valid sample: {errors}')
    report = {'source': 'Yahoo Finance daily OHLCV; sector via Nasdaq current company profile, SPY market fallback',
              'window_requested': '2y', 'horizon_sessions': HORIZON, 'entry': 'next regular open',
              'exit': 'fifth following regular close', 'eligible_sessions': sum(v['eligible_sessions'] for v in samples.values()),
              'benchmark_counts': dict(Counter(v['benchmark'] for v in samples.values())),
              'limitations': ['Price changes only; no archived news, screenshots, phase, dividends, fees, slippage, or borrowing costs.',
                              'Baseline is the technical gate, not the full production AI formula.',
                              'Events can overlap; this is not a portfolio simulation or a calibrated accuracy estimate.',
                              'Tickers were selected for this comparison and sectors use current metadata.'],
              'results': {name: metrics(events) for name, events in all_events.items()}, 'tickers': samples, 'errors': errors}
    output = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(output + '\n', encoding='utf-8')
    print(output)


if __name__ == '__main__':
    main()
