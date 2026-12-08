import unittest
from datetime import datetime, timedelta
from io import BytesIO
from json import dumps
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from app.modules.news import market_reaction as reaction

NY = ZoneInfo('America/New_York')
PUB = datetime(2026, 12, 7, 10, 2, 30, tzinfo=NY)


def at(hour, minute, *, day=7, month=12):
    return datetime(2026, month, day, hour, minute, tzinfo=NY)


def chart(rows):
    return {'chart': {'error': None, 'result': [{
        'meta': {'symbol': 'AAPL', 'currency': 'USD', 'exchangeTimezoneName': NY.key,
                 'dataGranularity': '5m', 'instrumentType': 'EQUITY', 'exchangeName': 'NMS'},
        'timestamp': [int(stamp.timestamp()) for stamp, _, _ in rows],
        'indicators': {'quote': [{
            'open': [close for _, close, _ in rows], 'close': [close for _, close, _ in rows],
            'high': [close for _, close, _ in rows], 'low': [close for _, close, _ in rows],
            'volume': [volume for _, _, volume in rows],
        }]},
    }]}}


WINDOW = [(at(9, 55), 100, 10), (at(10, 0), 400, 999), (at(10, 5), 104, 100),
          (at(10, 10), 103, 110), (at(10, 15), 102, 120), (at(10, 20), 1, 999)]


