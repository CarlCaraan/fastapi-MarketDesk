import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app.modules.research.models import service


class CandleTests(unittest.TestCase):
    def test_short_history_is_observable_but_cannot_issue_a_trade_signal(self):
        from app.modules.research.market.candles import parse_daily
        now = datetime(2026, 12, 4, 15, tzinfo=timezone.utc)
        dates = [(now - timedelta(days=i)).timestamp() for i in range(10, -1, -1)]
        closes = list(range(100, 110)) + [999]  # Last candle is still open.
        payload = {'chart': {'result': [{'meta': {'symbol': 'XYZ', 'currency': 'USD',
                   'exchangeTimezoneName': 'America/New_York', 'dataGranularity': '1d'}, 'timestamp': dates,
                   'indicators': {'quote': [{'open': closes, 'high': closes, 'low': closes,
                                             'close': closes, 'volume': [100] * 11}]}}]}}
        news = {'title': 'XYZ reports results', 'source': 'Publisher', 'published_at': '2026-12-04',
                'url': 'https://example.com/news'}
        with patch.object(service, 'load_daily', side_effect=lambda ticker: parse_daily(payload, ticker, now)), \
             patch.object(service, 'snapshot', return_value={'articles': [news]}), \
             patch.object(service, 'pattern_references', return_value=[]), \
             patch.object(service, 'run_ollama', return_value={'indicator': 'Sell', 'explanation': 'Sell now.'}) as model:
            result = service.generate(service.ResearchInput(ticker='XYZ', market_phase='regular'), 'Watchlist')
        self.assertEqual(result['indicator'], 'Limited History')
        self.assertNotIn('readiness', result)
        facts = result['daily_technical']
        self.assertEqual((facts['session_count'], facts['required_sessions'], facts['close'], facts['prior_sessions']), (10, 50, 109, 9))
        self.assertIsNone(facts['sma50'])
        self.assertIsNone(facts['trend'])
        self.assertNotIn('Sell now', result['explanation'])
        self.assertEqual(model.call_args.args[0]['news'][0]['title'], news['title'])
        self.assertIn('above the available prior range', result['explanation'])

    def test_limited_history_highlights_a_supplied_headline_without_model_prose(self):
        daily = {'session_count': 10, 'range_signal': 'Inside range'}
        article = {'title': 'XYZ reports results', 'source': 'Publisher', 'published_at': '2026-12-04',
                   'url': 'https://example.com/news'}
        with patch.object(service, 'load_daily', return_value=daily), \
             patch.object(service, 'snapshot', return_value={'articles': [article]}), \
             patch.object(service, 'pattern_references', return_value=[]), \
             patch.object(service, 'run_ollama', return_value={'headline_index': 0}):
            result = service.generate(service.ResearchInput(ticker='XYZ', market_phase='regular'), 'Watchlist')
        self.assertIn('Publisher headline: “XYZ reports results”', result['explanation'])
        self.assertIn('within the available prior range', result['explanation'])

    def test_completed_close_breaks_prior_range_with_volume(self):
        from app.modules.research.market.candles import parse_daily
        now = datetime(2026, 12, 4, 15, tzinfo=timezone.utc)
        dates = [(now - timedelta(days=days)).replace(hour=14, minute=30) for days in reversed(range(90))
                 if (now - timedelta(days=days)).weekday() < 5]
        closes = [100 + i for i in range(len(dates) - 2)] + [180, 250]
        quote = {'open': closes, 'high': [v + 1 for v in closes], 'low': [v - 1 for v in closes],
                 'close': closes, 'volume': [100] * (len(dates) - 2) + [200, 1000]}
        payload = {'chart': {'result': [{'meta': {'symbol': 'XYZ', 'currency': 'USD',
                   'exchangeTimezoneName': 'America/New_York'}, 'timestamp': [x.timestamp() for x in dates],
                   'indicators': {'quote': [quote]}}]}}
        facts = parse_daily(payload, 'XYZ', now)
        self.assertEqual((facts['session_date'], facts['close'], facts['trend'], facts['range_signal'], facts['relative_volume']),
                         ('2026-12-03', 180, 'Uptrend', 'Breakout', 2.0))
        stale = now + timedelta(days=9)
        self.assertRaises(ValueError, parse_daily, payload, 'XYZ', stale)
        self.assertRaises(ValueError, parse_daily, payload, 'OTHER', now)
        quote['volume'][-2] = None
        self.assertRaises(ValueError, parse_daily, payload, 'XYZ', now)

    def test_unavailable_prices_are_not_hold_and_skip_the_model(self):
        with patch.object(service, 'load_daily', side_effect=ValueError('Not enough completed daily candles.')), \
             patch.object(service, 'run_ollama') as model:
            result = service.generate(service.ResearchInput(ticker='XYZ', market_phase='overnight'), 'Watchlist')
        model.assert_not_called()
        self.assertEqual(result['indicator'], 'Insufficient Data')
        self.assertNotIn('readiness', result)
        self.assertIn('daily candles', result['explanation'])
