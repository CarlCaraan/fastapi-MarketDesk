import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import get_engine
from main import app


@unittest.skipUnless(os.getenv('MARKETDESK_TEST_AUTH_DB') == '1', 'Disposable PostgreSQL only')
class MarketEmailerTests(unittest.TestCase):
    def test_shared_settings_require_session_and_validate_before_write(self):
        engine = get_engine()
        self.assertEqual(engine.url.database, 'marketdesk_test')
        url = '/api/v1/market-emailer/settings'
        origin = 'http://localhost:5173'
        options = dict(base_url=origin, client=('127.0.0.1', 1234), headers={'Origin': origin, 'Sec-Fetch-Site': 'same-origin'})
        settings = {'to': 'owner@example.com', 'cc': ['cc@example.com'], 'schedules': ['07:00', '20:00'], 'alerts': True,
                    'facebookPages': [{'name': 'Market Research', 'url': 'https://www.facebook.com/profile.php?id=123456'}]}
        with TestClient(app, **options) as first, TestClient(app, **options) as second:
            self.assertEqual(first.get(url).status_code, 401)
            self.assertEqual(first.put(url, json=settings).status_code, 401)
            with patch('app.modules.auth.dependencies.get_session', return_value='Owner'):
                self.assertEqual(first.put(url, json=settings, headers={'Origin': 'https://foreign.example'}).status_code, 403)
                self.assertIsNone(first.get(url).json())
                # Settings saved before Page names existed still load without losing their links.
                legacy = {**settings, 'facebookPages': [settings['facebookPages'][0]['url']]}
                self.assertEqual(first.put(url, json=legacy).status_code, 200)
                self.assertEqual(second.get(url).json()['facebookPages'], [{**settings['facebookPages'][0], 'name': None}])
                self.assertEqual(first.put(url, json=settings).json(), settings)
                self.assertEqual(second.get(url).json(), settings)
                for bad in ({'schedules': ['24:00']}, {'to': 'a@example.com,b@example.com'}, {'alerts': 'yes'}, {'facebookPages': ['https://facebook.com.evil.example/page']}):
                    self.assertEqual(second.put(url, json={**settings, **bad}).status_code, 422)
                self.assertEqual(first.get(url).json(), settings)
        with engine.begin() as db:
            db.execute(text('DELETE FROM public.market_emailer_settings'))
