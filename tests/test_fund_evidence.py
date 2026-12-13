import unittest
from datetime import date, datetime, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.main import app
from app.modules.auth.dependencies import require_local_session
from app.modules.research import router

_NASDAQ_CSV = b'''observation_date,NASDAQXNDX
2026-12-04,32908.97
2026-12-07,32371.37
2026-12-08,32661.84
2026-12-09,32859.33
2026-12-10,31791.87
2026-12-11,32202.58
'''


class FundEvidenceRouteTests(unittest.TestCase):
    path = '/api/v1/research/fund-evidence'

    def test_route_uses_private_tracked_guard_and_returns_unavailable_for_unregistered_fund(self):
        client = TestClient(app)
        self.assertIn(client.get(self.path, params={'ticker': 'QQQM'}).status_code, (401, 403))
        with patch.dict(app.dependency_overrides, {require_local_session: lambda: None}), \
             patch.object(router, 'snapshot') as holdings, \
             patch.object(router, 'load_watchlist', return_value=['SPY']):
            holdings.return_value.holdings = []
            self.assertEqual(client.get(self.path, params={'ticker': 'QQQM'}).status_code, 422)
            self.assertEqual(client.get(self.path, params={'ticker': 'qqqm'}).status_code, 422)
            response = client.get(self.path, params={'ticker': 'SPY'})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertEqual(response.json()['ticker'], 'SPY')
            self.assertEqual(response.json()['status'], 'unavailable')
            self.assertIsNone(response.json()['nav_return_pct'])
            self.assertEqual(response.json()['disclosure']['status'], 'incomplete')
            self.assertEqual(response.json()['disclosure']['examined'], 0)
            holdings.side_effect = SQLAlchemyError()
            self.assertEqual(client.get(self.path, params={'ticker': 'SPY'}).status_code, 503)

    def test_registered_holdings_return_official_one_year_nav_index_and_exact_fund_disclosure(self):
        client = TestClient(app)
        for ticker, expense, nav, index, benchmark, series, share_class, phrase in (
            ('QQQM', 0.15, 23.79, 24.00, 'Nasdaq-100 Index', 'S000069448', 'C000221604', 'methodology'),
            ('VTI', 0.03, 15.33, 15.33, 'Morningstar US Total Market Index', 'S000002848', 'C000007808',
             'Vanguard Capital Management'),
        ):
            with self.subTest(ticker=ticker), \
                 patch.dict(app.dependency_overrides, {require_local_session: lambda: None}), \
                 patch.object(router, 'snapshot', return_value=SimpleNamespace(
                     holdings=[SimpleNamespace(symbol=ticker, shares=1)])), \
                 patch.object(router, 'load_watchlist') as watchlist, \
                 patch('app.modules.research.evidence.fund_evidence.date', wraps=date) as clock, \
                 patch('app.modules.research.evidence.fund_evidence.urlopen',
                       return_value=BytesIO(_NASDAQ_CSV)) as download, \
                 patch('app.modules.research.evidence.fund_evidence.datetime') as timestamp:
                clock.today.return_value = date(2026, 12, 13)
                timestamp.now.return_value = datetime(2026, 12, 13, 12, tzinfo=timezone.utc)
                response = client.get(self.path, params={'ticker': ticker})
                watchlist.assert_not_called()
                self.assertEqual(response.status_code, 200)
                evidence = response.json()
                self.assertEqual(evidence['status'], 'available')
                self.assertEqual(evidence['period_end'], '2026-09-30')
                self.assertEqual(evidence['benchmark'], benchmark)
                self.assertEqual((evidence['expense_ratio_pct'], evidence['nav_return_pct'],
                                  evidence['benchmark_return_pct']), (expense, nav, index))
                self.assertIn('vanguard.com' if ticker == 'VTI' else 'invesco.com', evidence['performance_source'])
                self.assertEqual(evidence['disclosure']['status'], 'needs_review')
                self.assertEqual(evidence['disclosure']['examined'], 1)
                self.assertIn('sec.gov/Archives/', evidence['disclosure']['source'])
                self.assertEqual(evidence['disclosure']['series_id'], series)
                self.assertEqual(evidence['disclosure']['class_id'], share_class)
                self.assertIn(phrase, evidence['disclosure']['detail'])
                if ticker == 'QQQM':
                    benchmark_daily = evidence['benchmark_daily']
                    self.assertEqual(benchmark_daily['five_start'], '2026-12-04')
                    self.assertEqual(benchmark_daily['session'], '2026-12-11')
                    self.assertAlmostEqual(benchmark_daily['five_pct'], -2.146497, places=6)
                    self.assertIn('NASDAQXNDX', download.call_args.args[0])
                else:
                    self.assertNotIn('benchmark_daily', evidence)
                    download.assert_not_called()

    def test_stale_and_future_snapshots_do_not_supply_a_return_pair_or_disclosure_pass(self):
        from app.modules.research.evidence.fund_evidence import load_fund_evidence

        for as_of in (date(2026, 8, 31), date(2027, 12, 13)):
            with self.subTest(as_of=as_of), patch('app.modules.research.evidence.fund_evidence.date') as clock:
                clock.today.return_value = as_of
                evidence = load_fund_evidence('VTI')
                self.assertEqual(evidence['status'], 'unavailable')
                for field in ('expense_ratio_pct', 'nav_return_pct', 'benchmark_return_pct'):
                    self.assertIsNone(evidence[field])
                self.assertEqual(evidence['disclosure']['status'], 'incomplete')
                self.assertEqual(evidence['disclosure']['examined'], 0)

    def test_nasdaq_daily_window_rejects_wrong_series_stale_missing_or_duplicate_close(self):
        from app.modules.research.evidence.fund_evidence import load_fund_evidence

        for raw in (_NASDAQ_CSV.replace(b'NASDAQXNDX', b'NASDAQ100'),
                    _NASDAQ_CSV.replace(b'2026-12-11,32202.58\n', b''),
                    _NASDAQ_CSV.replace(b'2026-12-09,32859.33\n', b''),
                    _NASDAQ_CSV + b'2026-12-11,32202.58\n'):
            with self.subTest(raw=raw), patch('app.modules.research.evidence.fund_evidence.date', wraps=date) as clock, \
                 patch('app.modules.research.evidence.fund_evidence.urlopen', return_value=BytesIO(raw)), \
                 patch('app.modules.research.evidence.fund_evidence.datetime') as timestamp:
                clock.today.return_value = date(2026, 12, 13)
                timestamp.now.return_value = datetime(2026, 12, 13, 12, tzinfo=timezone.utc)
                evidence = load_fund_evidence('QQQM')
                self.assertEqual(evidence['status'], 'available')
                self.assertNotIn('benchmark_daily', evidence)
