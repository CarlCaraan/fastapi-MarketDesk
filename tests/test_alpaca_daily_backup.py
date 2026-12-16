import json
import unittest
from datetime import date, datetime, timedelta, timezone
from http.client import IncompleteRead
from io import BytesIO
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch
from zoneinfo import ZoneInfo

from app.modules.research.chart import chart_market_data
from app.modules.research.market import candles
from app.modules.research.market.daily_calendar import HOLIDAYS

NY = ZoneInfo('America/New_York')
NOW = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
END = date(2026, 12, 15)
DAYS = [day for offset in reversed(range(45)) if (day := END - timedelta(days=offset)).weekday() < 5
        and day.isoformat() not in HOLIDAYS][-24:]
ENV = {'MARKETDESK_ALPACA_KEY_ID': 'fixture-key', 'MARKETDESK_ALPACA_SECRET_KEY': 'fixture-secret'}


def yahoo_body():
    return {'chart': {'result': [{'meta': {'symbol': 'WMT', 'currency': 'USD',
            'exchangeTimezoneName': NY.key, 'dataGranularity': '1d'},
            'timestamp': [datetime.combine(day, datetime.min.time(), NY).timestamp() for day in DAYS],
            'indicators': {'quote': [{'open': [500] * 24, 'high': [550] * 24, 'low': [450] * 24,
                                      'close': [500] * 23 + [None], 'volume': [9000] * 24}]}}]}}


def sip_body():
    return {'bars': {'WMT': [dict(t=datetime.combine(day, datetime.min.time(), NY).astimezone(timezone.utc).isoformat(),
                                  o=100, h=114, l=95, c=100, v=2000) for day in DAYS]}, 'next_page_token': None}


class AlpacaDailyBackupTests(unittest.TestCase):
    def check_market(self, alpaca_body, env=ENV, *, yahoo_failure=None):
        def get_yahoo(*args, **kwargs):
            if yahoo_failure is not None:
                raise yahoo_failure
            return BytesIO(json.dumps(yahoo_body()).encode())

        with patch.dict('os.environ', env), \
             patch('app.modules.settings.alpaca_credentials._read_preference', return_value=None), \
             patch('dotenv.dotenv_values', return_value={}), \
             patch.object(candles, 'datetime', wraps=datetime) as yahoo_clock, \
             patch.object(chart_market_data, 'datetime', wraps=datetime) as chart_clock, \
             patch.object(candles, 'urlopen', side_effect=get_yahoo) as yahoo, \
             patch('urllib.request.OpenerDirector.open', return_value=BytesIO(json.dumps(alpaca_body).encode())) as sip:
            yahoo_clock.now.return_value = chart_clock.now.return_value = NOW
            result = chart_market_data.market_data_check('WMT')
        return result, yahoo, sip

    def test_ready_backup_uses_entire_split_adjusted_sip_series(self):
        body = sip_body()
        body['bars']['WMT'][-1].update(c=112, v=4000)
        result, yahoo, sip = self.check_market(body)
        self.assertEqual((result['status'], result['source']), ('available', 'Alpaca SIP'))
        self.assertEqual((result['session_date'], result['previous_session'], result['five_start']),
                         ('2026-12-15', '2026-12-14', '2026-12-08'))
        self.assertEqual((result['close'], result['prior_high'], result['prior_low'], result['relative_volume']),
                         (112, 114, 95, 2))
        self.assertAlmostEqual(result['five_session_return_pct'], 12)
        self.assertNotIn('historical_preview', result)
        self.assertEqual(yahoo.call_count, 4)
        sip.assert_called_once()
        request = sip.call_args.args[0]
        url = urlsplit(request.full_url)
        self.assertEqual((url.scheme, url.netloc, url.path), ('https', 'data.alpaca.markets', '/v2/stocks/bars'))
        query = parse_qs(url.query)
        self.assertEqual([query[k] for k in ('symbols', 'timeframe', 'feed', 'adjustment', 'asof')],
                         [['WMT'], ['1Day'], ['sip'], ['split'], ['2026-12-15']])
        self.assertEqual(datetime.fromisoformat(query['end'][0]).astimezone(NY).isoformat(), '2026-12-15T00:00:00-05:00')
        self.assertEqual(request.get_header('Apca-api-key-id'), 'fixture-key')
        self.assertEqual(request.get_header('Apca-api-secret-key'), 'fixture-secret')

    def test_untrusted_or_incomplete_sip_series_never_promotes_yahoo_candle(self):
        def alter(mutator):
            body = sip_body()
            mutator(body)
            return body

        for case, body in {
            'wrong symbol': {'bars': {'MSFT': sip_body()['bars']['WMT']}, 'next_page_token': None},
            'wrong timestamp zone': alter(lambda body: body['bars']['WMT'][-1].update(t='2026-12-15T00:00:00Z')),
            'future': alter(lambda body: body['bars']['WMT'][-1].update(t='2026-12-16T05:00:00Z')),
            'duplicate session': alter(lambda body: body['bars']['WMT'].insert(0, body['bars']['WMT'][0])),
            'stale': alter(lambda body: body['bars']['WMT'].pop()),
            'empty': alter(lambda body: body['bars']['WMT'].clear()),
            'short': alter(lambda body: body['bars']['WMT'].__delitem__(slice(0, 4))),
            'gap': alter(lambda body: body['bars']['WMT'].pop(-2)),
            'partial close': alter(lambda body: body['bars']['WMT'][-1].update(c=None)),
            'invalid range': alter(lambda body: body['bars']['WMT'][-2].update(h=94)),
            'pagination': alter(lambda body: body.update(next_page_token='not-a-complete-series')),
        }.items():
            with self.subTest(case=case):
                result, _, sip = self.check_market(body)
                sip.assert_called_once()
                self.assertEqual((result['status'], result['source']), ('incomplete', 'Yahoo Finance'))
                self.assertNotIn('fear_greed', result)
                preview = result['historical_preview']
                self.assertEqual((preview['status'], preview['session_date'], preview['previous_session'], preview['five_start']),
                                 ('available', '2026-12-14', '2026-12-11', '2026-12-07'))
                self.assertEqual(preview['close'], 500)

    def test_opt_in_requires_both_credentials(self):
        for key in ENV:
            with self.subTest(key=key):
                result, _, sip = self.check_market(sip_body(), {**ENV, key: ''})
                sip.assert_not_called()
                self.assertEqual(result['status'], 'incomplete')

    def test_yahoo_truncated_transport_uses_independent_feed(self):
        result, _, sip = self.check_market(sip_body(), yahoo_failure=IncompleteRead(b'{}', 4))
        sip.assert_called_once()
        self.assertEqual((result['status'], result['source'], result['session_date']), ('available', 'Alpaca SIP', '2026-12-15'))
