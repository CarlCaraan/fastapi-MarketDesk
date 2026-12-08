from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.modules.news import analysis, service
from test_news_analysis import article, CNBC, GOOGLE, ORIGIN, PATH, REUTERS

NOW = datetime.now(timezone.utc) - timedelta(minutes=2)
DAY = NOW.date().isoformat()
APPLE = 'https://www.apple.com/newsroom/2025/05/apple-reports-second-quarter-results/'


def row(title, url=GOOGLE, published=NOW):
    return dict(title=title, url=url, published_at=published, summary='', source='News feed')


class NewsEventTests(unittest.TestCase):
    def test_anthropic_headline_recognizes_issuer_but_separates_hours_from_claim_verification(self):
        headline = 'ANT: Anthropic Stock Slides 8% as CEO Calls for Global Pause in AI Development'
        publication = datetime.fromisoformat('2026-12-08T14:44:00+08:00')
        with patch.object(analysis, 'load_public') as fetch, patch.object(analysis, 'ask_qwen') as model:
            data = analysis.analyze(row(headline, published=publication), [])
        self.assertEqual([(c['ticker'], c['relevance']) for c in data['companies']], [('ANT', 'mentioned')])
        self.assertEqual(data['evidence_status'], 'insufficient')
        self.assertEqual(data['reaction']['observed_reason'], 'Published outside U.S. regular trading hours.')
        self.assertEqual(data['reaction']['possible_reason'], 'Headline only; CEO remarks not independently verified.')
        self.assertIsNone(data['reaction']['observation'])
        self.assertIsNone(data['reaction']['possible'])
        fetch.assert_not_called()
        model.assert_not_called()

    def test_issuer_match_recognizes_explicit_tickers_without_accepting_bare_short_words(self):
        self.assertEqual(analysis.companies_in('$NVDA files its latest report'), ['NVDA'])
        self.assertEqual(analysis.companies_in('NASDAQ: ANT CEO speaks'), ['ANT'])
        self.assertEqual(analysis.companies_in('ANT species found in new study'), [])
        self.assertCountEqual(analysis.companies_in('ANT: Microsoft joins a consortium'), ['ANT', 'MSFT'])

    def check(self, title, pages, *, url=GOOGLE, filter_ticker='NVDA'):
        rows = [row(title, url), *(row(title, link) for link in pages if link != url)]
        with TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234),
                        headers={'Origin': ORIGIN, 'Sec-Fetch-Site': 'same-origin'}) as client, \
             patch('app.modules.auth.dependencies.get_session', return_value='Owner'), \
             patch.object(service, 'current_rows', return_value=(None, rows, None)), \
             patch.object(analysis, 'load_public', side_effect=lambda link, kind: pages.get(link)), \
             patch.object(analysis, 'ask_qwen', side_effect=AssertionError('no model for deterministic events')):
            response = client.post(PATH, json={'url': url, 'ticker': filter_ticker})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_dated_regulatory_order_with_independent_passages_returns_neutral_scenario(self):
        title = 'European Commission bans Microsoft from selling Windows'
        a = f'On {DAY}, the European Commission banned Microsoft from selling Windows.'
        b = f'The European Commission prohibited Microsoft from selling Windows on {DAY}.'
        result = self.check(title, {REUTERS: article(title, a, 'Jane Reporter'), CNBC: article(title, b, 'Tom Reporter')})
        self.assertEqual(result['evidence_status'], 'corroborated')
        self.assertEqual(result['companies'][0]['ticker'], 'MSFT')
        self.assertEqual(result['companies'][0]['relevance'], 'direct')
        self.assertEqual([item['quote'] for item in result['evidence'][1:]], [a, b])
        self.assertIn('If ', result['reaction']['possible'])
        self.assertIn('[2][3]', result['reaction']['possible'])
        self.assertIsNone(result['reaction']['possible_reason'])

    def test_primary_source_buyback_from_apple_newsroom_markup(self):
        when = datetime(2025, 5, 1, 21, tzinfo=timezone.utc)
        title = 'Apple authorizes an additional share buyback of up to $100 billion'
        selected = row(title, published=when)
        issuer = row('Apple reports second quarter results', APPLE, when)
        raw = (Path(__file__).parent / 'fixtures' / 'apple_newsroom_buyback_excerpt.html').read_bytes()
        with patch.object(analysis, 'load_public', side_effect=lambda link, kind: raw if link == APPLE else None), \
             patch.dict(sys.modules, {'app.modules.news.market_reaction': SimpleNamespace(
                 measure_observed=Mock(return_value=(None, 'No price bars.')))}):
            data = analysis.analyze(selected, [issuer])
        self.assertEqual(data['evidence_status'], 'primary_source')
        self.assertEqual(data['evidence'][1]['published_at'], when.date())
        self.assertIn('authorized an additional program to repurchase up to $100 billion', data['evidence'][1]['quote'])
        self.assertIn('If ', data['reaction']['possible'])
        self.assertIn('[2]', data['reaction']['possible'])
        self.assertEqual(data['reaction']['observed_reason'], 'No price bars.')

    def test_independent_cost_and_competitive_evidence_support_specific_scenarios(self):
        for title, body, rewrite, expected in (
            ('Microsoft announces layoffs of 1,000 employees', 'Microsoft announced layoffs of 1,000 employees',
             'Microsoft disclosed layoffs of 1,000 employees', 'severance'),
            ('Microsoft market share rose from 10% to 12% in US cloud infrastructure',
             'Microsoft market share increased from 10% to 12% in US cloud infrastructure',
             'Microsoft market share rose from 10% to 12% in US cloud infrastructure', 'market share'),
        ):
            with self.subTest(title=title):
                a, b = f'On {DAY}, {body}.', f'{rewrite} on {DAY}.'
                data = self.check(title, {REUTERS: article(title, a, 'Jane Reporter'), CNBC: article(title, b, 'Tom Reporter')})
                self.assertEqual(data['evidence_status'], 'corroborated')
                self.assertIn(expected, data['reaction']['possible'])
                self.assertIn('[2][3]', data['reaction']['possible'])

    def test_rejects_wrong_subject_time_negation_rumor_and_copies(self):
        title = 'Microsoft announces layoffs of 1,000 employees'
        valid = f'On {DAY}, Microsoft announced layoffs of 1,000 employees.'
        old = (NOW - timedelta(days=365)).date().isoformat()
        for passage in (valid.replace('Microsoft', 'Amazon'), valid.replace(DAY, old),
                        valid.replace('announced', 'did not announce'), valid.replace('announced', 'may announce'),
                        valid.replace(f'On {DAY}, ', ''), valid,
                        'An unverified report circulated. ' + valid.replace('announced', 'disclosed'),
                        f'Microsoft announced layoffs of 1,000 employees on {DAY}.', 'Elsewhere layoffs have been discussed.'):
            with self.subTest(passage=passage):
                data = self.check(title, {REUTERS: article(title, valid, 'Jane Reporter'), CNBC: article(title, passage, 'Tom Reporter')})
                self.assertEqual(data['evidence_status'], 'single_report')
                self.assertIsNone(data['reaction']['possible'])
                self.assertIn('independent', data['reaction']['possible_reason'].lower())
                self.assertIsNone(data['reaction']['observation'])

    def test_syndicated_or_same_byline_passages_cannot_confirm(self):
        title = 'Microsoft announces layoffs of 1,000 employees'
        a = f'On {DAY}, Microsoft announced layoffs of 1,000 employees.'
        b = f'Microsoft disclosed layoffs of 1,000 employees on {DAY}.'
        for author, extra in [('Jane Reporter', ''), ('Tom Reporter', '</p><p>(Reuters)')]:
            with self.subTest(author=author, extra=extra):
                body = article(title, b, author).replace(b'</p>', extra.encode() + b'</p>')
                result = self.check(title, {REUTERS: article(title, a, 'Jane Reporter'), CNBC: body})
                self.assertEqual(result['evidence_status'], 'single_report')
                self.assertIsNone(result['reaction']['possible'])

    def test_opposing_passage_in_one_article_still_blocks_scenario(self):
        title = 'Microsoft announces layoffs of 1,000 employees'
        a = f'On {DAY}, Microsoft announced layoffs of 1,000 employees.'
        b = f'Microsoft disclosed layoffs of 2,000 employees on {DAY}.'
        raw = article(title, a, 'Jane Reporter').replace(b'</article>', b'<p>' + b.encode() + b'</p></article>')
        result = self.check(title, {REUTERS: raw})
        self.assertEqual(result['evidence_status'], 'conflicting')
        self.assertEqual([d['quote'] for d in result['evidence'][1:]], [a, b])
        self.assertIsNone(result['reaction']['possible'])

    def test_distinguishes_conflicting_blocked_unsupported_and_unverified(self):
        title = 'Microsoft announces layoffs of 1,000 employees'
        valid = f'On {DAY}, Microsoft announced layoffs of 1,000 employees.'
        opposing = f'Microsoft announced layoffs of 2,000 employees on {DAY}.'
        results = [
            self.check(title, {REUTERS: article(title, valid, 'Jane Reporter'), CNBC: article(title, opposing, 'Tom Reporter')}),
            self.check(title, {REUTERS: None}),
            self.check('Microsoft faces competitive pressures', {}),
            self.check(title, {REUTERS: article(title, 'Layoffs were discussed.', 'Jane Reporter')}),
        ]
        self.assertEqual([d['evidence_status'] for d in results], ['conflicting', 'insufficient', 'insufficient', 'insufficient'])
        for data, term in zip(results, ('conflict', 'unavailable', 'unsupported', 'verify')):
            self.assertIsNone(data['reaction']['possible'])
            self.assertIn(term, data['reaction']['possible_reason'].lower())

    def test_observation_is_serialized_and_requested_only_for_verified_direct_issuer(self):
        title = 'Microsoft announces layoffs of 1,000 employees'
        a = f'On {DAY}, Microsoft announced layoffs of 1,000 employees.'
        b = f'Microsoft disclosed layoffs of 1,000 employees on {DAY}.'
        observation = dict(ticker='MSFT', source='Market feed', publication_at=NOW, start_at=NOW, end_at=NOW,
                           start_price=100.0, end_price=101.0, change_pct=1.0, volume=20, baseline_volume=10.0,
                           relative_volume=2.0)
        measure = Mock(return_value=(observation, None))
        with patch.dict(sys.modules, {'app.modules.news.market_reaction': SimpleNamespace(measure_observed=measure)}):
            available = self.check(title, {REUTERS: article(title, a, 'Jane Reporter'), CNBC: article(title, b, 'Tom Reporter')})
            measure.assert_called_once_with('MSFT', NOW)
            insufficient = self.check(title, {REUTERS: article(title, a, 'Jane Reporter')}, filter_ticker='MSFT')
            measure.assert_called_once()
        reaction = available['reaction']
        self.assertEqual(set(reaction), {'observed', 'possible', 'observed_reason', 'possible_reason', 'observation'})
        self.assertIsNone(reaction['observed'])
        self.assertIsNone(reaction['observed_reason'])
        self.assertEqual(reaction['observation']['ticker'], 'MSFT')
        self.assertEqual(reaction['observation']['relative_volume'], 2.0)
        self.assertIn('verified', insufficient['reaction']['observed_reason'].lower())
