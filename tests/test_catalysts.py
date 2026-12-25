import unittest
from datetime import date
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app.modules.auth.dependencies import require_local_session
from app.modules.research import router


class CatalystTests(unittest.TestCase):
    def test_registered_etf_keeps_market_context_without_company_filings(self):
        from app.modules.research.evidence import catalysts
        with patch.object(catalysts, '_filings', return_value={'status': 'available', 'events': []}) as filings, \
             patch.object(catalysts, 'load_context', return_value={'sentiment': None}) as context:
            result = catalysts.load_catalysts('QQQM')
        filings.assert_not_called()
        context.assert_called_once_with('QQQM')
        self.assertEqual(result, {'status': 'unavailable', 'context': {'sentiment': None}})

    def test_evidence_is_exact_recent_filing_metadata(self):
        from app.modules.research.evidence.catalysts import filing_events
        data = {'cik': '0001045810', 'tickers': ['NVDA'], 'filings': {'recent': {
            'form': ['8-K', '8-K', '8-K', '10-Q', '8-K'],
            'filingDate': ['2026-12-09', '2026-11-17', '2026-07-01', '2026-12-09', '2026-12-10'],
            'accessionNumber': [f'0001045810-26-{i:06}' for i in range(5)],
            'primaryDocument': ['nvda.htm', 'nvda.htm', 'nvda.htm', 'nvda.htm', '../elsewhere.htm'],
            'items': ['4.02,9.01', '2.02', '1.03', '2.02', '1.03'],
        }}}
        events = filing_events(data, 'NVDA', 1045810, date(2026, 12, 12))
        self.assertEqual([event['item'] for event in events], ['4.02', '2.02'])
        self.assertEqual(events[0]['accession'], '0001045810-26-000000')
        self.assertEqual(events[0]['form'], '8-K')
        self.assertIn('does not establish fraud', events[0]['boundary'])
        self.assertIn('does not establish a beat or miss', events[1]['boundary'])
        self.assertTrue(events[0]['url'].endswith('/1045810/000104581026000000/nvda.htm'))
        self.assertEqual(filing_events({**data, 'cik': 1045810}, 'NVDA', 1045810, date(2026, 12, 12)), events)
        with self.assertRaises(ValueError):
            filing_events({**data, 'cik': '0001045811'}, 'NVDA', 1045810, date(2026, 12, 12))
        with self.assertRaises(ValueError):
            filing_events(data, 'AMD', 1045810, date(2026, 12, 12))

    def test_risk_scan_sees_beyond_display_cap_and_withholds_clean_on_bad_metadata(self):
        from app.modules.research.evidence.catalysts import filing_risk_screen
        recent = dict(form=['8-K'] * 13, filingDate=['2026-12-10'] * 12 + ['2026-12-09'],
                      accessionNumber=[f'0001045810-26-{i:06}' for i in range(13)],
                      primaryDocument=['nvda.htm'] * 13, items=['2.02'] * 12 + ['4.02'])
        data = {'cik': '0001045810', 'tickers': ['NVDA'], 'filings': {'recent': recent}}
        scan = filing_risk_screen(data, 'NVDA', 1045810, date(2026, 12, 12))
        self.assertEqual(scan['status'], 'flagged')
        self.assertEqual(scan['examined'], 13)
        self.assertEqual(scan['flags'][0]['item'], '4.02')
        recent['items'][-1] = ''
        self.assertEqual(filing_risk_screen(data, 'NVDA', 1045810, date(2026, 12, 12))['status'], 'incomplete')

    def test_review_items_and_recent_results_are_separate_from_flags(self):
        from app.modules.research.evidence import catalysts
        recent = dict(form=['8-K'] * 4, filingDate=['2026-12-10', '2026-11-12', '2026-11-11', '2026-10-01'],
                      accessionNumber=[f'0001045810-26-{i:06}' for i in range(4)],
                      primaryDocument=['nvda.htm'] * 4, items=['5.02', '2.02', '2.02', '3.01'])
        data = {'cik': '0001045810', 'tickers': ['NVDA'], 'filings': {'recent': recent}}
        scan = catalysts.filing_risk_screen(data, 'NVDA', 1045810, date(2026, 12, 12))
        self.assertEqual((scan['status'], scan['flags']), ('clear', []))
        self.assertEqual([(event['item'], event['filed']) for event in scan['review']],
                         [('2.02', '2026-11-12'), ('3.01', '2026-10-01')])

    def test_foreign_filers_are_identified_from_their_forms(self):
        from app.modules.research.evidence import catalysts
        for forms, wanted in ((['6-K', '20-F'], True), (['8-K', '10-K'], False), (['6-K', '10-Q'], False)):
            recent = dict(form=forms, filingDate=['2026-01-02'] * 2, accessionNumber=['0001045810-26-000001', '0001045810-26-000002'],
                          primaryDocument=['a.htm'] * 2, items=[''] * 2)
            data = {'cik': '1', 'tickers': ['TSM'], 'filings': {'recent': recent}}
            with self.subTest(forms=forms), patch.object(catalysts, 'resolve_cik', return_value=1), \
                 patch.object(catalysts, '_document', return_value=data):
                self.assertIs(catalysts._filings('TSM')['foreign_filer'], wanted)

    def test_endpoint_rejects_untracked_symbols_before_loading_sources(self):
        client = TestClient(app)
        url = '/api/v1/research/catalysts?ticker=NVDA'
        self.assertIn(client.get(url).status_code, (401, 403))
        app.dependency_overrides[require_local_session] = lambda: None
        try:
            with patch.object(router, 'snapshot') as snapshot, patch.object(router, 'load_watchlist', return_value=[]), patch.object(router.catalysts, 'load_catalysts') as load:
                snapshot.return_value.holdings = []
                self.assertEqual(client.get(url).status_code, 422)
                load.assert_not_called()
        finally:
            app.dependency_overrides.pop(require_local_session, None)
