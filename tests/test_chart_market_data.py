import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch


def candles(close, volume, count=21):
    end = date(2026, 12, 4)
    days = [end - timedelta(days=i) for i in reversed(range(40)) if (end - timedelta(days=i)).weekday() < 5][-count:]
    return [(day, (100, 110, 90, 100, 1000)) for day in days[:-1]] + [
        (end, (100, max(110, close), min(90, close), close, volume))]


class MarketDataCheckTests(unittest.TestCase):
    def test_missing_friday_is_rejected_even_after_metadata_moves_to_monday(self):
        from app.modules.research.candles import completed_rows
        now = datetime(2026, 12, 7, 15, tzinfo=timezone.utc)
        thursday = datetime(2026, 12, 3, 15, tzinfo=timezone.utc)
        data = {'meta': {'symbol': 'TEST', 'currency': 'USD', 'exchangeTimezoneName': 'America/New_York',
                         'dataGranularity': '1d', 'regularMarketTime': now.timestamp()},
                'timestamp': [thursday.timestamp()],
                'indicators': {'quote': [{name: [100] for name in ('open', 'high', 'low', 'close', 'volume')}]}}
        with self.assertRaisesRegex(ValueError, 'Scheduled daily session'):
            completed_rows({'chart': {'result': [data]}}, 'TEST', now, require_settled_session=True)

    def test_baseline_skips_holiday_but_not_missing_trading_day(self):
        from app.modules.research.candles import completed_rows
        now = datetime(2026, 12, 1, 15, tzinfo=timezone.utc)
        days = [datetime(2026, 11, day, 15, tzinfo=timezone.utc) for day in (25, 27, 30)]
        data = {'meta': {'symbol': 'TEST', 'currency': 'USD', 'exchangeTimezoneName': 'America/New_York',
                         'dataGranularity': '1d'}}
        payload = {'chart': {'result': [data]}}
        for indexes, valid in (((0, 1, 2), True), ((0, 2), False)):
            with self.subTest(indexes=indexes):
                data['timestamp'] = [days[i].timestamp() for i in indexes]
                data['indicators'] = {'quote': [{name: [100] * len(indexes) for name in ('open', 'high', 'low', 'close', 'volume')}]}
                if valid:
                    self.assertEqual(len(completed_rows(payload, 'TEST', now, require_settled_session=True)), 3)
                else:
                    with self.assertRaisesRegex(ValueError, 'Scheduled daily session'):
                        completed_rows(payload, 'TEST', now, require_settled_session=True)

    def test_feed_missing_latest_published_session_cannot_use_older_close(self):
        from app.modules.research.candles import completed_rows
        now = datetime(2026, 12, 7, 14, tzinfo=timezone.utc)
        thursday = datetime(2026, 12, 3, 15, tzinfo=timezone.utc)
        friday_close = datetime(2026, 12, 4, 21, tzinfo=timezone.utc)
        data = {'meta': {'symbol': 'TEST', 'currency': 'USD', 'exchangeTimezoneName': 'America/New_York',
                         'dataGranularity': '1d', 'regularMarketTime': friday_close.timestamp()},
                'timestamp': [thursday.timestamp()],
                'indicators': {'quote': [{name: [100] for name in ('open', 'high', 'low', 'close', 'volume')}]}}
        payload = {'chart': {'result': [data]}}
        with self.assertRaisesRegex(ValueError, 'Latest published regular session'):
            completed_rows(payload, 'TEST', now, require_settled_session=True)
        self.assertEqual(completed_rows(payload, 'TEST', now)[-1][0], thursday.date())

    def test_range_and_volume_use_only_prior_candles(self):
        from app.modules.research.chart_market_data import market_data_check
        for close, volume, relation, meets in ((110, 1000, 'inside', False), (115, 1200, 'above', False),
                                                (85, 1500, 'below', True)):
            with self.subTest(close=close), patch('app.modules.research.chart_market_data.load_rows', return_value=candles(close, volume)):
                result = market_data_check('TEST')
                self.assertEqual(result['status'], 'available')
                self.assertEqual((result['session_date'], result['close'], result['prior_high'], result['prior_low']), ('2026-12-04', close, 110, 90))
                self.assertEqual((result['relation'], result['relative_volume'], result['volume_meets_threshold']), (relation, volume / 1000, meets))

    def test_short_history_never_passes_confirmation(self):
        from app.modules.research.chart_market_data import market_data_check
        with patch('app.modules.research.chart_market_data.load_rows', return_value=candles(115, 2000, 9)):
            result = market_data_check('TEST')
        self.assertEqual((result['status'], result['prior_sessions']), ('limited', 8))
        self.assertIsNone(result['relation'])
        self.assertIsNone(result['volume_meets_threshold'])

    def test_unavailable_or_stale_has_no_metrics(self):
        from app.modules.research.chart_market_data import market_data_check
        with patch('app.modules.research.chart_market_data.load_rows', side_effect=ValueError('Latest completed daily candle is stale.')):
            self.assertEqual(market_data_check('TEST'), {'status': 'unavailable'})