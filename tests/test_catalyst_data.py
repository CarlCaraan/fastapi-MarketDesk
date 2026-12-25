import json
import unittest
from io import BytesIO
from datetime import date, timedelta
from unittest.mock import patch


class CatalystDataTests(unittest.TestCase):
    def test_failed_sector_lookup_is_retried_but_a_real_answer_is_cached(self):
        from app.modules.research.market import market_data as module
        module._load_sector_benchmark.cache_clear()
        self.addCleanup(module._load_sector_benchmark.cache_clear)
        profile = {'data': {'Symbol': {'value': 'MSFT'}, 'Sector': {'value': 'Technology'}}}
        replies = [OSError('timeout'), BytesIO(b'{"data": null}'), BytesIO(json.dumps(profile).encode())]
        with patch.object(module, 'urlopen', side_effect=replies) as request:
            self.assertEqual([module.sector_benchmark('MSFT', 7) for _ in range(4)], ['SPY', 'SPY', 'XLK', 'XLK'])
        self.assertEqual(request.call_count, 3)

    def test_sentiment_uses_verified_backup_when_yahoo_is_missing(self):
        from app.modules.research.market import catalyst_data as module
        days = [date(2026, 12, day) for day in (7, 8, 9, 10, 11, 14, 15)]
        def backup(symbol, now, **kwargs):
            if symbol == 'QQQ':
                return []
            return [(day, (price,) * 4 + (100,)) for day, price in zip(days, range(100, 107))]
        with patch.object(module, 'load_rows', side_effect=ValueError('missing close')), \
             patch.object(module, 'load_backup_rows', backup, create=True), \
             patch.object(module, '_safe_rate', return_value=None), \
             patch.object(module, 'load_vix', return_value={days[-2]: 20, days[-1]: 21}):
            result = module.load_context('MSFT', '3674')['sentiment']
        self.assertIsNotNone(result)
        self.assertEqual(result['session'], '2026-12-15')
        self.assertAlmostEqual(result['broad']['five'], (106 / 101 - 1) * 100)
        self.assertIsNone(result['nasdaq'])
        self.assertEqual(result['price_sources'], ['Alpaca SIP'])
        self.assertEqual(result['vix']['point_change'], 1)

    def test_sentiment_compares_matching_sessions_without_inventing_missing_readings(self):
        from app.modules.research.market.market_sentiment import sentiment_snapshot
        days = [date(2026, 12, d) for d in (4, 7, 8, 9, 10, 11)]
        def rows(start, end):
            return list(zip(days, [(p, p, p, p, 100) for p in [start] * 5 + [end]], strict=True))
        stock, spy, qqq = rows(100, 95), rows(100, 98), rows(100, 97)
        sector, equal_weight = rows(100, 96), rows(100, 99)
        result = sentiment_snapshot(stock, spy, qqq, 'SOXX', sector, equal_weight, {days[-2]: 20, days[-1]: 21.5})
        self.assertEqual(result['session'], '2026-12-11')
        self.assertEqual(result['five_start'], '2026-12-04')
        self.assertEqual(result['market_read'], 'decline_alongside_market')
        self.assertAlmostEqual(result['sector_gap']['one'], -1)
        self.assertAlmostEqual(result['breadth_gap']['five'], 1)
        self.assertEqual(result['vix'], {'close': 21.5, 'point_change': 1.5})

        missing = sentiment_snapshot(stock, spy, qqq[:-1], 'SOXX', sector[1:], equal_weight, {days[-2]: 20})
        self.assertIsNone(missing['nasdaq'])
        self.assertIsNone(missing['market_read'])
        self.assertIsNone(missing['sector_gap']['five'])
        self.assertIsNone(missing['vix'])

    def test_vix_values_ignore_invalid_observations(self):
        from app.modules.research.market.market_sentiment import parse_vix
        raw = 'DATE,OPEN,HIGH,LOW,CLOSE\n12/10/2026,19,21,18,20.5\n12/11/2026,19,21,18,.\n12/12/2026,19,21,18,NaN\n12/13/2026,19,21,18,0\n'
        self.assertEqual(parse_vix(raw), {date(2026, 12, 10): 20.5})

    def test_market_comparison_rejects_misaligned_sessions(self):
        from app.modules.research.market.catalyst_data import market_snapshot
        def rows(prices):
            return [(date(2026, 12, 1) + timedelta(days=i), (p, p, p, p, 100)) for i, p in enumerate(prices)]
        stock = rows([100, 102, 104, 106, 108, 110, 105])
        result = market_snapshot(stock, rows([100] * 6 + [99]), 'XLK', rows([100] * 6))
        self.assertAlmostEqual(result['stock_pct'], -100 / 22)
        self.assertAlmostEqual(result['prior_five_pct'], 10)
        self.assertAlmostEqual(result['market_pct'], -1)
        self.assertIsNone(result['sector'])

    def test_rate_reading_reports_last_actual_change_not_latest_observation(self):
        from app.modules.research.market.catalyst_data import rate_snapshot
        rows = 'observation_date,DFEDTARU\n2026-12-09,4.00\n2026-12-10,3.75\n2026-12-11,3.75\n2026-12-12,.\n'
        self.assertEqual(rate_snapshot(rows, date(2026, 12, 12)), {'rate': 3.75, 'as_of': '2026-12-11', 'change_date': '2026-12-10', 'change_bp': -25})