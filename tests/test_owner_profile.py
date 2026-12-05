import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from main import app

ORIGIN = 'http://localhost:5173'
HEADERS = {'Origin': ORIGIN, 'Sec-Fetch-Site': 'same-origin'}
PATH = '/api/v1/auth/'


class OwnerProfileTests(unittest.TestCase):
    def test_setup_requires_local_origin_and_matching_pin(self):
        with TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234)) as c:
            body = {'display_name': ' New Owner ', 'pin': '023456', 'confirm_pin': '023457'}
            self.assertEqual(c.post(PATH + 'setup', json=body, headers=HEADERS).status_code, 422)
            body['confirm_pin'] = body['pin']
            self.assertEqual(c.post(PATH + 'setup', json=body).status_code, 403)
            with patch('app.modules.auth.service.setup_owner', return_value=('test-cookie', 'New Owner')) as setup:
                response = c.post(PATH + 'setup', json=body, headers=HEADERS)
                self.assertEqual(response.status_code, 201)
                self.assertIn('HttpOnly', response.headers['set-cookie'])
                self.assertEqual(response.json(), {'display_name': 'New Owner'})
                setup.assert_called_once_with('New Owner', '023456')

    def test_landing_returns_only_display_name_and_profile_requires_session(self):
        with TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234)) as c:
            with patch('app.modules.auth.service.owner_name', return_value='Carl'):
                response = c.get(PATH + 'setup-status', headers=HEADERS)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {'display_name': 'Carl'})
                self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertEqual(c.patch(PATH + 'profile', json={'display_name': 'New Name'}, headers=HEADERS).status_code, 401)
