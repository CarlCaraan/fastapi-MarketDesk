import os
import unittest
from decimal import Decimal
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import get_engine
from app.modules.reports.preview import PreviewResult, parse_pages
from main import app


def sample():
    return parse_pages(['ORDER ID: portfolio-test-buy\nSYMBOL: XYZ\n'
                        'buy 0.125 USD 80 -10.00 commission: -0.25 -10.25 Nov 01, 2026\nEquity executed\n'
                        'ORDER ID: portfolio-test-sell\nSYMBOL: XYZ\n'
                        'sell 0.025 USD 100 2.50 commission: -0.10 2.40 Nov 02, 2026\nEquity executed'])


class PortfolioTests(unittest.TestCase):
    def test_import_requires_local_session(self):
        with TestClient(app, base_url='http://localhost:5173', client=('127.0.0.1', 1234)) as client:
            self.assertEqual(client.post('/api/v1/reports/import').status_code, 403)
            headers = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-origin'}
            self.assertEqual(client.post('/api/v1/reports/import', headers=headers).status_code, 401)
            self.assertEqual(client.get('/api/v1/portfolio', headers={'Sec-Fetch-Site': 'same-origin'}).status_code, 401)
            self.assertEqual(client.get('/api/v1/portfolio', headers={'Sec-Fetch-Site': 'cross-site'}).status_code, 403)

    @unittest.skipUnless(os.getenv('MARKETDESK_PORTFOLIO_TEST') == '1', 'requires disposable PostgreSQL')
    def test_import_and_snapshot_from_database(self):
        from app.modules.portfolio.service import save_preview, snapshot
        engine = get_engine()
        self.assertEqual(engine.url.database, 'marketdesk_test')
        report = sample()
        invalid = report.trades[0].model_copy(update={'status': 'needs_review', 'order_id': 'do-not-import'})
        duplicate = invalid.model_copy(update={'status': 'possible_duplicate', 'order_id': 'also-do-not-import'})
        report.trades.extend([invalid, duplicate])
        scan = PreviewResult(reports=[report])
        with engine.begin() as conn:
            conn.execute(text('DELETE FROM portfolio.trades'))
        try:
            self.assertEqual(save_preview(scan), {'saved': 2, 'already_saved': 0, 'not_ready': 2, 'report_warnings': 0})
            self.assertEqual(save_preview(scan)['already_saved'], 2)
            summary = snapshot()
            self.assertEqual(summary.trade_count, 2)
            self.assertEqual(summary.net_invested, Decimal('7.85'))
            self.assertEqual(summary.holdings[0].shares, Decimal('0.100'))
            self.assertEqual([day.net_invested for day in summary.history], [Decimal('10.25'), Decimal('7.85')])
            with patch('app.modules.reports.router.get_session', return_value=True):
                with TestClient(app, base_url='http://localhost:5173', client=('127.0.0.1', 1234)) as client:
                    response = client.get('/api/v1/portfolio', headers={'Sec-Fetch-Site': 'same-origin'})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
                self.assertNotIn('order_id', response.text)
                self.assertEqual(Decimal(response.json()['trades'][0]['net']), Decimal('2.40'))
        finally:
            with engine.begin() as conn:
                conn.execute(text('DELETE FROM portfolio.trades'))
