import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app.modules.auth.dependencies import require_local_session
from app.modules.research import router


class FundamentalsTests(unittest.TestCase):
    def test_sec_directory_matches_exact_symbols_and_rejects_ambiguous_or_invalid_ids(self):
        from app.modules.research.evidence import fundamentals as sec
        entries = [('SNDK', 2023554), ('EXA.A', '0000012345'), ('EXA-A', 8), ('EXA.A', 12345),
                   ('DUP', 12), ('DUP', 13), ('BAD', True), ('ZERO', '0000000000'), ('FLOAT', 1.0)]
        directory = {str(i): {'ticker': ticker, 'cik_str': cik} for i, (ticker, cik) in enumerate(entries)}
        with patch.object(sec, '_document', side_effect=lambda url, _: directory if url == 'https://www.sec.gov/files/company_tickers.json' else ''):
            for ticker, wanted in [('SNDK', 2023554), ('EXA.A', 12345), ('EXA-A', 8), ('EXA', None),
                                   ('DUP', None), ('BAD', None), ('ZERO', None), ('FLOAT', None)]:
                with self.subTest(ticker=ticker):
                    self.assertEqual(sec.resolve_cik(ticker), wanted)

    def test_legacy_directory_is_only_a_fallback_for_an_unavailable_json_request(self):
        from app.modules.research.evidence import fundamentals as sec
        with patch.object(sec, '_document', side_effect=[OSError('SEC unavailable'), 'amd\t2488\n', {'tickers': ['AMD']}]) as document:
            self.assertEqual(sec.resolve_cik('AMD'), 2488)
            self.assertEqual(document.call_args_list[1].args[0], 'https://www.sec.gov/include/ticker.txt')
        # A former issuer in the old list must not stand in for the current one.
        with patch.object(sec, '_document', side_effect=[OSError('SEC unavailable'), 'blk\t1364742\n', {'tickers': []}]):
            self.assertIsNone(sec.resolve_cik('BLK'))
        with patch.object(sec, '_document', return_value={'0': {'ticker': 'NVDA', 'cik_str': 1045810}}) as document:
            self.assertIsNone(sec.resolve_cik('AMD'))
            document.assert_called_once()

    def test_daily_research_reuses_market_check_for_tracked_tickers_without_chart(self):
        client = TestClient(app)
        path = '/api/v1/research/daily?ticker=AMD'
        self.assertIn(client.get(path).status_code, (401, 403))
        with patch.dict(app.dependency_overrides, {require_local_session: lambda: None}), \
             patch.object(router, 'snapshot') as holdings, patch.object(router, 'load_watchlist', return_value=['AMD']), \
             patch('app.modules.research.chart.chart_market_data.market_data_check', return_value={'status': 'unavailable'}) as daily:
            holdings.return_value.holdings = []
            self.assertEqual(client.get('/api/v1/research/daily?ticker=NVDA').status_code, 422)
            daily.assert_not_called()
            self.assertEqual(client.get(path).json(), {'ticker': 'AMD', 'market_data': {'status': 'unavailable'}})
            daily.assert_called_once_with('AMD')

    def test_annual_metrics_with_filing_provenance(self):
        from app.modules.research.evidence.fundamentals import annual_metrics
        accession = '0000002488-26-000001'
        def rows(new, old):
            base = dict(end='2025-12-27', start='2024-12-29', form='10-K', accn=accession, filed='2026-02-01', val=new)
            return [base, dict(base, start='2023-12-31', end='2024-12-28', val=old),
                    dict(base, form='10-Q', end='2026-03-31', val=999)]
        tags = {tag: {'units': {unit: rows(current, prior)}} for tag, unit, current, prior in (
            ('RevenueFromContractWithCustomerExcludingAssessedTax', 'USD', 120, 100),
            ('EarningsPerShareDiluted', 'USD/shares', 2, -1),
            ('NetCashProvidedByUsedInOperatingActivities', 'USD', 30, 20),
            ('PaymentsToAcquirePropertyPlantAndEquipment', 'USD', 10, 12),
            ('PaymentsToAcquireProductiveAssets', 'USD', 14, 15),
            ('NetIncomeLoss', 'USD', 18, 10),
        )}
        result = annual_metrics({'cik': 2488, 'facts': {'us-gaap': tags}}, 2488)
        self.assertEqual(result['status'], 'available')
        self.assertEqual(annual_metrics({'cik': '0000002488', 'facts': {'us-gaap': tags}}, 2488), result)
        for rejected in ('0000002489', ' 2488', '+2488', '00000002488', 2488.0):
            with self.subTest(cik=rejected):
                self.assertEqual(annual_metrics({'cik': rejected, 'facts': {'us-gaap': tags}}, 2488)['status'], 'unavailable')
        self.assertEqual(result['period_end'], '2025-12-27')
        self.assertEqual(result['revenue']['current'], 120)
        self.assertAlmostEqual(result['revenue']['yoy_pct'], 20)
        self.assertEqual(result['eps'], {'current': 2, 'prior': -1})
        self.assertEqual(result['free_cash_flow'], {'current': 20, 'prior': 8})
        self.assertEqual(result['net_income'], {'current': 18, 'prior': 10})
        self.assertTrue(result['source_url'].endswith(f'/{accession}-index.htm'))
        revenue_rows = tags['RevenueFromContractWithCustomerExcludingAssessedTax']['units']['USD']
        amended = dict(revenue_rows[0], form='10-K/A', accn='0000002488-26-000002', filed='2026-03-01')
        revenue_rows.append(amended)
        self.assertEqual(annual_metrics({'cik': 2488, 'facts': {'us-gaap': tags}}, 2488), result)
        revenue_rows.pop()
        for tag in tags.values():
            for values in tag['units'].values():
                values.extend([dict(row, form='10-K/A', accn=amended['accn'], filed=amended['filed']) for row in values[:2]])
        complete_amendment = annual_metrics({'cik': 2488, 'facts': {'us-gaap': tags}}, 2488)
        self.assertTrue(complete_amendment['source_url'].endswith(f"/{amended['accn']}-index.htm"))
        self.assertEqual(complete_amendment['eps'], result['eps'])
        tags.pop('PaymentsToAcquirePropertyPlantAndEquipment')
        fallback = annual_metrics({'cik': 2488, 'facts': {'us-gaap': tags}}, 2488)
        self.assertEqual(fallback['free_cash_flow'], {'current': 16, 'prior': 5})
        self.assertEqual(fallback['free_cash_flow_capex'], 'productive_assets')
        tags.pop('PaymentsToAcquireProductiveAssets')
        self.assertIsNone(annual_metrics({'cik': 2488, 'facts': {'us-gaap': tags}}, 2488)['free_cash_flow'])
        self.assertEqual(annual_metrics({'cik': 1234, 'facts': {'us-gaap': tags}}, 2488)['status'], 'unavailable')

    def test_newest_year_is_found_after_a_company_changes_its_revenue_tag(self):
        from app.modules.research.evidence.fundamentals import annual_metrics
        def rows(year, new, old):
            base = dict(form='10-K', accn=f'0000000001-{(year + 1) % 100:02}-000001', filed=f'{year + 1}-02-20')
            return [dict(base, start=f'{year}-01-01', end=f'{year}-12-31', val=new),
                    dict(base, start=f'{year - 1}-01-01', end=f'{year - 1}-12-31', val=old)]
        for tag in ('RevenuesNetOfInterestExpense', 'RegulatedAndUnregulatedOperatingRevenue',
                    'RevenueFromContractWithCustomerIncludingAssessedTax'):
            with self.subTest(tag=tag):
                facts = {'Revenues': {'units': {'USD': rows(2016, 50, 40)}}, tag: {'units': {'USD': rows(2025, 110, 100)}}}
                result = annual_metrics({'cik': 1, 'facts': {'us-gaap': facts}}, 1)
                self.assertEqual((result['period_end'], result['revenue']['current']), ('2025-12-31', 110))
                self.assertAlmostEqual(result['revenue']['yoy_pct'], 10)

    def test_route_requires_session_and_tracked_ticker(self):
        client = TestClient(app)
        path = '/api/v1/research/fundamentals?ticker=AMD'
        self.assertIn(client.get(path).status_code, (401, 403))
        app.dependency_overrides[require_local_session] = lambda: None
        try:
            with patch.object(router, 'snapshot') as snapshot, patch.object(router, 'load_watchlist', return_value=['AMD']), patch.object(router.fundamentals, 'load_fundamentals', return_value={'status': 'unavailable'}) as load:
                snapshot.return_value.holdings = []
                self.assertEqual(client.get('/api/v1/research/fundamentals?ticker=NVDA').status_code, 422)
                load.assert_not_called()
                self.assertEqual(client.get(path).json(), {'ticker': 'AMD', 'status': 'unavailable'})
                load.assert_called_once_with('AMD')
        finally:
            app.dependency_overrides.pop(require_local_session, None)
