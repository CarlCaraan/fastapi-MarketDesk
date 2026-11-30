import os
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep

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
    origin = 'http://localhost:5173'
    change_headers = {'Origin': origin, 'Sec-Fetch-Site': 'same-origin'}

    def wait_for_attempt_lock(self, db):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            db.execute(text('SELECT pg_stat_clear_snapshot()'))
            waiting = db.execute(text("""
                SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                WHERE pg_backend_pid() = ANY(pg_blocking_pids(pid))
                  AND query LIKE '%FOR UPDATE%')
            """)).scalar_one()
            if waiting:
                return
            sleep(0.02)
        self.fail('The request did not reach the attempt-row lock')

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

    def test_fresh_backend_process_rejects_previous_session(self):
        with TestClient(app) as client:
            self.assertEqual(client.post('/api/v1/auth/unlock', json={'pin': '012345'}).status_code, 200)
            self.assertEqual(client.get('/api/v1/auth/session').status_code, 200)
            token = client.cookies['marketdesk_session']
        status = subprocess.check_output(
            [sys.executable, '-B', '-c',
             "import sys; from fastapi.testclient import TestClient; from main import app; "
             "print(TestClient(app).get('/api/v1/auth/session', headers={'Cookie': "
             "'marketdesk_session=' + sys.stdin.readline().strip()}).status_code)"],
            input=token + '\n', text=True, timeout=20,
        )
        self.assertEqual(status.strip(), '401')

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

    def test_pin_change_requires_local_origin_and_session(self):
        body = {'current_pin': '012345', 'new_pin': '023456'}
        with TestClient(app, base_url=self.origin, client=('127.0.0.1', 1234)) as client:
            self.assertEqual(client.post('/api/v1/auth/change-pin', json=body, headers=self.change_headers).status_code, 401)
            self.assertEqual(client.post('/api/v1/auth/unlock', json={'pin': body['current_pin']}).status_code, 200)
            self.assertEqual(client.post('/api/v1/auth/change-pin', json=body, headers={**self.change_headers, 'Origin': 'http://foreign.test'}).status_code, 403)
            self.assertEqual(client.post('/api/v1/auth/change-pin', json=body).status_code, 403)

    def test_pin_change_rejects_unchanged_and_invalid_input(self):
        with TestClient(app, base_url=self.origin, client=('127.0.0.1', 1234)) as client:
            client.post('/api/v1/auth/unlock', json={'pin': '012345'})
            same = client.post('/api/v1/auth/change-pin', json={'current_pin': '012345', 'new_pin': '012345'}, headers=self.change_headers)
            invalid = client.post('/api/v1/auth/change-pin', json={'current_pin': '012345', 'new_pin': 234567}, headers=self.change_headers)
            self.assertEqual(same.status_code, 409)
            self.assertEqual(invalid.status_code, 422)
            self.assertNotIn('234567', invalid.text)
            self.assertEqual(client.get('/api/v1/auth/session').status_code, 200)

    def test_wrong_current_pin_uses_shared_cooldown(self):
        with TestClient(app, base_url=self.origin, client=('127.0.0.1', 1234)) as client:
            client.post('/api/v1/auth/unlock', json={'pin': '012345'})
            body = {'current_pin': '987654', 'new_pin': '023456'}
            for _ in range(4):
                self.assertEqual(client.post('/api/v1/auth/change-pin', json=body, headers=self.change_headers).status_code, 400)
            blocked = client.post('/api/v1/auth/change-pin', json=body, headers=self.change_headers)
            self.assertEqual(blocked.status_code, 429)
            self.assertGreater(int(blocked.headers['Retry-After']), 0)
            self.assertEqual(client.post('/api/v1/auth/unlock', json={'pin': '012345'}).status_code, 429)

    def test_pin_change_persists_new_pin_and_revokes_all_sessions(self):
        with TestClient(app, base_url=self.origin, client=('127.0.0.1', 1234)) as client:
            with TestClient(app, base_url=self.origin, client=('127.0.0.1', 1235)) as other:
                for browser in (client, other):
                    self.assertEqual(browser.post('/api/v1/auth/unlock', json={'pin': '012345'}).status_code, 200)
                token = client.cookies['marketdesk_session']
                response = client.post('/api/v1/auth/change-pin', json={'current_pin': '012345', 'new_pin': '023456'}, headers=self.change_headers)
                self.assertEqual(response.status_code, 204)
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
                self.assertNotIn('marketdesk_session', client.cookies)
                self.assertEqual(client.get('/api/v1/auth/session', headers={'Cookie': f'marketdesk_session={token}'}).status_code, 401)
                self.assertEqual(other.get('/api/v1/auth/session').status_code, 401)
                self.assertEqual(client.post('/api/v1/auth/unlock', json={'pin': '012345'}).status_code, 401)
                self.assertEqual(client.post('/api/v1/auth/unlock', json={'pin': '023456'}).status_code, 200)

    def test_unlock_reads_new_pin_after_waiting_for_attempt_lock(self):
        with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as workers:
            with get_engine().begin() as db:
                db.execute(text('SELECT id FROM auth.unlock_state WHERE id = 1 FOR UPDATE'))
                db.execute(text('UPDATE public.users SET pin_hash = :hash, pin_changed_at = clock_timestamp()'), {'hash': hash_pin('023456')})
                request = workers.submit(client.post, '/api/v1/auth/unlock', json={'pin': '012345'})
                self.wait_for_attempt_lock(db)
            self.assertEqual(request.result(timeout=5).status_code, 401)

    def test_change_pin_rechecks_session_expiry_after_waiting(self):
        with TestClient(app, base_url=self.origin, client=('127.0.0.1', 1234)) as client, ThreadPoolExecutor(max_workers=1) as workers:
            self.assertEqual(client.post('/api/v1/auth/unlock', json={'pin': '012345'}).status_code, 200)
            with get_engine().begin() as db:
                db.execute(text('SELECT id FROM auth.unlock_state WHERE id = 1 FOR UPDATE'))
                request = workers.submit(client.post, '/api/v1/auth/change-pin', json={'current_pin': '012345', 'new_pin': '023456'}, headers=self.change_headers)
                self.wait_for_attempt_lock(db)
                db.execute(text("UPDATE auth.sessions SET expires_at = clock_timestamp()"))
            self.assertEqual(request.result(timeout=5).status_code, 401)
