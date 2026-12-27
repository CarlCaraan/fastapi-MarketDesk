import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from main import app

TRADES = ['ORDER ID: synthetic-order-1\nSYMBOL: XYZ\nGROSS NET',
          'buy 0.125000000 USD 80.000000 -10.00 commission: -10.25 Nov 01, 2026\n-0.25\nEquity executed principal']
HEADER = 'GROSS NET\nBUY/SELL QTY CURRENCY PRICE FEES Trade Date\nAMOUNT AMOUNT\n'
SPLIT_ORDER = [
    'ORDER ID: synthetic-split\nSYMBOL: XYZ\n' + HEADER
    + 'sell -1 USD 100.000000 100.00 100.00 Dec 03, 2026\nEquity executed agency',
    HEADER + 'sell -0.5 USD 104.000000 52.00 commission: 51.75 Dec 03, 2026\n-0.25\nEquity executed principal',
]


class ReportPreviewTests(unittest.TestCase):
    def test_split_order_across_pages_combines_validated_fills(self):
        from app.modules.reports.preview import parse_pages
        report = parse_pages(SPLIT_ORDER)
        self.assertFalse(report.warnings)
        self.assertEqual(len(report.trades), 1)
        trade = report.trades[0]
        self.assertEqual((trade.status, trade.fill_count, trade.quantity, trade.gross, trade.fees, trade.net),
                         ('ready', 2, Decimal('1.5'), Decimal('152.00'), Decimal('0.25'), Decimal('151.75')))
        self.assertAlmostEqual(trade.price, Decimal('101.333333333'), places=9)

    def test_uncertain_fills_never_leave_a_partial_ready_order(self):
        from app.modules.reports.preview import parse_pages
        first, second = SPLIT_ORDER
        cases = [
            (first.replace(HEADER, ''), second),  # unrecognized missing-fee layout
            (first.replace('100.00 100.00', '100.00 99.99'), second),
            (first.replace('Equity executed', 'Cancelled'), second),
            (first, second.replace('Dec 03', 'Dec 02')),
            (first, second.replace('USD', 'CAD')),
            (first, second.replace('sell', 'buy')),
            (first, second + '\nSYMBOL: OTHER'),
            (first, second.replace('sell -0.5', 'unknown -0.5')),
            (first, second.replace('104.000000', 'unknown')),
        ]
        for pages in cases:
            with self.subTest(pages=pages):
                report = parse_pages(list(pages))
                self.assertTrue(report.warnings or any(t.warnings for t in report.trades))
                self.assertFalse(any(t.status == 'ready' for t in report.trades))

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

    def test_rescan_extracts_only_new_or_changed_pdfs_and_retries_failures(self):
        from app.modules.reports import preview
        with tempfile.TemporaryDirectory() as folder, patch.object(preview, '_page_texts', {}), \
                patch.object(preview, 'read_pages', return_value=TRADES) as read:
            path = Path(folder)
            (path / 'a.pdf').write_bytes(b'first')
            first = preview.scan_reports(path)
            self.assertEqual(preview.scan_reports(path), first)
            self.assertEqual(read.call_count, 1)
            (path / 'a.pdf').rename(path / 'renamed.pdf')
            self.assertEqual(preview.scan_reports(path).reports[0].filename, 'renamed.pdf')
            self.assertEqual(read.call_count, 1)
            (path / 'renamed.pdf').write_bytes(b'changed')
            preview.scan_reports(path)
            self.assertEqual(read.call_count, 2)
            self.assertEqual(len(preview._page_texts), 1)  # The old version's text is gone.
            (path / 'renamed.pdf').write_bytes(b'broken')
            read.side_effect = ValueError
            self.assertTrue(preview.scan_reports(path).reports[0].warnings)
            read.side_effect = None
            self.assertEqual(len(preview.scan_reports(path).reports[0].trades), 1)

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
