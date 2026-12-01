import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import get_engine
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


def synthetic_pdf(order_id):
    lines = [f'ORDER ID: {order_id}', 'SYMBOL: XYZ',
             'buy 0.125 USD 80 -10.00 commission: -0.25 -10.25 Nov 01, 2026', 'Equity executed']
    stream = ('BT /F1 12 Tf 50 750 Td ' + ' 0 -18 Td '.join(f'({line}) Tj' for line in lines) + ' ET').encode()
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R '
        b'/Resources << /Font << /F1 5 0 R >> >> >>',
        b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ]
    pdf = bytearray(b'%PDF-1.4\n')
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(b'%d 0 obj\n' % i + obj + b'\nendobj\n')
    xref_offset = len(pdf)
    pdf.extend(b'xref\n0 6\n0000000000 65535 f \n')
    for offset in offsets:
        pdf.extend(b'%010d 00000 n \n' % offset)
    pdf.extend(b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % xref_offset)
    return bytes(pdf)


class ReportHistoryTests(unittest.TestCase):
    base = '/api/v1/reports'
    origin = 'http://localhost:5173'
    clients = dict(base_url=origin, client=('127.0.0.1', 1234),
                   headers={'Origin': origin, 'Sec-Fetch-Site': 'same-origin'})

    def test_report_history_requires_local_session(self):
        with TestClient(app, **self.clients) as client:
            self.assertEqual(client.get(f'{self.base}/history').status_code, 401)
            response = client.get(f'{self.base}/history', headers={'Origin': 'https://example.com'})
            self.assertEqual(response.status_code, 403)

    @unittest.skipUnless(os.getenv('MARKETDESK_REPORT_HISTORY_TEST') == '1', 'requires pristine disposable PostgreSQL')
    def test_preview_import_and_repeat_import_persist_separate_events(self):
        engine = get_engine()
        self.assertEqual(engine.url.database, 'marketdesk_report_history_test')
        with tempfile.TemporaryDirectory() as folder, \
             patch('app.modules.reports.router.REPORTS_DIR', Path(folder)), \
             patch('app.modules.auth.dependencies.get_session', return_value='test-owner'):
            directory = Path(folder)
            (directory / 'anything (1).pDf').write_bytes(synthetic_pdf('test-ONE'))
            with TestClient(app, **self.clients) as client:
                self.assertEqual(client.get(f'{self.base}/history').json(), [])
                preview = client.post(f'{self.base}/preview')
                self.assertEqual(preview.status_code, 200)
                trade = preview.json()['reports'][0]['trades'][0]
                self.assertEqual((trade['trade_date'], trade['status']), ('2026-11-01', 'ready'))
                self.assertNotIn('order_id', trade)
                with engine.connect() as connection:
                    self.assertEqual(connection.scalar(text('SELECT count(*) FROM portfolio.trades')), 0)

                for i in range(2, 25):
                    (directory / f'anything ({i}).PDF').write_bytes(synthetic_pdf(f'test-{i}'))
                (directory / 'renamed identical copy.PDF').write_bytes(synthetic_pdf('test-ONE'))
                first = client.post(f'{self.base}/import')
                self.assertEqual((first.status_code, first.json().get('saved')), (200, 24))
                repeat = client.post(f'{self.base}/import')
                self.assertEqual((repeat.status_code, repeat.json().get('already_saved')), (200, 24))

            engine.dispose()
            with TestClient(app, **self.clients) as other:
                response = other.get(f'{self.base}/history')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            history = response.json()
            self.assertEqual([(row['action'], row['files_scanned'], row['imported']) for row in history],
                             [('import', 25, 0), ('import', 25, 24), ('scan', 1, 0)])
            timestamps = []
            for row in history:
                self.assertEqual(set(row), {'action', 'occurred_at', 'files_scanned', 'imported'})
                timestamp = datetime.fromisoformat(row['occurred_at'])
                self.assertEqual(timestamp.utcoffset(), timedelta(0))
                timestamps.append(timestamp)
            self.assertEqual(timestamps, sorted(timestamps, reverse=True))
