import unittest
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch
from xml.sax.saxutils import escape

from fastapi.testclient import TestClient
from app.main import app
from app.modules.news import service

ORIGIN = 'http://localhost:5173'
PATH = '/api/v1/news/analyze'
GOOGLE = 'https://news.google.com/rss/articles/story'
HEADLINE = 'Microsoft reports quarterly revenue of $69.6 billion'
CNBC = 'https://www.cnbc.com/2026/12/08/microsoft-earnings.html'
REUTERS = 'https://www.reuters.com/technology/microsoft-earnings-2026-12-08/'
MICROSOFT = 'https://www.microsoft.com/en-us/Investor/earnings/FY-2027-Q1/press-release-webcast'


def feed(*rows):
    now = datetime.now(timezone.utc) - timedelta(minutes=2)
    entries = (f'<item><title>{escape(title + " - " + publisher)}</title>'
               f'<source>{escape(publisher)}</source><link>{escape(url)}</link>'
               f'<pubDate>{when or now:%a, %d %b %Y %H:%M:%S GMT}</pubDate>'
               f'<description>{escape(summary)}</description></item>'
               for title, publisher, url, summary, when in rows)
    return ('<rss><channel>' + ''.join(entries) + '</channel></rss>').encode()


def article(title, quote, author):
    published = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    metadata = json.dumps({'@type': 'NewsArticle', 'headline': title, 'datePublished': published,
                           'author': {'@type': 'Person', 'name': author}})
    return f'<script type="application/ld+json">{metadata}</script><article><p>{escape(quote)}</p></article>'.encode()


