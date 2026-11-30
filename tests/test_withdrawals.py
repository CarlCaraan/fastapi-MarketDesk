import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from main import app


class WithdrawalTests(unittest.TestCase):
    def test_requires_local_session(self):
        with TestClient(app, base_url='http://localhost:5173', client=('127.0.0.1', 1234)) as client:
            self.assertEqual(client.get('/api/v1/withdrawals', headers={'Sec-Fetch-Site': 'same-origin'}).status_code, 401)

    @unittest.skipUnless(os.getenv('MARKETDESK_TEST_WITHDRAWALS') == '1', 'disposable database only')
    def test_usd_crud_without_fx(self):
        from app.core.database import get_engine
        self.assertEqual(get_engine().url.database, 'marketdesk_test')
        origin = 'http://localhost:5173'
        headers = {'Origin': origin, 'Sec-Fetch-Site': 'same-origin'}
        url = '/api/v1/withdrawals'
        with TestClient(app, base_url=origin, client=('127.0.0.1', 1234)) as client, patch('app.modules.reports.router.get_session', return_value=True):
            self.assertEqual(client.post(url, headers=headers, json={'date': '2026-01-02', 'amount_usd': '-5'}).status_code, 422)
            created = client.post(url, headers=headers, json={'date': '2026-01-02', 'amount_usd': '12.45'})
            self.assertEqual(created.status_code, 201, created.text)
            row = created.json()
            detail = f'{url}/{row["id"]}'
            try:
                self.assertEqual(row['amount_usd'], '12.45')
                self.assertEqual(client.get(url, headers=headers).json(), [row])
                edited = client.put(detail, headers=headers, json={'date': '2026-01-03', 'amount_usd': '13.50'})
                self.assertEqual(edited.json()['amount_usd'], '13.50')
                self.assertEqual(client.get(url, headers=headers).json()[0]['date'], '2026-01-03')
            finally:
                self.assertEqual(client.delete(detail, headers=headers).status_code, 204)
            self.assertEqual(client.get(url, headers=headers).json(), [])
