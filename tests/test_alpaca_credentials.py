import json
import os
import unittest
from io import BytesIO
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_engine
from app.modules.research.market import alpaca_daily
from main import app
from test_alpaca_daily_backup import NOW, sip_body

PATH = '/api/v1/settings/alpaca-credentials'
ORIGIN = 'http://localhost:5173'
HEADERS = {'Origin': ORIGIN, 'Sec-Fetch-Site': 'same-origin'}
FIXTURE = {'key_id': 'synthetic-key-id-001', 'secret_key': 'synthetic-secret-001'}
LEGACY = {'MARKETDESK_ALPACA_KEY_ID': 'synthetic-legacy-id',
          'MARKETDESK_ALPACA_SECRET_KEY': 'synthetic-legacy-secret'}


def browser():
    return TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 4900), headers=HEADERS)


class AlpacaCredentialsBoundaryTests(unittest.TestCase):
    def test_all_methods_require_session_and_same_origin(self):
        with browser() as client:
            for method in ('GET', 'PUT', 'DELETE'):
                with self.subTest(method=method):
                    payload = {'json': FIXTURE} if method == 'PUT' else {}
                    response = client.request(method, PATH, **payload)
                    self.assertEqual(response.status_code, 401)
                    self.assertEqual(response.headers['cache-control'], 'no-store')
                    for headers in ({'Origin': 'http://foreign.test'}, {'Sec-Fetch-Site': 'cross-site'}):
                        response = client.request(method, PATH, headers=headers, **payload)
                        self.assertEqual(response.status_code, 403)
                        self.assertEqual(response.headers['cache-control'], 'no-store')

    def test_rejected_payloads_are_redacted(self):
        with browser() as client, patch('app.modules.auth.dependencies.get_session', return_value=True):
            for body in ({'key_id': FIXTURE['key_id']},
                         {**FIXTURE, 'other': FIXTURE['secret_key']},
                         {**FIXTURE, 'key_id': 123},
                         {**FIXTURE, 'key_id': ''},
                         {**FIXTURE, 'secret_key': 'synthetic\r\nheader'},
                         {**FIXTURE, 'secret_key': 'synthetic\x7f'},
                         {**FIXTURE, 'secret_key': 'synthetic key'},
                         {**FIXTURE, 'secret_key': 'syntheticé'},
                         {**FIXTURE, 'secret_key': 'x' * 257}):
                with self.subTest(body=body):
                    response = client.put(PATH, json=body)
                    self.assertEqual(response.status_code, 422)
                    self.assertEqual(response.headers['cache-control'], 'no-store')
                    self.assertEqual(response.json(), {'detail': 'Invalid Alpaca credentials request'})
            response = client.put(PATH, content=b'{"secret_key":"synthetic-broken"',
                                  headers={'Content-Type': 'application/json'})
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json(), {'detail': 'Invalid Alpaca credentials request'})

    def test_database_failure_never_uses_legacy_credentials(self):
        with (patch.dict(os.environ, LEGACY), browser() as client,
              patch('app.modules.auth.dependencies.get_session', return_value=True),
              patch('app.modules.settings.alpaca_credentials._read_preference',
                    side_effect=SQLAlchemyError('synthetic-private-database-error')),
              patch('urllib.request.OpenerDirector.open') as outbound):
            response = client.get(PATH)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertEqual(response.json(), {'detail': 'Alpaca credentials setting unavailable'})
            self.assertEqual(alpaca_daily.load_backup_rows('WMT', NOW, limit=24, minimum=22), [])
            outbound.assert_not_called()


