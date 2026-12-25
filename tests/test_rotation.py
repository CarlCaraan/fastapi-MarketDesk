import unittest
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.main import app
from app.modules.auth.dependencies import require_local_session
from app.modules.rotation import router, service
from app.modules.rotation.categories import BENCHMARK, CATEGORIES, COMPANIES, TRACKED


def rows(*segments, start=100.0, end=date(2026, 12, 24)):
    """Daily candles from (sessions, daily change) segments; dates only need to match."""
    closes = [start]
    for sessions, change in segments:
        for _ in range(sessions):
            closes.append(closes[-1] * (1 + change))
    first = end - timedelta(days=len(closes) - 1)
    return [(first + timedelta(days=i), (c, c * 1.01, c * .99, c, 1000)) for i, c in enumerate(closes)]


FLAT = rows((80, 0))
RISING = rows((80, .002))
SURGING = rows((60, 0), (20, .02))
FALLING = rows((80, -.004))


def build(default=FLAT, holdings=(), watchlist=(), **overrides):
    prices = {**dict.fromkeys(COMPANIES, default), BENCHMARK: FLAT, **overrides}
    return service.build_rotation(prices, holdings, watchlist)


def category(result, key):
    return next(item for item in result['categories'] if item['key'] == key)


class RotationTests(unittest.TestCase):
    def setUp(self):
        service._cache = None
        self.addCleanup(setattr, service, '_cache', None)

    def test_every_category_has_five_named_stocks(self):
        for key, _, _, symbols in CATEGORIES:
            self.assertEqual(len(set(symbols)), 5, key)
        self.assertEqual({symbol for *_, symbols in CATEGORIES for symbol in symbols}, set(COMPANIES))

    def test_status_quadrants_and_neutral_band(self):
        cases = {(5, 5): 'leading', (-5, 5): 'improving', (5, -5): 'weakening', (-5, -5): 'lagging',
                 (.99, 5): 'neutral', (5, -.99): 'neutral', (1, 1): 'leading'}
        for (strength, recent), expected in cases.items():
            self.assertEqual(service.category_status(strength, recent), expected)

    def test_ranks_stocks_by_strength_and_names_a_leader_only_above_benchmark(self):
        result = build(CRWD=RISING, PANW=SURGING, FTNT=RISING, ZS=FALLING, NET=FALLING, CRM=FALLING)
        cyber = category(result, 'cybersecurity')
        self.assertEqual((cyber['status'], cyber['leader'], cyber['stocks'][0]['symbol']), ('leading', 'PANW', 'PANW'))
        self.assertEqual([stock['trend'] for stock in cyber['stocks']], ['bullish'] * 3 + ['bearish'] * 2)
        self.assertIsNone(category(result, 'saas')['leader'])

    def test_opportunities_separate_calm_from_extended_and_require_a_favorable_category(self):
        calm = rows((56, .001), *[(1, .012), (1, -.008)] * 12)
        result = build(CRWD=calm, PANW=SURGING, FTNT=calm, CRM=calm)
        self.assertEqual({item['symbol'] for item in result['review']}, {'CRWD', 'FTNT'})
        self.assertEqual([item['symbol'] for item in result['extended']], ['PANW'])
        self.assertEqual(result['review'][0]['categories'], ['Cybersecurity'])

    def test_shared_stock_is_listed_once_with_each_favorable_category(self):
        result = build(NVDA=SURGING, MSFT=SURGING, GOOGL=SURGING, AMZN=SURGING)
        shared = [item for item in result['extended'] if item['symbol'] == 'MSFT']
        self.assertEqual([item['categories'] for item in shared], [['Artificial Intelligence', 'Cloud Computing']])

    def test_missing_short_or_misaligned_history_is_not_scored(self):
        old = rows((80, .002), end=date(2026, 12, 23))
        result = build(CRWD=[], PANW=rows((59, .002)), FTNT=old, CRM=[])
        cyber = category(result, 'cybersecurity')
        self.assertEqual((cyber['status'], cyber['strength'],
                          [(row['symbol'], row['sessions']) for row in cyber['unavailable']]), (None, None, [('CRWD', 0), ('PANW', 60), ('FTNT', 81)]))
        self.assertEqual(category(result, 'saas')['status'], 'neutral')
        with self.assertRaises(service.RotationUnavailable):
            service.build_rotation({})

    def test_tracked_tickers_join_their_category_without_changing_its_status(self):
        keys = {key for key, *_ in CATEGORIES}
        self.assertTrue(all(set(matches) <= keys for _, matches in TRACKED.values()))
        self.assertFalse(set(TRACKED) & set(COMPANIES))
        before = category(build(), 'robotics')
        result = build(holdings=('ANT', 'MSFT', 'VTI', 'XYZ'), watchlist=('MSFT', 'TSLA'),
                       ANT=rows((24, .01)), TSLA=SURGING, VTI=RISING, XYZ=RISING)
        robotics = category(result, 'robotics')
        self.assertEqual([robotics[key] for key in ('status', 'strength', 'recent')], [before[key] for key in ('status', 'strength', 'recent')])
        self.assertEqual((robotics['leader'], len(robotics['stocks'])), ('TSLA', 6))
        ai = category(result, 'ai')
        self.assertEqual([(row['symbol'], row['sessions'], row['holding']) for row in ai['unavailable']], [('ANT', 25, True)])
        microsoft = next(row for row in ai['stocks'] if row['symbol'] == 'MSFT')
        self.assertTrue(microsoft['holding'] and microsoft['watchlist'])
        self.assertEqual({row['symbol'] for row in result['outside']['stocks']}, {'VTI', 'XYZ'})

    def test_prices_are_cached_per_symbol_and_only_failures_are_retried(self):
        with patch.object(service, '_load', side_effect=lambda symbol, now: ([], None) if symbol == 'NVDA' else (FLAT, 'Yahoo Finance')) as load, \
             patch.object(service, 'monotonic', return_value=100) as clock:
            service.load_rotation()
            self.assertEqual(load.call_count, len(COMPANIES) + 1)
            load.reset_mock()
            service.load_rotation(holdings=('WMT',))
            self.assertEqual([call.args[0] for call in load.call_args_list], ['WMT'])
            load.reset_mock()
            clock.return_value = 100 + service.RETRY_SECONDS
            service.load_rotation(holdings=('WMT',))
            self.assertEqual([call.args[0] for call in load.call_args_list], ['NVDA'])

    def test_endpoint_requires_session_and_reports_outage(self):
        with TestClient(app, base_url='http://127.0.0.1:8000', client=('127.0.0.1', 4900), headers={'Sec-Fetch-Site': 'same-origin'}) as client:
            self.assertEqual(client.get('/api/v1/rotation').status_code, 401)
            app.dependency_overrides[require_local_session] = lambda: None
            self.addCleanup(app.dependency_overrides.pop, require_local_session, None)
            held = SimpleNamespace(holdings=[SimpleNamespace(symbol='MSFT', shares=1), SimpleNamespace(symbol='OLD', shares=0)])
            with patch.object(router, 'snapshot', return_value=held), patch.object(router, 'load_watchlist', return_value=['TSLA']), \
                 patch.object(service, 'load_rotation', side_effect=service.RotationUnavailable) as load:
                response = client.get('/api/v1/rotation')
            load.assert_called_once_with(('MSFT',), ('TSLA',))
            with patch.object(router, 'snapshot', side_effect=SQLAlchemyError):
                self.assertEqual(client.get('/api/v1/rotation').status_code, 503)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers['cache-control'], 'no-store')


if __name__ == '__main__':
    unittest.main()
