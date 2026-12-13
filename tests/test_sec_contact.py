import json
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.modules.research.evidence import catalysts, fundamentals


PATH = '/api/v1/settings/sec-contact'
ORIGIN = 'http://localhost:5173'
EMAIL = 'research+sec@example.com'
LEGACY = 'legacy@example.org'
LEGACY_VAR = 'MARKETDESK_SEC_USER_AGENT'


def local_client():
    return TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234),
                      headers={'Origin': ORIGIN, 'Sec-Fetch-Site': 'same-origin'})


class SecContactAccessTests(unittest.TestCase):
    def test_settings_require_session(self):
        with local_client() as client:
            for response in (client.get(PATH), client.put(PATH, json={'email': EMAIL})):
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers['Cache-Control'], 'no-store')

    def test_settings_reject_cross_origin(self):
        with local_client() as client, patch('app.modules.auth.dependencies.get_session', return_value='Owner'):
            headers = {'Origin': 'https://foreign.example', 'Sec-Fetch-Site': 'cross-site'}
            for response in (client.get(PATH, headers=headers), client.put(PATH, json={'email': None}, headers=headers)):
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.headers['Cache-Control'], 'no-store')


class SecContactSettingsTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = folder / '.env'
        self.preference = folder / 'sec-contact.local.json'
        fundamentals._cached_document.cache_clear()
        self.addCleanup(fundamentals._cached_document.cache_clear)
        self.enterContext(patch('app.core.database.ENV_FILE', self.env))
        self.enterContext(patch.dict(os.environ))
        os.environ.pop(LEGACY_VAR, None)
        self.enterContext(patch('app.modules.auth.dependencies.get_session',
                                side_effect=lambda cookie: 'Owner' if cookie == 'test-session' else None))
        self.client = self.enterContext(local_client())
        self.client.cookies.set('marketdesk_session', 'test-session')

    def assert_contact(self, response, email):
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(response.json(), {'email': email})

    def test_save_and_remove_persists_and_overrides_legacy(self):
        legacy_file = f'{LEGACY_VAR}="Market Desk local research <{LEGACY}>"\nUNRELATED=not-contact-data\n'
        self.env.write_text(legacy_file, encoding='utf-8')
        self.assert_contact(self.client.get(PATH), LEGACY)
        self.assertFalse(self.preference.exists())
        os.environ[LEGACY_VAR] = 'Different legacy process@example.net'
        self.assert_contact(self.client.get(PATH), 'process@example.net')
        self.assert_contact(self.client.put(PATH, json={'email': EMAIL}), EMAIL)
        self.assertEqual(json.loads(self.preference.read_bytes()), {'email': EMAIL})
        self.assert_contact(self.client.get(PATH), EMAIL)
        self.assert_contact(self.client.put(PATH, json={'email': None}), None)
        with local_client() as other:
            other.cookies.set('marketdesk_session', 'test-session')
            self.assert_contact(other.get(PATH), None)
        self.assertEqual(json.loads(self.preference.read_bytes()), {'email': None})
        self.assertEqual(self.env.read_text(encoding='utf-8'), legacy_file)

    def test_invalid_updates_are_not_echoed_or_saved(self):
        for email in ('', 'given@example.org\r\nX-Injection: private-marker', 'pérson@example.org',
                      'Owner <person@example.org>', 'a..b@example.org', 'a@-example.org',
                      'a@example.org,b@example.org', 'a@localhost', 'a@example.org.', 123, True):
            with self.subTest(email=email):
                response = self.client.put(PATH, json={'email': email})
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
                self.assertEqual(response.json(), {'detail': 'Invalid SEC contact request'})
        for invalid in ({}, {'email': EMAIL, 'userAgent': 'private-marker'}):
            self.assertEqual(self.client.put(PATH, json=invalid).status_code, 422)
        self.assertFalse(self.preference.exists())
        self.assert_contact(self.client.get(PATH), None)

    def test_normal_sec_requests_use_changed_contact_even_with_warm_cache(self):
        os.environ[LEGACY_VAR] = f'Previous client ({LEGACY})'
        facts_url = fundamentals.FACTS.format(cik=123)
        submissions_url = catalysts.SUBMISSIONS.format(cik=123)
        fixtures = {fundamentals.TICKERS: {'1': {'ticker': 'EXAMPLE', 'cik_str': 123}},
                    facts_url: {'cik': 123},
                    submissions_url: {'cik': 123, 'tickers': ['EXAMPLE'],
                                      'filings': {'recent': dict.fromkeys(
                                          ('form', 'filingDate', 'accessionNumber', 'primaryDocument', 'items'), [])}}}
        sent = []

        def transport(request, *, timeout):
            sent.append((request.full_url, request.get_header('User-agent')))
            return BytesIO(json.dumps(fixtures[request.full_url]).encode('ascii'))

        def research():
            fundamentals.load_fundamentals('EXAMPLE')
            self.assertEqual(catalysts._filings('EXAMPLE')['status'], 'available')

        with patch.object(fundamentals, 'build_opener') as opener, \
             patch.object(fundamentals, 'monotonic', return_value=3600), \
             patch.object(catalysts, 'monotonic', return_value=3600):
            opener.return_value.open.side_effect = transport
            research()
            self.assertEqual(sent, [(url, f'MarketDesk local financial research {LEGACY}') for url in fixtures])
            sent.clear()
            research()
            self.assertEqual(sent, [])

            self.assert_contact(self.client.put(PATH, json={'email': EMAIL}), EMAIL)
            self.assertEqual(sent, [])
            research()
            self.assertEqual(sent, [(url, f'MarketDesk local financial research {EMAIL}') for url in fixtures])
            sent.clear()

            self.assert_contact(self.client.put(PATH, json={'email': None}), None)
            self.assertEqual(sent, [])
            research()
            self.assertEqual(sent, [(url, 'MarketDesk local financial research') for url in fixtures])

    def test_bad_legacy_values_do_not_supply_a_contact(self):
        for value in ('Unknown Client', 'Client first@example.org and second@example.org',
                      'Client\r\nX-Other: person@example.org', 'Client pérson@example.org'):
            with self.subTest(value=value), patch.dict(os.environ, {LEGACY_VAR: value}):
                self.assert_contact(self.client.get(PATH), None)

    def test_failed_atomic_replace_preserves_the_old_preference(self):
        self.assert_contact(self.client.put(PATH, json={'email': EMAIL}), EMAIL)
        with patch('app.modules.settings.service.os.replace', side_effect=OSError('private-marker')):
            response = self.client.put(PATH, json={'email': None})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(response.json(), {'detail': 'SEC contact setting unavailable'})
        self.assert_contact(self.client.get(PATH), EMAIL)
        self.assertEqual(set(self.preference.parent.iterdir()), {self.preference})

    def test_unreadable_preference_does_not_reactivate_legacy_contact(self):
        self.preference.write_text('{"email":"private-marker"}', encoding='utf-8')
        os.environ[LEGACY_VAR] = LEGACY
        response = self.client.get(PATH)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(response.json(), {'detail': 'SEC contact setting unavailable'})
        with patch.object(fundamentals, 'build_opener') as opener:
            opener.return_value.open.return_value = BytesIO(b'{}')
            fundamentals._document(fundamentals.TICKERS, 110)
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.get_header('User-agent'), 'MarketDesk local financial research')