class AnalysisTests(unittest.TestCase):
    def test_retired_acquisition_deals_get_headline_only_analysis(self):
        from app.modules.news import analysis
        cases = (
            ('AMD stock expands physical AI reach with Robotec.ai acquisition', '2026-12-08T20:07:00+08:00'),
            ('NVIDIA to acquire Mellanox for $6.9 billion', '2019-03-11T18:00:00+00:00'),
        )
        for title, stamp in cases:
            with self.subTest(title=title), patch.object(analysis, 'load_public') as load:
                row = dict(title=title, url='https://news.google.com/rss/articles/example', source='Example',
                           summary='', published_at=datetime.fromisoformat(stamp))
                result = analysis.analyze(row, [])
                load.assert_not_called()
                self.assertEqual(result['evidence_status'], 'insufficient')
                self.assertEqual(result['analysis_status'], 'limited')
                self.assertEqual(result['reaction']['possible_reason'], 'Acquisition verification is not supported.')
                self.assertNotIn('acquisition', result)
        properties = app.openapi()['components']['schemas']['NewsAnalysisResponse']['properties']
        self.assertNotIn('acquisition', properties)

    def setUp(self):
        self.client = self.enterContext(TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234),
                                                   headers={'Origin': ORIGIN, 'Sec-Fetch-Site': 'same-origin'}))
        self.enterContext(patch.dict(service._cache, clear=True))
        self.enterContext(patch.dict(sys.modules, {'app.modules.news.market_reaction': SimpleNamespace(
            measure_observed=lambda *_: (None, 'No price bars.'))}))

    def authenticate(self, *rows):
        self.enterContext(patch('app.modules.auth.dependencies.get_session', return_value='Owner'))
        self.enterContext(patch('app.modules.news.analysis.load_public', create=True, return_value=None))
        self.enterContext(patch('app.modules.news.analysis.ask_qwen', create=True, return_value=None))
        return self.enterContext(patch('urllib.request.urlopen', side_effect=lambda *args, **kwargs: BytesIO(feed(*rows))))

    def test_authenticated_exact_lookup_uses_get_ticker_and_never_fetches_unknown_url(self):
        body = {'url': 'https://arbitrary.example/unknown', 'ticker': 'NVDA', 'symbols': 'MSFT,NVDA'}
        self.assertEqual(self.client.post(PATH, json=body).status_code, 401)
        fetch = self.authenticate((HEADLINE, 'Reuters', GOOGLE, '', None))
        self.assertEqual(self.client.post(PATH, json=body).status_code, 404)
        self.assertEqual(self.client.post(PATH, json={**body, 'ticker': 'bad/ticker'}).status_code, 422)
        fetch.assert_called_once()
        self.assertIn('%22NVDA%22', fetch.call_args.args[0].full_url)

    def test_duplicate_aggregator_headlines_are_unverified_and_filter_is_not_company(self):
        self.authenticate((HEADLINE, 'Reuters', GOOGLE, HEADLINE, None),
                          (HEADLINE, 'CNBC', GOOGLE + '-2', HEADLINE, None))
        result = self.client.post(PATH, json={'url': GOOGLE, 'ticker': 'NVDA', 'symbols': 'NVDA'} )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers['cache-control'], 'no-store')
        data = result.json()
        self.assertEqual(data['evidence_status'], 'insufficient')
        self.assertEqual(data['evidence'][0]['kind'], 'aggregator_headline')
        self.assertEqual(data['evidence'][0]['quote'], HEADLINE)
        self.assertNotIn('NVDA', [company['ticker'] for company in data['companies']])
        self.assertIsNone(data['reaction']['observed'])
        self.assertIsNone(data['reaction']['possible'])
        self.assertIsNone(data['reaction']['observation'])
        self.assertIn('verified', data['reaction']['observed_reason'])
        self.assertIn('verify', data['reaction']['possible_reason'])
        self.assertIn('unverified', data['interpretation'].lower())
        self.assertEqual(data['analysis_status'], 'limited')
        self.assertEqual(data['horizons'], [])

    def analyze_with_pages(self, articles, rows):
        self.authenticate(*rows)
        def load(url, kind):
            return articles.get(url)
        with patch('app.modules.news.analysis.load_public', create=True, side_effect=load):
            return self.client.post(PATH, json={'url': GOOGLE, 'ticker': 'MSFT'}).json()

    def test_same_specific_claim_on_issuer_page_is_primary_but_unrelated_passage_is_not(self):
        title = HEADLINE + ' in its earnings release'
        rows = [(HEADLINE, 'CNBC', GOOGLE, '', None), (title, 'Microsoft', MICROSOFT, '', None)]
        unrelated = 'Microsoft says that quarterly cloud revenue was $69.6 billion.'
        result = self.analyze_with_pages({MICROSOFT: article(title, unrelated, 'Microsoft')}, rows)
        self.assertEqual(result['evidence_status'], 'insufficient')
        self.assertIsNone(result['reaction']['possible'])
        supported = 'Microsoft reported quarterly revenue of $69.6 billion for the period.'
        result = self.analyze_with_pages({MICROSOFT: article(title, supported, 'Microsoft')}, rows)
        self.assertEqual(result['evidence_status'], 'primary_source')
        self.assertEqual(result['evidence'][1]['quote'], supported)
        self.assertEqual(result['companies'][0]['ticker'], 'MSFT')
        self.assertIsNone(result['reaction']['observed'])

    def test_distinct_reporting_is_required_for_corroboration(self):
        a = 'Microsoft reported quarterly revenue of $69.6 billion in its earnings release.'
        b = 'Microsoft posted quarterly revenue of $69.6 billion for the reporting period.'
        rows = [(HEADLINE, 'Reuters', GOOGLE, '', None), (HEADLINE, 'Reuters', REUTERS, '', None),
                (HEADLINE, 'CNBC', CNBC, '', None)]
        copied = {REUTERS: article(HEADLINE, a, 'Jane Reporter'), CNBC: article(HEADLINE, a, 'Tom Reporter')}
        self.assertEqual(self.analyze_with_pages(copied, rows)['evidence_status'], 'single_report')
        distinct = {**copied, CNBC: article(HEADLINE, b, 'Tom Reporter')}
        self.assertEqual(self.analyze_with_pages(distinct, rows)['evidence_status'], 'corroborated')
        different = {**copied, CNBC: article(HEADLINE, b.replace('69.6', '60.1'), 'Tom Reporter')}
        result = self.analyze_with_pages(different, rows)
        self.assertEqual(result['evidence_status'], 'conflicting')
        self.assertIsNone(result['reaction']['possible'])

    def test_public_discovery_checks_exact_ticker_and_validates_the_fetched_passage(self):
        self.authenticate((HEADLINE, 'Reuters', GOOGLE, '', None))
        yahoo_url = 'https://feeds.finance.yahoo.com/rss/2.0/headline?s=MSFT&region=US&lang=en-US'
        malicious = 'https://www.reuters.com.attacker.invalid/technology/microsoft-earnings-2026-12-08/'
        yesterday = datetime.now(timezone.utc) - timedelta(days=1, minutes=2)
        rss = feed((HEADLINE, 'Reuters', malicious, '', None),
                   (HEADLINE, 'CNBC', CNBC, '', yesterday), (HEADLINE, 'Reuters', REUTERS, '', None))
        passage = 'Microsoft posted quarterly revenue of $69.6 billion for the reporting period.'
        with patch('app.modules.news.analysis.load_public', side_effect=lambda url, kind: {
            yahoo_url: rss, REUTERS: article(HEADLINE, passage, 'Jane Reporter'),
        }.get(url)) as load:
            result = self.client.post(PATH, json={'url': GOOGLE, 'ticker': 'NVDA'}).json()
        self.assertEqual(result['evidence_status'], 'single_report')
        self.assertEqual(result['evidence'][-1]['quote'], passage)
        self.assertIn((yahoo_url, 'discovery'), [call.args for call in load.call_args_list])
        self.assertNotIn('NVDA', str(load.call_args_list))
        self.assertNotIn(malicious, str(load.call_args_list))
        self.assertNotIn(CNBC, str(load.call_args_list))

    def test_model_citation_must_resolve_to_verified_evidence(self):
        self.authenticate((HEADLINE, 'Reuters', GOOGLE, '', None), (HEADLINE, 'Reuters', REUTERS, '', None))
        passage = 'Microsoft posted quarterly revenue of $69.6 billion for the reporting period.'
        with patch('app.modules.news.analysis.load_public', side_effect=lambda url, kind: (
            article(HEADLINE, passage, 'Jane Reporter') if url == REUTERS else None
        )), patch('app.modules.news.analysis.ask_qwen', create=True, return_value={'citation': 1, 'lens': 'expectations'}) as qwen:
            limited = self.client.post(PATH, json={'url': GOOGLE, 'ticker': 'MSFT'}).json()
            self.assertEqual(limited['analysis_status'], 'limited')
            self.assertIsNone(limited['reaction']['possible'])
            self.assertIn('invalid', limited['reaction']['possible_reason'])
            qwen.return_value = {'citation': 2, 'lens': 'expectations'}
            available = self.client.post(PATH, json={'url': GOOGLE, 'ticker': 'MSFT'}).json()
        self.assertEqual(available['evidence_status'], 'single_report')
        self.assertEqual(available['analysis_status'], 'available')
        self.assertEqual([row['term'] for row in available['horizons']], ['short'])
        self.assertIn('[2]', available['reaction']['possible'])
        self.assertIsNone(available['reaction']['observed'])

    def test_microsoft_issuer_release_dateline_and_financial_bullet_prove_exact_claim(self):
        from app.modules.news.analysis import analyze
        release_date = datetime(2026, 10, 28, 20, tzinfo=timezone.utc)
        title = 'Microsoft reports first-quarter revenue of $92.3 billion'
        raw = b'''<main><p>Microsoft Announces First Quarter Results</p>
<p>REDMOND, Wash. \xe2\x80\x94 October 28, 2026 \xe2\x80\x94 Microsoft Corp. today announced the results</p>
<p>\xc2\xb7 Revenue was $92.3 billion and increased 19%</p></main>'''
        selected = {'title': title, 'source': 'Reuters', 'url': GOOGLE, 'published_at': release_date, 'summary': ''}
        with patch('app.modules.news.analysis.load_public', side_effect=lambda url, kind: raw if url == MICROSOFT else None), \
             patch('app.modules.news.analysis.ask_qwen', return_value=None):
            data = analyze(selected, [])
            self.assertEqual(data['evidence_status'], 'primary_source')
            self.assertEqual(data['evidence'][-1]['quote'], '· Revenue was $92.3 billion and increased 19%')
            other_period = analyze({**selected, 'title': title.replace('first-quarter', 'second-quarter')}, [])
            self.assertEqual(other_period['evidence_status'], 'insufficient')

    def test_semantic_lead_does_not_override_claim_validation(self):
        from app.modules.news import semantic_retrieval
        self.authenticate((HEADLINE, 'Reuters', GOOGLE, '', None),
                          (HEADLINE + ' as investors weigh results', 'Reuters', REUTERS, '', None))
        with patch.object(semantic_retrieval, 'rank_semantic', wraps=semantic_retrieval.rank_semantic) as rank, \
             patch('app.modules.news.analysis.load_public', side_effect=lambda url, kind: article(
                 HEADLINE, 'Microsoft reported quarterly cloud revenue of $69.6 billion.', 'Jane Reporter'
             ) if url == REUTERS else None) as load:
            data = self.client.post(PATH, json={'url': GOOGLE, 'ticker': 'NVDA'}).json()
        self.assertEqual(rank.call_args.kwargs['ticker'], 'MSFT')
        self.assertIn((REUTERS, 'article'), [call.args for call in load.call_args_list])
        self.assertEqual(data['evidence_status'], 'insufficient')
        self.assertEqual(len(data['evidence']), 1)

    def test_news_route_does_not_invoke_non_qwen_embeddings_when_benchmark_is_enabled(self):
        from app.modules.news import semantic_retrieval
        self.authenticate((HEADLINE, 'Reuters', GOOGLE, '', None),
                          ('Microsoft earnings preview describes revenue estimates', 'Reuters', REUTERS, '', None))
        with patch.dict(os.environ, {semantic_retrieval.ENABLE_ENV: '1'}), \
             patch.object(semantic_retrieval, '_embed', return_value=None) as embed:
            data = self.client.post(PATH, json={'url': GOOGLE, 'ticker': 'MSFT'}).json()
        embed.assert_not_called()
        self.assertEqual(data['evidence_status'], 'insufficient')
