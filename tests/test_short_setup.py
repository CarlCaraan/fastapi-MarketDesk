import unittest
from datetime import date, timedelta
from unittest.mock import patch


class ShortSetupTests(unittest.TestCase):
    def test_short_break_before_wider_break_uses_prior_atr_and_aligned_benchmark(self):
        from app.modules.research.chart.short_setup import evaluate_short_setup
        first = date(2026, 9, 1)
        dates = [first + timedelta(days=i) for i in range(51)]
        close = [100] * 51
        for direction in (1, -1):
            with self.subTest(direction=direction):
                rows = [(day, (price, price + (20 if i == 38 else 2), price - (20 if i == 38 else 2), price, 100))
                        for i, (day, price) in enumerate(zip(dates, close))]
                final = 100 + 6 * direction
                rows[-1] = dates[-1], (100, max(101, final + 1), min(99, final - 1), final, 160)
                benchmark = {day: 100 for day in dates}
                facts = evaluate_short_setup(rows, 'XLK', benchmark)
                self.assertEqual(facts['signal'], 'Bullish setup' if direction == 1 else 'Bearish setup')
                self.assertEqual((facts['swing_high'], facts['swing_low']), (102, 98))
                self.assertAlmostEqual(facts['atr14'], 92 / 14, places=3)
                self.assertEqual(facts['relative_strength_pp'], 6 * direction)
                self.assertEqual(facts['relative_volume'], 1.6)
                benchmark.pop(dates[-10])
                missing = evaluate_short_setup(rows, 'XLK', benchmark)
                self.assertIsNone(missing['relative_strength_pp'])
                self.assertEqual(missing['signal'], 'Benchmark unavailable')

    def test_near_range_close_does_not_clear_atr_buffer(self):
        from app.modules.research.chart.short_setup import evaluate_short_setup
        dates = [date(2026, 9, 1) + timedelta(days=i) for i in range(21)]
        rows = [(day, (100, 102, 98, 100, 100)) for day in dates]
        rows[-1] = dates[-1], (100, 104, 99, 102.5, 200)
        facts = evaluate_short_setup(rows, 'SPY', dict.fromkeys(dates, 100))
        self.assertEqual(facts['bullish_level'], 103)
        self.assertEqual(facts['signal'], 'No short-range setup')

    def test_optional_benchmark_failure_preserves_main_analysis(self):
        from app.modules.research.market import market_data
        from app.modules.research.market.candles import summarize_daily
        first = date(2026, 9, 1)
        rows = [(first + timedelta(days=i), (100, 102, 98, 100, 100)) for i in range(50)]
        with patch.object(market_data, 'load_rows', return_value=rows), \
             patch.object(market_data, 'sector_benchmark', return_value='XLK'), \
             patch.object(market_data, 'benchmark_prices', return_value={}) as prices:
            result = market_data.load_daily('XYZ')
        experiment = result.pop('short_setup')
        self.assertEqual([call.args[0] for call in prices.call_args_list], ['XLK', 'SPY'])
        self.assertEqual(experiment['signal'], 'Benchmark unavailable')
        self.assertEqual(result, summarize_daily(rows))
