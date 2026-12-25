import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch


def candles(close, volume, count=21):
    end = date(2026, 12, 4)
    days = [end - timedelta(days=i) for i in reversed(range(40)) if (end - timedelta(days=i)).weekday() < 5][-count:]
    return [(day, (100, 110, 90, 100, 1000)) for day in days[:-1]] + [
        (end, (100, max(110, close), min(90, close), close, volume))]


class MarketDataCheckTests(unittest.TestCase):
    def setUp(self):
        # Yahoo parser/preview fixtures must never use locally configured Alpaca keys.
        backup = patch('app.modules.research.market.alpaca_daily.load_backup_rows', return_value=[])
        backup.start()
        self.addCleanup(backup.stop)

    def test_newer_verified_history_wins_over_longer_older_history(self):
        from app.modules.research.market import candles as source
        from app.modules.research.chart import chart_market_data
        history = candles(102, 1000)
        latest = (date(2026, 12, 7), (100, 110, 90, 105, 1000))
        observations = [source.IncompleteDailyCandle(date(2026, 12, 8), (history[-1][0], 102), history),
                        source.IncompleteDailyCandle(date(2026, 12, 8), (latest[0], 105), [latest])]
        with patch.object(chart_market_data, 'load_rows', side_effect=observations):
            result = chart_market_data.market_data_check('TEST')
        self.assertEqual(result['historical']['session_date'], '2026-12-07')
        self.assertEqual(result['historical_preview']['close'], 105)

    def test_failed_short_retry_preserves_specific_incomplete_observation(self):
        from app.modules.research.market import candles as source
        from app.modules.research.chart import chart_market_data
        from app.modules.research.models import decision_summary
        history = candles(102, 1000)
        missing = source.IncompleteDailyCandle(date(2026, 12, 7), (history[-1][0], 102), history)
        with patch.object(chart_market_data, 'load_rows', side_effect=[missing, ValueError('feed unavailable')]):
            result = chart_market_data.market_data_check('TEST')
        self.assertEqual((result['status'], result['session_date']), ('incomplete', '2026-12-07'))
        self.assertEqual(result['historical']['close'], 102)
        self.assertIn('fear_greed', result['historical'])
        self.assertNotIn('relative_volume', result)
        self.assertEqual(decision_summary.summarize_decision(result, None, [], timeout=20)['reason'], 'daily_incomplete')

    def test_indicator_checks_are_measured_from_daily_candles(self):
        from app.modules.research.chart.chart_market_data import market_data_check
        rows = [(date(2026, 12, 4) - timedelta(days=200 - i), (100, 110, 90, 100, 1000)) for i in range(201)]
        with patch('app.modules.research.chart.chart_market_data.load_rows', return_value=rows):
            result = market_data_check('TEST')
        checks = result['technical_checks']
        self.assertEqual(len(checks), 9)
        self.assertEqual({key: checks[key]['value'] for key in checks if key != 'candlestick'},
                         dict(rsi=50, macd=0, ema20=100, sma50=100, sma200=100, atr=20, support=90, volume=1))
        self.assertEqual(checks['candlestick']['label'], 'Neither pattern detected')
        self.assertEqual(result['prior_sessions'], 20)

    def test_complete_prior_window_can_score_as_history_but_not_daily_bias(self):
        from app.modules.research.market import candles as source
        from app.modules.research.chart import chart_market_data
        from app.modules.research.models import decision_summary
        days = [date(2026, 12, 7) - timedelta(days=i) for i in reversed(range(40))]
        from app.modules.research.market.daily_calendar import HOLIDAYS
        days = [day for day in days if day.weekday() < 5 and day.isoformat() not in HOLIDAYS][-22:]
        times = [datetime(day.year, day.month, day.day, 15, tzinfo=timezone.utc).timestamp() for day in days]
        series = [100] * 21
        quote = {'open': series + [100], 'high': series + [100], 'low': series + [100], 'close': series + [None], 'volume': [1000] * 22}
        payload = {'chart': {'result': [{'meta': {'symbol': 'TEST', 'currency': 'USD', 'exchangeTimezoneName': 'America/New_York',
                    'dataGranularity': '1d', 'currentTradingPeriod': {'regular': {'end': datetime(2026, 12, 7, 21, tzinfo=timezone.utc).timestamp()}}},
                    'timestamp': times, 'indicators': {'quote': [quote]}}]}}
        now = datetime(2026, 12, 8, 1, tzinfo=timezone.utc)
        with patch.object(chart_market_data, 'load_rows', side_effect=lambda ticker, **kw: source.completed_rows(
                payload, ticker, now, kw['limit'], require_settled_session=True)), patch.object(decision_summary, 'ask_nimble') as ask:
            result = chart_market_data.market_data_check('TEST')
            decision = decision_summary.summarize_decision(result, None, [], timeout=20)
        self.assertEqual(result['status'], 'incomplete')
        self.assertEqual(result['historical']['session_date'], '2026-12-04')
        self.assertEqual(result['historical']['fear_greed']['score'], 50)
        self.assertNotIn('fear_greed', result)
        self.assertEqual(decision['reason'], 'daily_incomplete')
        ask.assert_not_called()

    def test_missing_latest_close_exposes_only_historical_context(self):
        import json
        from io import BytesIO
        from app.modules.research.market import candles as source
        from app.modules.research.chart import chart_market_data
        from app.modules.research.models import decision_summary

        now = datetime(2026, 12, 8, 1, tzinfo=timezone.utc)
        times = [datetime(2026, 12, d, 15, tzinfo=timezone.utc).timestamp() for d in (4, 7)]
        quote = {'open': [125, 118], 'high': [128, 120], 'low': [112, 113], 'close': [126, None], 'volume': [1000, 900]}
        payload = {'chart': {'result': [{'meta': {'symbol': 'TEST', 'currency': 'USD', 'exchangeTimezoneName': 'America/New_York',
                    'dataGranularity': '1d', 'currentTradingPeriod': {'regular': {'end': datetime(2026, 12, 7, 21, tzinfo=timezone.utc).timestamp()}}},
                    'timestamp': times, 'indicators': {'quote': [quote]}}]}}
        with patch.object(source, 'datetime', wraps=datetime) as clock, \
             patch.object(source, 'urlopen', side_effect=lambda *a, **kw: BytesIO(json.dumps(payload).encode())), \
             patch.object(decision_summary, 'ask_nimble') as ask:
            clock.now.return_value = now
            result = chart_market_data.market_data_check('TEST')
            decision = decision_summary.summarize_decision(result, None, [], timeout=20)
        preview = result['historical_preview']
        self.assertEqual({key: value for key, value in result.items() if key != 'historical_preview'},
                         {'status': 'incomplete', 'source': 'Yahoo Finance', 'session_date': '2026-12-07',
                          'historical': {'session_date': '2026-12-04', 'close': 126}})
        self.assertEqual((preview['status'], preview['source'], preview['session_date'], preview['close']),
                         ('limited', 'Yahoo Finance', '2026-12-04', 126))
        self.assertIsNone(preview['previous_session'])
        self.assertIsNone(preview['five_start'])
        self.assertIsNone(preview['fear_greed'])
        self.assertNotIn('historical_preview', preview)
        self.assertEqual((decision['label'], decision['reason'], decision['score']), ('insufficient_data', 'daily_incomplete', None))
        self.assertEqual(decision['evidence_checklist']['daily_data'], 'incomplete')
        self.assertTrue(all(decision['evidence_checklist'][k] == 'unavailable' for k in ('range', 'volume', 'momentum')))
        ask.assert_not_called()

        # A complete mirror response still wins over the earlier incomplete payload.
        incomplete = json.dumps(payload).encode()
        quote['close'][-1] = 117
        with patch.object(source, 'datetime', wraps=datetime) as clock, \
             patch.object(source, 'urlopen', side_effect=[BytesIO(incomplete), BytesIO(json.dumps(payload).encode())]):
            clock.now.return_value = now
            recovered = chart_market_data.market_data_check('TEST')
        self.assertEqual((recovered['status'], recovered['session_date'], recovered['close']), ('limited', '2026-12-07', 117))

    def test_historical_preview_retains_latest_contiguous_valid_suffix(self):
        from app.modules.research.market import candles as source
        from app.modules.research.chart import chart_market_data
        days = [datetime(2026, 12, day, 15, tzinfo=timezone.utc) for day in (9, 10, 11, 14, 15)]
        bars = {'open': [99] * 5, 'high': [101] * 5, 'low': [98] * 5,
                'close': [100, None, 99, 98, None], 'volume': [1000] * 5}
        payload = {'chart': {'result': [{'meta': {'symbol': 'TEST', 'currency': 'USD',
                   'exchangeTimezoneName': 'America/New_York', 'dataGranularity': '1d',
                   'currentTradingPeriod': {'regular': {'end': datetime(2026, 12, 15, 21, tzinfo=timezone.utc).timestamp()}}},
                   'timestamp': [day.timestamp() for day in days], 'indicators': {'quote': [bars]}}]}}
        now = datetime(2026, 12, 16, 1, tzinfo=timezone.utc)
        with patch.object(chart_market_data, 'load_rows', side_effect=lambda ticker, **kw: source.completed_rows(
                payload, ticker, now, kw['limit'], require_settled_session=True)):
            daily = chart_market_data.market_data_check('TEST')
        preview = daily['historical_preview']
        self.assertEqual((preview['session_date'], preview['previous_session'], preview['prior_sessions']),
                         ('2026-12-14', '2026-12-11', 1))
        self.assertIsNone(preview['fear_greed'])

    def test_absent_yahoo_session_retains_historical_preview(self):
        from app.modules.research.market import candles as source
        from app.modules.research.chart import chart_market_data
        friday = datetime(2026, 12, 11, 15, tzinfo=timezone.utc)
        now = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
        data = {'meta': {'symbol': 'TEST', 'currency': 'USD', 'exchangeTimezoneName': 'America/New_York',
                         'dataGranularity': '1d'}, 'timestamp': [friday.timestamp()],
                'indicators': {'quote': [{name: [100] for name in ('open', 'high', 'low', 'close', 'volume')}]}}
        with patch.object(chart_market_data, 'load_rows', side_effect=lambda ticker, **kw: source.completed_rows(
                {'chart': {'result': [data]}}, ticker, now, kw['limit'], require_settled_session=True)):
            result = chart_market_data.market_data_check('TEST')
        self.assertEqual((result['status'], result.get('session_date')), ('incomplete', '2026-12-15'))
        self.assertEqual(result['historical_preview']['session_date'], '2026-12-11')

    def test_missing_friday_is_rejected_even_after_metadata_moves_to_monday(self):
        from app.modules.research.market.candles import completed_rows
        now = datetime(2026, 12, 7, 15, tzinfo=timezone.utc)
        thursday = datetime(2026, 12, 3, 15, tzinfo=timezone.utc)
        data = {'meta': {'symbol': 'TEST', 'currency': 'USD', 'exchangeTimezoneName': 'America/New_York',
                         'dataGranularity': '1d', 'regularMarketTime': now.timestamp()},
                'timestamp': [thursday.timestamp()],
                'indicators': {'quote': [{name: [100] for name in ('open', 'high', 'low', 'close', 'volume')}]}}
        with self.assertRaisesRegex(ValueError, 'Scheduled daily session'):
            completed_rows({'chart': {'result': [data]}}, 'TEST', now, require_settled_session=True)

    def test_baseline_skips_holiday_but_not_missing_trading_day(self):
        from app.modules.research.market.candles import completed_rows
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
        from app.modules.research.market.candles import completed_rows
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
        from app.modules.research.chart.chart_market_data import market_data_check
        for close, volume, relation, meets in ((110, 1000, 'inside', False), (115, 1200, 'above', False),
                                                (85, 1500, 'below', True)):
            with self.subTest(close=close), patch('app.modules.research.chart.chart_market_data.load_rows', return_value=candles(close, volume)):
                result = market_data_check('TEST')
                self.assertEqual(result['status'], 'available')
                self.assertIn('score', result['fear_greed'])
                self.assertEqual((result['window_high'], result['window_sessions']), (max(110, close), 21))
                self.assertEqual((result['session_date'], result['close'], result['prior_high'], result['prior_low']), ('2026-12-04', close, 110, 90))
                self.assertEqual((result['relation'], result['relative_volume'], result['volume_meets_threshold']), (relation, volume / 1000, meets))

    def test_short_history_never_passes_confirmation(self):
        from app.modules.research.chart.chart_market_data import market_data_check
        with patch('app.modules.research.chart.chart_market_data.load_rows', return_value=candles(115, 2000, 9)):
            result = market_data_check('TEST')
        self.assertEqual((result['status'], result['prior_sessions']), ('limited', 8))
        self.assertIsNone(result['relation'])
        self.assertIsNone(result['volume_meets_threshold'])
        self.assertIsNone(result['fear_greed'])
        self.assertIsNone(result['technical_checks']['sma200'])

    def test_unavailable_or_stale_has_no_metrics(self):
        from app.modules.research.chart.chart_market_data import market_data_check
        with patch('app.modules.research.chart.chart_market_data.load_rows', side_effect=ValueError('Latest completed daily candle is stale.')):
            self.assertEqual(market_data_check('TEST'), {'status': 'unavailable'})