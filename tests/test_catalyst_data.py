import unittest
from datetime import date, timedelta


class CatalystDataTests(unittest.TestCase):
    def test_market_comparison_rejects_misaligned_sessions(self):
        from app.modules.research.catalyst_data import market_snapshot
        def rows(prices):
            return [(date(2026, 12, 1) + timedelta(days=i), (p, p, p, p, 100)) for i, p in enumerate(prices)]
        stock = rows([100, 102, 104, 106, 108, 110, 105])
        result = market_snapshot(stock, rows([100] * 6 + [99]), 'XLK', rows([100] * 6))
        self.assertAlmostEqual(result['stock_pct'], -100 / 22)
        self.assertAlmostEqual(result['prior_five_pct'], 10)
        self.assertAlmostEqual(result['market_pct'], -1)
        self.assertIsNone(result['sector'])

    def test_rate_reading_reports_last_actual_change_not_latest_observation(self):
        from app.modules.research.catalyst_data import rate_snapshot
        rows = 'observation_date,DFEDTARU\n2026-12-09,4.00\n2026-12-10,3.75\n2026-12-11,3.75\n2026-12-12,.\n'
        self.assertEqual(rate_snapshot(rows, date(2026, 12, 12)), {'rate': 3.75, 'as_of': '2026-12-11', 'change_date': '2026-12-10', 'change_bp': -25})