@unittest.skipUnless(os.getenv('MARKETDESK_TEST_ALPACA_DB') == '1', 'Disposable Windows PostgreSQL only')
class AlpacaCredentialsIntegrationTests(unittest.TestCase):
    def assert_status(self, response, configured):
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(response.json(), {'configured': configured})

    def test_save_readback_use_and_remove_without_restarting(self):
        engine = get_engine()
        self.assertEqual((engine.url.database, engine.url.username, engine.url.host),
                         ('marketdesk_test', 'marketdesk_app', '127.0.0.1'), 'Refusing non-test DB writes')
        self.addCleanup(get_engine.cache_clear)
        self.addCleanup(engine.dispose)

        with (patch.dict(os.environ, LEGACY), browser() as client,
              patch('urllib.request.OpenerDirector.open', side_effect=lambda *_, **__: BytesIO(
                  json.dumps(sip_body()).encode())) as outbound):
            self.assertEqual(client.post('/api/v1/auth/unlock', json={'pin': '012345'}).status_code, 200)
            with patch.dict(os.environ, dict.fromkeys(LEGACY, '')):
                self.assert_status(client.get(PATH), False)
            self.assert_status(client.get(PATH), True)

            def fallback(pair):
                self.assertTrue(alpaca_daily.load_backup_rows('WMT', NOW, limit=24, minimum=22))
                req = outbound.call_args.args[0]
                self.assertTrue(req.full_url.startswith('https://data.alpaca.markets/v2/stocks/bars?'))
                self.assertEqual((req.get_header('Apca-api-key-id'), req.get_header('Apca-api-secret-key')), pair)

            fallback(tuple(LEGACY.values()))
            outbound.reset_mock()
            self.assert_status(client.put(PATH, json=FIXTURE), True)
            self.assert_status(client.get(PATH), True)
            outbound.assert_not_called()
            with engine.connect() as db:
                key_blob, secret_blob = db.execute(text(
                    'SELECT key_ciphertext, secret_ciphertext FROM settings.alpaca_credentials')).one()
                self.assertTrue(all(isinstance(blob, bytes) and len(blob) > 32 for blob in (key_blob, secret_blob)))
                for value in FIXTURE.values():
                    self.assertNotIn(value.encode(), key_blob)
                    self.assertNotIn(value.encode(), secret_blob)
                grants = db.execute(text("""
                    SELECT current_user,
                           has_schema_privilege('settings', 'CREATE'),
                           has_table_privilege('settings.alpaca_credentials', 'DELETE'),
                           has_column_privilege('settings.alpaca_credentials', 'id', 'UPDATE')
                """)).one()
                self.assertEqual(tuple(grants), ('marketdesk_app', False, False, False))
            fallback(tuple(FIXTURE.values()))
            outbound.reset_mock()
            with browser() as reloaded:
                reloaded.cookies.update(client.cookies)
                self.assert_status(reloaded.get(PATH), True)
            with patch('app.core.dpapi.encrypt', side_effect=OSError('synthetic-private-DPAPI-error')):
                response = client.put(PATH, json=FIXTURE)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.headers['cache-control'], 'no-store')
                self.assertEqual(response.json(), {'detail': 'Alpaca credentials setting unavailable'})
            outbound.assert_not_called()
            with engine.connect() as db:
                actual = db.execute(text('SELECT key_ciphertext, secret_ciphertext FROM settings.alpaca_credentials')).one()
                self.assertEqual(tuple(actual), (key_blob, secret_blob))
            # Swap valid encrypted blobs to demonstrate field binding and fail closed.
            with engine.begin() as db:
                db.execute(text('UPDATE settings.alpaca_credentials SET key_ciphertext = secret_ciphertext,'
                                ' secret_ciphertext = key_ciphertext'))
            self.assertEqual(client.get(PATH).status_code, 503)
            self.assertEqual(alpaca_daily.load_backup_rows('WMT', NOW, limit=24, minimum=22), [])
            outbound.assert_not_called()
            rotated = {**FIXTURE, 'secret_key': 'synthetic-rotated'}
            self.assert_status(client.put(PATH, json=rotated), True)
            outbound.assert_not_called()
            fallback(tuple(rotated.values()))
            outbound.reset_mock()
            self.assert_status(client.delete(PATH), False)
            self.assert_status(client.delete(PATH), False)
            self.assert_status(client.get(PATH), False)
            self.assertEqual(alpaca_daily.load_backup_rows('WMT', NOW, limit=24, minimum=22), [])
            outbound.assert_not_called()
            with engine.connect() as db:
                self.assertEqual(tuple(db.execute(text(
                    'SELECT key_ciphertext, secret_ciphertext FROM settings.alpaca_credentials')).one()), (None, None))
