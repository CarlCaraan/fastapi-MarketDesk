import unittest
from datetime import date, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.modules.auth.dependencies import require_local_session
from app.modules.rotation import service
from app.modules.rotation.categories import BENCHMARK, CATEGORIES, COMPANIES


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


def build(default=FLAT, **overrides):
    return service.build_rotation({**dict.fromkeys(COMPANIES, default), BENCHMARK: FLAT, **overrides})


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
        self.assertEqual((cyber['status'], cyber['strength'], cyber['unavailable']), (None, None, ['CRWD', 'PANW', 'FTNT']))
        self.assertEqual(category(result, 'saas')['status'], 'neutral')
        with self.assertRaises(service.RotationUnavailable):
            service.build_rotation({})

    def test_complete_result_is_cached_and_partial_result_expires(self):
        with patch.object(service, '_load', return_value=(FLAT, 'Yahoo Finance')) as load:
            first = service.load_rotation()
            self.assertIs(service.load_rotation(), first)
            self.assertEqual(load.call_count, len(COMPANIES) + 1)
        service._cache = None
        with patch.object(service, '_load', side_effect=lambda symbol, now: ([], None) if symbol == 'NVDA' else (FLAT, 'Yahoo Finance')), \
             patch.object(service, 'monotonic', return_value=100) as clock:
            first = service.load_rotation()
            self.assertIs(service.load_rotation(), first)
            clock.return_value = 100 + service.RETRY_SECONDS
            self.assertIsNot(service.load_rotation(), first)

    def test_endpoint_requires_session_and_reports_outage(self):
        with TestClient(app, base_url='http://127.0.0.1:8000', client=('127.0.0.1', 4900), headers={'Sec-Fetch-Site': 'same-origin'}) as client:
            self.assertEqual(client.get('/api/v1/rotation').status_code, 401)
            app.dependency_overrides[require_local_session] = lambda: None
            self.addCleanup(app.dependency_overrides.pop, require_local_session, None)
            with patch.object(service, 'load_rotation', side_effect=service.RotationUnavailable):
                response = client.get('/api/v1/rotation')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers['cache-control'], 'no-store')


if __name__ == '__main__':
    unittest.main()