class MarketReactionTests(unittest.TestCase):
    def measure(self, payload, *, published=PUB, ticker='AAPL', now=at(16, 30)):
        with patch.object(reaction, '_utc_now', return_value=now), patch.object(reaction, '_load_chart', return_value=payload):
            return reaction.measure_observed(ticker, published)

    def test_excludes_straddling_candle_and_only_sums_three_wholly_post_publication_bars(self):
        obs, reason = self.measure(chart(WINDOW))
        self.assertIsNone(reason)
        self.assertEqual(set(obs), {'ticker', 'source', 'publication_at', 'start_at', 'end_at',
                                    'start_price', 'end_price', 'change_pct', 'volume',
                                    'baseline_volume', 'relative_volume'})
        self.assertEqual((obs['ticker'], obs['source']), ('AAPL', 'Yahoo Finance'))
        self.assertEqual(datetime.fromisoformat(obs['publication_at']), PUB)
        self.assertEqual(datetime.fromisoformat(obs['start_at']), at(10, 0))
        self.assertEqual(datetime.fromisoformat(obs['end_at']), at(10, 20))
        self.assertEqual((obs['start_price'], obs['end_price'], obs['volume']), (100, 102, 330))
        self.assertAlmostEqual(obs['change_pct'], 2)
        self.assertIsNone(obs['baseline_volume'])
        self.assertIsNone(obs['relative_volume'])

    def test_exact_boundary_uses_adjacent_pre_and_post_bars(self):
        obs, reason = self.measure(chart(WINDOW), published=at(10, 5))
        self.assertIsNone(reason)
        self.assertEqual(datetime.fromisoformat(obs['start_at']), at(10, 5))
        self.assertEqual((obs['start_price'], obs['end_price'], obs['volume']), (400, 102, 330))

    def test_invalid_dates_symbols_and_nonobservability_do_not_call_provider(self):
        cases = [
            ('AAPL', PUB.replace(tzinfo=None), at(16, 30), 'timezone'),
            ('https://example.com', PUB, at(16, 30), 'ticker'),
            ('aapl', PUB, at(16, 30), 'ticker'),
            ('AAPL', at(10, 0, day=6), at(16, 30), 'no scheduled'),
            ('AAPL', at(10, 0, day=26, month=11), at(16, 30), 'no scheduled'),
            ('AAPL', at(14, 0, day=27, month=11), at(16, 30), 'outside'),
            ('AAPL', at(12, 47, day=27, month=11), at(16, 30), 'does not fit'),
            ('AAPL', at(16, 0), at(16, 30), 'outside'),
            ('AAPL', at(9, 31), at(16, 30), 'does not fit'),
            ('AAPL', at(10, 0).replace(year=2024), at(16, 30), 'calendar coverage'),
            ('AAPL', at(10, 0, day=1, month=9), at(16, 30), 'retention'),
            ('AAPL', PUB, at(10, 1), 'future'),
            ('AAPL', PUB, at(10, 39), 'settle'),
        ]
        for ticker, published, now, expected in cases:
            with self.subTest(expected=expected, published=published), patch.object(
                reaction, '_utc_now', return_value=now
            ), patch.object(reaction, '_load_chart', return_value=chart(WINDOW)) as fetch:
                obs, reason = reaction.measure_observed(ticker, published)
                self.assertIsNone(obs)
                self.assertIn(expected, reason)
                fetch.assert_not_called()

    def test_exact_settlement_cutoff_allows_reading_complete_bars(self):
        obs, reason = self.measure(chart(WINDOW), now=at(10, 40))
        self.assertIsNone(reason)
        self.assertEqual(obs['volume'], 330)

    def test_rejects_mismatched_provider_identity_or_instrument(self):
        for field, value in [('symbol', 'MSFT'), ('currency', 'CAD'), ('exchangeTimezoneName', 'UTC'),
                             ('dataGranularity', '1m'), ('instrumentType', 'ETF'), ('exchangeName', 'PNK')]:
            with self.subTest(field=field):
                payload = chart(WINDOW)
                payload['chart']['result'][0]['meta'][field] = value
                obs, reason = self.measure(payload)
                self.assertIsNone(obs)
                self.assertIn('verify', reason)

    def test_rejects_stale_missing_duplicate_and_malformed_chart_bars(self):
        stale = [(stamp - timedelta(days=3), close, volume) for stamp, close, volume in WINDOW]
        for rows in [stale, WINDOW[:3] + WINDOW[4:], WINDOW[:4] + [WINDOW[3]] + WINDOW[4:],
                     WINDOW[:4] + [(WINDOW[4][0], None, 120)] + WINDOW[5:]]:
            with self.subTest(rows=rows):
                obs, reason = self.measure(chart(rows))
                self.assertIsNone(obs)
                self.assertIn('bars', reason)
        for payload in [None, {'chart': {'result': None, 'error': {'code': 'Not Found'}}}, {}]:
            with self.subTest(payload=payload):
                obs, reason = self.measure(payload)
                self.assertIsNone(obs)
                self.assertIn('chart', reason)

    def test_baseline_is_median_of_five_prior_same_et_windows_across_daylight_saving(self):
        early_march = at(10, 2, day=9, month=3)
        target = [(early_march.replace(hour=stamp.hour, minute=stamp.minute), close, volume)
                  for stamp, close, volume in WINDOW]
        history = [(at(10, minute, day=day, month=3), 90, per_bar)
                   for day, per_bar in [(2, 40), (3, 50), (4, 30), (5, 40), (6, 1100)]
                   for minute in [5, 10, 15]]
        obs, reason = self.measure(chart(history + target), published=early_march, now=at(16, 30, day=9, month=3))
        self.assertIsNone(reason)
        self.assertEqual(obs['baseline_volume'], 120)
        self.assertAlmostEqual(obs['relative_volume'], 2.75)
        obs, reason = self.measure(chart(history[1:] + target), published=early_march, now=at(16, 30, day=9, month=3))
        self.assertIsNone(reason)
        self.assertEqual(obs['volume'], 330)
        self.assertIsNone(obs['baseline_volume'])
        self.assertIsNone(obs['relative_volume'])

    def test_baseline_skips_early_closes_and_holidays_even_for_morning_windows(self):
        published = at(10, 2, day=30, month=11)
        target = [(published.replace(hour=stamp.hour, minute=stamp.minute), close, volume)
                  for stamp, close, volume in WINDOW]
        history = [(at(10, minute, day=day, month=11), 90, per_bar)
                   for day, per_bar in [(19, 3), (20, 10), (23, 20), (24, 30), (25, 40), (26, 999), (27, 999)]
                   for minute in [5, 10, 15]]
        obs, reason = self.measure(chart(history + target), published=published)
        self.assertIsNone(reason)
        self.assertEqual(obs['baseline_volume'], 60)

    def test_fetch_uses_fixed_direct_https_and_bounded_query(self):
        with patch.object(reaction, 'HTTPSConnection') as connect, patch.object(reaction, '_utc_now', return_value=at(16, 30)):
            client = connect.return_value
            response = client.getresponse.return_value
            response.status = 200
            response.read.side_effect = BytesIO(dumps(chart(WINDOW)).encode()).read
            obs, reason = reaction.measure_observed('AAPL', PUB)
            self.assertIsNone(reason)
            self.assertEqual(obs['volume'], 330)
            connect.assert_called_once_with('query2.finance.yahoo.com', timeout=4)
            method, path = client.request.call_args.args
            target = urlsplit(path)
            self.assertEqual((method, target.netloc, target.path), ('GET', '', '/v8/finance/chart/AAPL'))
            self.assertEqual(parse_qs(target.query), {
                'period1': [str(int(at(10, 0, day=30, month=11).timestamp()))],
                'period2': [str(int(at(10, 20).timestamp()))], 'interval': ['5m'], 'includePrePost': ['false'],
            })
            response.read.assert_called_once_with(256 * 1024 + 1)
            client.close.assert_called_once()

    def test_network_failure_redirect_and_oversized_body_return_missing_observation(self):
        for status, body, message in [(302, b'', 'HTTP 302'), (429, b'', 'HTTP 429'),
                                       (200, b'x' * (256 * 1024 + 1), 'size'), (200, b'<html>', 'invalid')]:
            with self.subTest(status=status, message=message), patch.object(
                reaction, 'HTTPSConnection'
            ) as connect, patch.object(reaction, '_utc_now', return_value=at(16, 30)):
                response = connect.return_value.getresponse.return_value
                response.status = status
                response.read.return_value = body
                obs, reason = reaction.measure_observed('AAPL', PUB)
                self.assertIsNone(obs)
                self.assertIn(message, reason)
                connect.assert_called_once()
                if status != 200:
                    response.read.assert_not_called()
        with patch.object(reaction, 'HTTPSConnection', return_value=MagicMock()) as connect, patch.object(
            reaction, '_utc_now', return_value=at(16, 30)
        ):
            connect.return_value.request.side_effect = TimeoutError
            obs, reason = reaction.measure_observed('AAPL', PUB)
            self.assertIsNone(obs)
            self.assertIn('timed out', reason)
