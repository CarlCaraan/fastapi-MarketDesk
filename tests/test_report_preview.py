import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from main import app

TRADES = ['ORDER ID: synthetic-order-1\nSYMBOL: XYZ\nGROSS NET',
          'buy 0.125000000 USD 80.000000 -10.00 commission: -10.25 Nov 01, 2026\n-0.25\nEquity executed principal']


class ReportPreviewTests(unittest.TestCase):
    def test_read_only_route_requires_session(self):
        with TestClient(app, base_url='http://localhost:5173', client=('127.0.0.1', 1234)) as client:
            response = client.post('/api/v1/reports/preview', headers={'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-origin'})
        self.assertEqual(response.status_code, 401)

    def test_cross_page_fractional_trade_and_wrapped_fee(self):
        from app.modules.reports.preview import parse_pages
        report = parse_pages(TRADES)
        trade = report.trades[0]
        self.assertEqual((trade.symbol, trade.page, trade.side, str(trade.quantity), str(trade.fees), trade.status),
                         ('XYZ', 2, 'buy', '0.125000000', '0.25', 'ready'))

    def test_negative_sell_shares_are_normalized_without_weakening_cash_checks(self):
        from app.modules.reports.preview import parse_pages
        block = ('ORDER ID: synthetic-sell\nSYMBOL: XYZ\n'
                 'sell -0.125000000 USD 80.000000 10.00 commission: -0.25 9.75 Nov 02, 2026\nEquity executed')
        trade = parse_pages([block]).trades[0]
        self.assertEqual((trade.side, str(trade.quantity), trade.status, trade.warnings),
                         ('sell', '0.125000000', 'ready', []))
        self.assertEqual(parse_pages([block.replace('9.75', '9.76')]).trades[0].status, 'needs_review')
        negative_buy = block.replace('sell', 'buy').replace(' 10.00 ', ' -10.00 ').replace('9.75', '-10.25')
        self.assertEqual(parse_pages([negative_buy]).trades[0].status, 'needs_review')

    def test_bad_net_or_unknown_layout_needs_review(self):
        from app.modules.reports.preview import parse_pages
        self.assertEqual(parse_pages([TRADES[0], TRADES[1].replace('-10.25', '-10.26')]).trades[0].status, 'needs_review')
        self.assertTrue(parse_pages(['Random document']).warnings)

    def test_scan_skips_duplicate_bytes_and_marks_repeated_order_ids(self):
        from app.modules.reports.preview import scan_reports
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            for name, data in [('a.pdf', b'a'), ('b.pdf', b'a'), ('c.pdf', b'c')]:
                (path / name).write_bytes(data)
            with patch('app.modules.reports.preview.read_pages', return_value=TRADES):
                reports = scan_reports(path).reports
        self.assertEqual(len(reports), 3)
        self.assertIn('Duplicate file', reports[1].warnings[0])
        self.assertEqual(reports[0].trades[0].status, 'possible_duplicate')
        self.assertEqual(reports[2].trades[0].status, 'possible_duplicate')

    def test_scan_includes_every_pdf_regardless_of_filename_or_extension_case(self):
        from app.modules.reports.preview import scan_reports
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            names = {f'{i:02d} arbitrary report (copy).PdF' for i in range(24)}
            names.add('.PDF')
            for name in names:
                (path / name).write_bytes(name.encode())
            (path / 'not a PDF.txt').touch()
            (path / 'not a file.PDF').mkdir()
            result = scan_reports(path)
        self.assertCountEqual([report.filename for report in result.reports], names)
        self.assertFalse(result.warnings)
