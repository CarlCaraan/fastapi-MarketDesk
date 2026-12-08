from datetime import datetime, timedelta
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.modules.news import analysis, market_reaction, service
from test_news_analysis import GOOGLE, ORIGIN, PATH
from test_news_events import row

AMD = 'https://newsroom.amd.com/news/amd-deal-advances-physical-ai-robotics-simulation/'
NVDA = 'https://nvidianews.nvidia.com/news/nvidia-to-acquire-mellanox-for-6-9-billion'
AMD_TITLE = 'AMD stock expands physical AI reach with Robotec.ai acquisition'
NVDA_TITLE = 'NVIDIA to Acquire Mellanox for $6.9 Billion'
AMD_TIME = datetime.fromisoformat('2026-12-08T20:07:00+08:00')
NVDA_TIME = datetime.fromisoformat('2019-03-11T15:00:00+00:00')
FIXTURES = Path(__file__).parent / 'fixtures'
AMD_RAW = (FIXTURES / 'amd_newsroom_acquisition_excerpt.html').read_bytes()
NVDA_RAW = (FIXTURES / 'nvidia_newsroom_acquisition_excerpt.html').read_bytes()


class AcquisitionTests(unittest.TestCase):
    def check(self, title, when, pages, *, selected_url=GOOGLE, filter_ticker='MSFT', extra_rows=()):
        rows = [row(title, selected_url, when), *extra_rows]
        with TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234),
                        headers={'Origin': ORIGIN, 'Sec-Fetch-Site': 'same-origin'}) as client, \
             patch('app.modules.auth.dependencies.get_session', return_value='Owner'), \
             patch.object(service, 'current_rows', return_value=(None, rows, None)), \
             patch.object(analysis, 'load_public', side_effect=lambda link, kind: pages.get(link)) as load, \
             patch.object(market_reaction, 'measure_observed', return_value=(None, 'No price bars.')) as measure, \
             patch.object(analysis, 'ask_qwen', side_effect=AssertionError('no acquisition model')):
            response = client.post(PATH, json={'url': selected_url, 'ticker': filter_ticker})
        self.assertEqual(response.status_code, 200)
        return response.json(), load, measure

    def test_amd_completion_uses_prior_day_official_body_without_premarket_lookup(self):
        result, load, measure = self.check(AMD_TITLE, AMD_TIME, {AMD: AMD_RAW})
        self.assertEqual(result['evidence_status'], 'primary_source')
        self.assertEqual(result['acquisition'], dict(buyer='AMD', buyer_ticker='AMD', target='Robotec.ai',
                                                    target_ticker=None, status='completed', deal_price=None,
                                                    source_index=2))
        official = result['evidence'][1]
        self.assertEqual(official['url'], AMD)
        self.assertTrue(official['published_at'].startswith('2026-12-07T'))
        self.assertIn('has acquired Robotec.ai', official['quote'])
        self.assertIn('If ', result['reaction']['possible'])
        self.assertIn('simulation', result['reaction']['possible'])
        self.assertIn('[2]', result['reaction']['possible'])
        self.assertIsNone(result['reaction']['observation'])
        self.assertEqual(result['reaction']['observed_reason'], 'Pre-market · Not measured.')
        load.assert_called_once_with(AMD, 'article')
        measure.assert_not_called()

    def test_second_issuer_agreement_has_explicit_price_and_both_public_tickers(self):
        result, load, measure = self.check(NVDA_TITLE, NVDA_TIME, {NVDA: NVDA_RAW}, filter_ticker='MLNX')
        self.assertEqual(result['acquisition'], dict(buyer='NVIDIA', buyer_ticker='NVDA', target='Mellanox',
                         target_ticker='MLNX', status='agreed', deal_price='approximately $6.9 billion', source_index=2))
        self.assertIn('definitive agreement', result['evidence'][1]['quote'])
        self.assertIn('$6.9 billion', result['evidence'][1]['quote'])
        self.assertEqual([(c['ticker'], c['relevance']) for c in result['companies']], [('NVDA', 'direct'), ('MLNX', 'direct')])
        self.assertIn('NVIDIA', result['reaction']['observed_reason'])
        self.assertIn('not Mellanox', result['reaction']['observed_reason'])
        self.assertIn('If the deal closes', result['reaction']['possible'])
        self.assertEqual(result['horizons'], [])
        load.assert_called_once_with(NVDA, 'article')
        measure.assert_called_once_with('NVDA', NVDA_TIME)

    def test_rejects_rumors_wrong_buyers_targets_dates_stages_and_partnerships(self):
        cases = [
            ('AMD in talks to acquire Robotec.ai', AMD_TIME, {AMD: AMD_RAW}),
            ('AMD rumored to acquire Robotec.ai', AMD_TIME, {AMD: AMD_RAW}),
            ('AMD partnership with Robotec.ai', AMD_TIME, {AMD: AMD_RAW}),
            ('Robotec.ai acquisition', AMD_TIME, {AMD: AMD_RAW}),
            ('Microsoft acquires Robotec.ai', AMD_TIME, {AMD: AMD_RAW}),
            ('AMD acquires Robotec.ai Labs', AMD_TIME, {AMD: AMD_RAW}),
            (AMD_TITLE, AMD_TIME + timedelta(days=30), {AMD: AMD_RAW}),
            (AMD_TITLE, AMD_TIME - timedelta(days=1), {AMD: AMD_RAW}),
            (AMD_TITLE, AMD_TIME, {AMD: AMD_RAW.replace(b'2026-12-07', b'2026-12-06')}),
            (AMD_TITLE, AMD_TIME, {AMD: AMD_RAW.replace(b'has acquired', b'has partnered with')}),
            (AMD_TITLE, AMD_TIME, {AMD: AMD_RAW.replace(b'>Robotec.ai</a>', b'>Robotec.ai Labs</a>')}),
            (AMD_TITLE, AMD_TIME, {AMD: AMD_RAW.replace(b'AMD today announced', b'The report incorrectly claimed AMD today announced')}),
            ('AMD agrees to acquire Robotec.ai', AMD_TIME, {AMD: AMD_RAW}),
            ('NVIDIA completes acquisition of Mellanox', NVDA_TIME, {NVDA: NVDA_RAW}),
        ]
        for title, when, pages in cases:
            with self.subTest(title=title, when=when, pages=next(iter(pages))):
                result, _, measure = self.check(title, when, pages, filter_ticker='AMD')
                self.assertIsNone(result['acquisition'])
                self.assertIsNone(result['reaction']['possible'])
                measure.assert_not_called()

    def test_untrusted_urls_do_not_become_acquisition_sources(self):
        evil = 'https://evil.example/article'
        same_host = 'https://newsroom.amd.com/news/unreviewed/'
        result, load, measure = self.check(AMD_TITLE, AMD_TIME, {evil: AMD_RAW, same_host: AMD_RAW},
                                          selected_url=evil, extra_rows=[row(AMD_TITLE, same_host, AMD_TIME)])
        self.assertIsNone(result['acquisition'])
        self.assertEqual(result['reaction']['observed_reason'], 'Published outside U.S. regular trading hours.')
        load.assert_called_once_with(AMD, 'article')
        measure.assert_not_called()

    def test_price_not_taken_from_feed_or_from_an_unrelated_amount(self):
        raw = AMD_RAW.replace(b'</div></div>',
            b'<p>AMD reported quarterly revenue of $8 billion.</p></div></div>')
        result, _, _ = self.check('AMD acquires Robotec.ai for $99 billion', AMD_TIME, {AMD: raw})
        self.assertIsNotNone(result['acquisition'])
        self.assertIsNone(result['acquisition']['deal_price'])
        self.assertNotIn('$99 billion', result['interpretation'])

    def test_completion_lead_cannot_override_conditions_or_an_older_event_date(self):
        for tail in (b', subject to regulatory approval.', b', in 2025.',
                     b'. The acquisition closed in 2025.'):
            with self.subTest(tail=tail):
                raw = AMD_RAW.replace(AMD_RAW.split(b'</a>', 1)[1].split(b'</p>', 1)[0], tail, 1)
                result, _, measure = self.check(AMD_TITLE, AMD_TIME, {AMD: raw})
                self.assertIsNone(result['acquisition'])
                measure.assert_not_called()

    def test_stage_must_match_both_the_official_heading_and_body(self):
        raw = AMD_RAW.replace(b'AMD Acquires Robotec.ai to Advance Physical AI and Robotics Simulation',
                              b'AMD Signs Agreement to Acquire Robotec.ai')
        result, _, measure = self.check(AMD_TITLE, AMD_TIME, {AMD: raw})
        self.assertIsNone(result['acquisition'])
        measure.assert_not_called()


if __name__ == '__main__':
    unittest.main()
