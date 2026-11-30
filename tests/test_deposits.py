import os
import unittest
from decimal import Decimal
from unittest.mock import patch

from fastapi.testclient import TestClient
from main import app


class DepositsTests(unittest.TestCase):
    def test_local_session_required(self):
        with TestClient(app, base_url='http://localhost:5173', client=('127.0.0.1', 1234)) as c:
            self.assertEqual(c.get('/api/v1/deposits', headers={'Sec-Fetch-Site': 'same-origin'}).status_code, 401)
            self.assertEqual(c.post('/api/v1/deposits', json={}).status_code, 403)

    @unittest.skipUnless(os.getenv('MARKETDESK_TEST_DEPOSITS') == '1', 'disposable database only')
    def test_crud_and_recorded_rate(self):
        from app.core.database import get_engine
        self.assertEqual(get_engine().url.database, 'marketdesk_test')
        headers = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-origin'}
        with TestClient(app, base_url=headers['Origin'], client=('127.0.0.1', 1234)) as c, patch('app.modules.auth.dependencies.get_session', return_value=True), patch('app.modules.portfolio.deposits.service.historical_rate', return_value=('2026-01-01', Decimal('50'))) as fx:
            url = '/api/v1/deposits'
            response = c.post(url, json={'date': '2026-01-02', 'amount_php': '5000.25'}, headers=headers)
            self.assertEqual(response.status_code, 201, response.text)
            row = response.json()
            detail = f'{url}/{row["id"]}'
            try:
                self.assertEqual(row['amount_usd'], '100.01')
                self.assertEqual(row['fx_date'], '2026-01-01')
                self.assertEqual(c.get(url, headers=headers).json()[0], row)
                response = c.put(detail, json={'date': '2026-01-02', 'amount_php': '6000'}, headers=headers)
                self.assertEqual(response.json()['amount_usd'], '120.00')
                self.assertEqual(fx.call_count, 1)
                self.assertEqual(c.put(detail, json={'date': '2026-01-02', 'amount_php': '-1'}, headers=headers).status_code, 422)
            finally:
                self.assertEqual(c.delete(detail, headers=headers).status_code, 204)
            self.assertEqual(c.get(url, headers=headers).json(), [])
            self.assertEqual(c.delete(detail, headers=headers).status_code, 404)
