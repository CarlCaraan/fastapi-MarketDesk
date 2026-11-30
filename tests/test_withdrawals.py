import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from main import app


class WithdrawalTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv('MARKETDESK_TEST_WITHDRAWALS') == '1', 'disposable database only')
    def test_shared_value_and_linked_withdrawal_lifecycle(self):
        from app.core.database import get_engine
        self.assertEqual(get_engine().url.database, 'marketdesk_test')
        origin = 'http://localhost:5173'
        options = dict(base_url=origin, client=('127.0.0.1', 1234), headers={'Origin': origin, 'Sec-Fetch-Site': 'same-origin'})
        value = '/api/v1/withdrawals/account-value'
        ledger = '/api/v1/withdrawals'
        with TestClient(app, **options) as first, TestClient(app, **options) as other:
            self.assertEqual(first.get(value).status_code, 401)
            with patch('app.modules.auth.dependencies.get_session', return_value=True):
                self.assertEqual(first.put(value, json={'amount':'100.00', 'currency':'PHP'}).status_code, 200)
                self.assertEqual(other.get(value).json(), {'amount':'100.00', 'currency':'PHP'})
                payload = {'date':'2026-01-02', 'amount_usd':'0.01', 'apply_currency':'PHP', 'apply_rate':'50.5'}
                self.assertEqual(first.post(ledger, json={**payload, 'amount_usd':'10.00'}).status_code, 409)
                self.assertEqual(first.get(ledger).json(), [])
                created = first.post(ledger, json=payload)
                self.assertEqual(created.status_code, 201, created.text)
                url = f'{ledger}/{created.json()["id"]}'
                self.assertEqual(other.get(value).json()['amount'], '99.49')
                self.assertEqual(other.put(url, json={'date':payload['date'], 'amount_usd':'0.02'}).status_code, 200)
                self.assertEqual(first.get(value).json()['amount'], '98.99')
                self.assertEqual(other.delete(url).status_code, 204)
                self.assertEqual(first.get(value).json()['amount'], '100.00')
                created = first.post(ledger, json=payload).json()
                self.assertTrue(created['applied'])
                self.assertEqual(other.put(value, json={'amount':'200.00', 'currency':'USD'}).status_code, 200)
                self.assertFalse(first.get(ledger).json()[0]['applied'])
                self.assertEqual(first.delete(f'{ledger}/{created["id"]}').status_code, 204)
                self.assertEqual(first.get(value).json()['amount'], '200.00')
                self.assertEqual(first.delete(value).status_code, 204)
                self.assertIsNone(other.get(value).json())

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
        with TestClient(app, base_url=origin, client=('127.0.0.1', 1234)) as client, patch('app.modules.auth.dependencies.get_session', return_value=True):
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
