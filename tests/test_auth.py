import os
import unittest

from fastapi.testclient import TestClient
from sqlalchemy import text

from database import get_engine
from main import app
from setup_pin import hash_pin


class AuthValidationTests(unittest.TestCase):
    def test_unlock_rejects_non_string_and_invalid_digits(self):
        with TestClient(app) as client:
            for invalid in (123456, '12345', '１２３４５６', 'abc123'):
                response = client.post('/api/v1/auth/unlock', json={'pin': invalid})
                self.assertEqual(response.status_code, 422)
                self.assertNotIn(str(invalid), response.text)


@unittest.skipUnless(os.getenv('MARKETDESK_TEST_AUTH_DB') == '1', 'Disposable PostgreSQL only')
class AuthIntegrationTests(unittest.TestCase):
    def setUp(self):
        if get_engine().url.database != "marketdesk_test":
            self.fail("Refusing to modify a non-test database")
        self.addCleanup(self.clean_database)
        self.clean_database()
        with get_engine().begin() as db:
            db.execute(text("INSERT INTO public.users (id, display_name, pin_hash) VALUES (1, 'Carl', :hash)"), {'hash': hash_pin('012345')})

    def clean_database(self):
        with get_engine().begin() as db:
            db.execute(text('DELETE FROM auth.sessions'))
            db.execute(text('UPDATE auth.unlock_state SET failed_attempts = 0, blocked_until = NULL'))
            db.execute(text('DELETE FROM public.users'))

    def test_unlock_creates_session_and_logout_revokes_it(self):
        with TestClient(app) as client:
            self.assertEqual(client.get('/api/v1/auth/session').status_code, 401)
            response = client.post('/api/v1/auth/unlock', json={'pin': '012345'})
            self.assertEqual(response.status_code, 200)
            self.assertIn('HttpOnly', response.headers['set-cookie'])
            self.assertIn('SameSite=strict', response.headers['set-cookie'])
            token = client.cookies['marketdesk_session']
            with get_engine().connect() as db:
                self.assertNotEqual(db.execute(text('SELECT token_hash FROM auth.sessions')).scalar_one(), token)
            self.assertEqual(client.get('/api/v1/auth/session').json(), {'display_name': 'Carl'})
            self.assertEqual(client.post('/api/v1/auth/logout').status_code, 204)
            self.assertEqual(client.get('/api/v1/auth/session', headers={'Cookie': f'marketdesk_session={token}'}).status_code, 401)

    def test_five_failures_lock_owner_even_from_a_new_client(self):
        with TestClient(app) as client:
            for _ in range(4):
                self.assertEqual(client.post('/api/v1/auth/unlock', json={'pin': '987654'}).status_code, 401)
            self.assertEqual(client.post('/api/v1/auth/unlock', json={'pin': '987654'}).status_code, 429)
        with TestClient(app) as client:
            self.assertEqual(client.post('/api/v1/auth/unlock', json={'pin': '012345'}).status_code, 429)
            with get_engine().begin() as db:
                db.execute(text("UPDATE auth.unlock_state SET blocked_until = now() - interval '1 second'"))
            self.assertEqual(client.post('/api/v1/auth/unlock', json={'pin': '012345'}).status_code, 200)
