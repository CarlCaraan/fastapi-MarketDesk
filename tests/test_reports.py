import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from main import app


class ReportFolderTests(unittest.TestCase):
    path = '/api/v1/reports/open-folder'
    headers = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-origin'}

    def test_signed_in_local_browser_can_open_only_the_report_folder(self):
        with TestClient(app, base_url='http://localhost:5173', client=('127.0.0.1', 1234)) as client, \
             patch('app.modules.auth.dependencies.get_session', return_value='Carl') as session, \
             patch('app.modules.reports.router.open_reports_folder') as launch:
            client.cookies.set('marketdesk_session', 'test-cookie')
            response = client.post(self.path, headers=self.headers)
            self.assertEqual(response.status_code, 204)
            session.assert_called_once_with('test-cookie')
            launch.assert_called_once_with()

    def test_no_session_or_foreign_origin_never_launches_explorer(self):
        with TestClient(app, base_url='http://localhost:5173', client=('127.0.0.1', 1234)) as client, \
             patch('app.modules.reports.router.open_reports_folder') as launch:
            self.assertEqual(client.post(self.path, headers=self.headers).status_code, 401)
            self.assertEqual(client.post(self.path, headers={**self.headers, 'Origin': 'https://example.com'}).status_code, 403)
            launch.assert_not_called()

    def test_non_loopback_client_is_blocked_even_with_local_origin(self):
        with TestClient(app, base_url='http://localhost:5173', client=('192.0.2.5', 1234)) as client, \
             patch('app.modules.reports.router.open_reports_folder') as launch:
            self.assertEqual(client.post(self.path, headers=self.headers).status_code, 403)
            launch.assert_not_called()
