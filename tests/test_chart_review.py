import json
import unittest
from http.client import IncompleteRead
from base64 import b64encode
from datetime import datetime, timezone
from io import BytesIO
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image
from main import app

PATH = '/api/v1/research/chart-review'
ORIGIN = 'http://localhost:5173'
HEADERS = {'Origin': ORIGIN, 'Sec-Fetch-Site': 'same-origin'}


class ChartReviewTests(unittest.TestCase):
    def setUp(self):
        prices = patch('app.modules.research.chart.chart_review.market_data_check', return_value={'status': 'unavailable'})
        self.prices = prices.start()
        self.addCleanup(prices.stop)

    def test_etf_news_uses_fund_identity_not_the_sponsor(self):
        from app.modules.research.chart import chart_review

        def article(title, slug):
            return {'title': title, 'source': 'Publisher', 'url': f'https://example.com/{slug}',
                    'published_at': datetime.now(timezone.utc)}

        actual = article('Invesco Nasdaq 100 ETF updated its prospectus', 'fund')
        sponsor = article('Invesco reports earnings', 'sponsor')
        with patch.object(chart_review, 'list_patterns', return_value=[]), \
             patch.object(chart_review, 'issuer_names', return_value=('Invesco',)) as issuer, \
             patch.object(chart_review, 'snapshot', return_value={'articles': [sponsor, actual], 'unavailable_sources': []}), \
             patch.object(chart_review, 'chat_json', side_effect=[{'ticker': 'QQQM'}, {
                 'pattern_number': None, 'visual_basis': '', 'similarity': 'none',
                 'news_picks': [{'number': i, 'relevance': 'direct', 'field': 'title', 'kind': 'reported'} for i in (1, 2)],
             }]) as chat:
            result = chart_review.review(chart_review.ChartReviewInput(ticker='QQQM', image='fixture', chart_range='1W'), 'Watchlist')
        issuer.assert_not_called()
        self.assertEqual([item['title'] for item in result['news']], [actual['title']])
        self.assertEqual(chat.call_args.args[0]['asset_type'], 'ETF')

    def test_truncated_nimble_response_preserves_chart_and_news(self):
        from app.modules.research.chart import chart_review
        from app.modules.research.models import decision_summary

        article = {'title': 'TEST raises guidance', 'source': 'Publisher', 'url': 'https://example.com/story',
                   'published_at': datetime.now(timezone.utc)}
        self.prices.return_value = {
            'status': 'available', 'session_date': '2026-12-04', 'close': 115, 'prior_sessions': 20,
            'prior_high': 110, 'prior_low': 90, 'relation': 'above', 'relative_volume': 1.8, 'volume_meets_threshold': True,
        }
        with patch.object(chart_review, 'list_patterns', return_value=[]), \
             patch.object(chart_review, 'issuer_names', return_value=()), \
             patch.object(chart_review, 'snapshot', return_value={'articles': [article], 'unavailable_sources': []}), \
             patch.object(chart_review, 'chat_json', side_effect=[{'ticker': 'TEST'}, {
                'pattern_number': None, 'visual_basis': '', 'similarity': 'none',
                'news_picks': [{'number': 1, 'relevance': 'direct', 'field': 'title', 'kind': 'reported'}],
             }]), patch.object(decision_summary, 'build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.side_effect = IncompleteRead(b'{')
            result = chart_review.review(chart_review.ChartReviewInput(ticker='TEST', image='fixture', chart_range='1W'), 'Watchlist')
        self.assertEqual(result['ai_summary']['label'], 'unavailable')
        self.assertEqual(result['ai_summary']['reason'], 'model_unavailable')
        self.assertIsNone(result['ai_summary']['score'])
        self.assertEqual(result['ai_summary']['evidence_checklist']['daily_data'], 'ready')
        self.assertEqual(result['news'][0]['title'], article['title'])
        self.assertIsNone(result['pattern'])
        self.assertEqual(result['market_data']['close'], 115)

    def test_issuer_name_and_publisher_excerpt_flow_through_feed(self):
        from app.modules.news import service as news_service
        from app.modules.research.chart import chart_review
        from app.modules.research.evidence import issuer
        title = 'Nvidia raises its full-year revenue forecast'
        quote = 'The company raised its full-year forecast on Friday.'
        now = datetime.now(timezone.utc)
        markup = (f'<rss><channel><item><title>{title}</title><source>Publisher</source>'
                  f'<link>https://example.com/nvidia</link><pubDate>{now:%a, %d %b %Y %H:%M:%S GMT}</pubDate>'
                  f'<description><![CDATA[<p>{quote}</p>]]></description></item></channel></rss>').encode()
        def rss(request, **kwargs):
            return BytesIO(markup if 'feeds.finance.yahoo.com' in request.full_url else b'<rss><channel/></rss>')
        def model(context, *args, **kwargs):
            if not context:
                return {'ticker': 'NVDA'}
            row, = context['news']
            return {'pattern_number': None, 'visual_basis': '', 'similarity': 'none', 'news_picks': [
                {'number': row['number'], 'relevance': 'direct', 'field': 'excerpt', 'kind': 'reported'},
            ]}
        identity = {'chart': {'result': [{'meta': {'symbol': 'NVDA', 'instrumentType': 'EQUITY', 'longName': 'NVIDIA Corporation'}}]}}
        issuer._load_names.cache_clear()
        self.addCleanup(issuer._load_names.cache_clear)
        with patch.dict(news_service._cache, clear=True), patch.object(chart_review, 'list_patterns', return_value=[]), \
             patch('urllib.request.urlopen', side_effect=rss), \
             patch.object(issuer, 'urlopen', return_value=BytesIO(json.dumps(identity).encode())) as fetch_identity, \
             patch.object(chart_review, 'chat_json', side_effect=model):
            result = chart_review.review(chart_review.ChartReviewInput(ticker='NVDA', image='fixture', chart_range='1W'), 'Watchlist')
        self.assertIn('/chart/NVDA?', fetch_identity.call_args.args[0].full_url)
        row, = result['news']
        self.assertEqual((row['title'], row['evidence'], row['relevance']), (title, quote, 'direct'))

    def test_uses_only_source_text_and_keeps_industry_separate(self):
        from app.modules.research.chart import chart_review
        titles = [
            'ANT - Compute commitments may support AI demand',
            'Anthropic, OpenAI to speed up migration to post-quantum cryptography',
            'Other company lowers guidance',
            'Analysts announce additional risk',
            'A significant announcement for other companies',
        ]
        articles = [{'title': title, 'summary': '', 'source': 'Publisher',
                     'url': f'https://example.com/{i}', 'published_at': datetime.now(timezone.utc)}
                    for i, title in enumerate(titles)]
        articles[0]['summary'] = 'The publisher expects the commitments to support demand.'
        with patch.object(chart_review, 'list_patterns', return_value=[]), \
             patch.object(chart_review, 'snapshot', return_value={'articles': articles, 'unavailable_sources': []}), \
             patch.object(chart_review, 'issuer_names', return_value=()), patch.object(chart_review, 'chat_json') as chat:
            def model(context, *args, **kwargs):
                if not context:
                    return {'ticker': 'ANT'}
                indexes = {row['title']: row['number'] for row in context['news']}
                def pick(title, relevance, field, kind='unspecified'):
                    return {'number': indexes[title], 'relevance': relevance, 'field': field, 'kind': kind}
                return {'pattern_number': None, 'visual_basis': '', 'similarity': 'none',
                        'news_picks': [pick(titles[0], 'direct', 'excerpt', 'analysis'),
                                       pick(titles[1], 'industry', 'title'),
                                       pick(titles[2], 'direct', 'title'),
                                       pick(titles[3], 'industry', 'excerpt'),
                                       pick(titles[4], 'direct', 'title')],
                        'important_news': [indexes[titles[1]]], 'pros': [],
                        'cons': [{'evidence': indexes[titles[1]], 'text': 'Product launches could be delayed.'}]}
            chat.side_effect = model
            result = chart_review.review(chart_review.ChartReviewInput(ticker='ANT', image='fixture', chart_range='1W'), 'Watchlist')
        self.assertEqual([(row['relevance'], row['evidence'], row['kind']) for row in result['news']], [
            ('direct', articles[0]['summary'], 'analysis'), ('industry', titles[1], 'unspecified'),
        ])
        self.assertNotIn('Product launches', str(result))
        self.assertNotIn('pros', result)
        self.assertNotIn('cons', result)

    def test_mismatched_or_unreadable_ticker_stops_before_research(self):
        from app.modules.research.chart import chart_review
        data = BytesIO()
        Image.new('RGB', (80, 45), 'white').save(data, 'PNG')
        image = 'data:image/png;base64,' + b64encode(data.getvalue()).decode()
        with TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234)) as client, \
             patch('app.modules.auth.dependencies.get_session', return_value='Owner'), \
             patch('app.modules.research.router.snapshot'), \
             patch('app.modules.research.router.load_watchlist', return_value=['NVDA']), \
             patch.object(chart_review, 'list_patterns', return_value=[]) as patterns, \
             patch.object(chart_review, 'snapshot', return_value={'articles': [], 'unavailable_sources': []}) as news, \
             patch.object(chart_review, 'chat_json', return_value={'ticker': 'WMT'}) as chat:
            payload = {'ticker': 'NVDA', 'chart_range': '1W', 'image': image}
            mismatch = client.post(PATH, json=payload, headers=HEADERS)
            chat.return_value['ticker'] = None
            unreadable = client.post(PATH, json=payload, headers=HEADERS)
        self.assertEqual(mismatch.status_code, 422)
        self.assertNotIn('WMT', mismatch.json()['detail'])
        self.assertIn('NVDA', mismatch.json()['detail'])
        self.assertIn('Could not verify', mismatch.json()['detail'])
        self.assertEqual(unreadable.status_code, 422)
        self.assertIn('ticker is visible', unreadable.json()['detail'])
        patterns.assert_not_called()
        news.assert_not_called()
        self.assertEqual(chat.call_count, 2)
        self.prices.assert_not_called()
        self.assertEqual(chat.call_args.args[0], {})  # No selected ticker in the recognition prompt.

    def test_direct_issuer_evidence_is_shortlisted_before_unrelated_material_headlines(self):
        from app.modules.research.chart import chart_review
        now = datetime.now(timezone.utc)
        stories = [dict(title=f'Other issuer {i} reports earnings', source='Wire', url=f'https://example.com/{i}',
                        published_at=now) for i in range(chart_review.NEWS_LIMIT)]
        target = dict(title='Chipmaker opens new office', summary='NVIDIA confirmed the opening.',
                      source='Publisher', url='https://example.com/direct', published_at=now)

        def model(context, *args, **kwargs):
            if not context:
                return {'ticker': 'NVDA'}
            return dict(pattern_number=None, visual_basis='', similarity='none', news_picks=[
                dict(number=row['number'], relevance='direct', field='excerpt', kind='reported')
                for row in context['news'] if row['direct_candidate']])

        with patch.object(chart_review, 'list_patterns', return_value=[]), \
             patch.object(chart_review, 'snapshot', return_value={'articles': stories + [target], 'unavailable_sources': []}), \
             patch.object(chart_review, 'issuer_names', return_value=('NVIDIA',)), \
             patch.object(chart_review, 'chat_json', side_effect=model) as chat:
            result = chart_review.review(chart_review.ChartReviewInput(ticker='NVDA', image='fixture', chart_range='1W'), 'Watchlist')
        self.assertEqual(len(chat.call_args.args[0]['news']), chart_review.NEWS_LIMIT)
        self.assertEqual([row['url'] for row in result['news']], [target['url']])

    def test_requires_session_and_chart(self):
        with TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234)) as client:
            self.assertEqual(client.post(PATH, json={'ticker': 'TEST'}, headers=HEADERS).status_code, 401)
            with patch('app.modules.auth.dependencies.get_session', return_value='Owner'):
                self.assertEqual(client.post(PATH, json={'ticker': 'TEST'}, headers=HEADERS).status_code, 422)

    def test_result_uses_inventory_metadata_and_valid_news_citations(self):
        from app.modules.research.chart import chart_review
        data = BytesIO()
        Image.new('RGB', (80, 45), 'red').save(data, 'PNG')
        uri = 'data:image/png;base64,' + b64encode(data.getvalue()).decode()
        row = {'id': 'saved-id', 'name': 'Bearish Flag', 'category': 'bearish', 'image': uri,
               'confirmation': 'Close below support.', 'invalidation': 'Break above flag high.', 'reference': 'Library p. 4'}
        news = {'title': 'TEST lowers guidance', 'source': 'Publisher', 'url': 'https://example.com/guidance',
                'published_at': datetime.now(timezone.utc), 'summary': 'Lower guidance was reported.'}
        with patch.object(chart_review, 'list_patterns', return_value=[row, {**row, 'image': ''}]), \
             patch.object(chart_review, 'issuer_names', return_value=()), \
             patch.object(chart_review, 'snapshot', return_value={'articles': [news], 'unavailable_sources': []}), \
             patch.object(chart_review, 'chat_json', side_effect=[{'ticker': 'TEST'}, {
                'pattern_number': 1, 'visual_basis': 'A sharp drop followed by a narrow rising range.',
                'similarity': 'partial',
                'news_picks': [{'number': i, 'relevance': 'direct', 'field': 'title', 'kind': 'reported'} for i in (1, 1, 9)],
             }]) as chat:
            result = chart_review.review(chart_review.ChartReviewInput(ticker='TEST', image=uri, chart_range='1D'), 'Watchlist')
        self.assertEqual(result['model'], 'qwen3.5:9b-q4_K_M')
        self.assertEqual((result['pattern']['id'], result['pattern']['name'], result['pattern']['category']),
                         ('saved-id', 'Bearish Flag', 'bearish'))
        self.assertEqual(result['reference_picture_count'], 1)
        self.assertEqual(result['market_data'], {'status': 'unavailable'})
        self.prices.assert_called_once_with('TEST')
        self.assertNotIn('market_data', chat.call_args.args[0])
        self.assertEqual(result['pattern']['similarity'], 'partial')
        self.assertIn('an exact match is not required', chat.call_args.args[1])
        self.assertEqual(result['news'][0]['url'], news['url'])
        self.assertEqual(len(result['news']), 1)
        self.assertEqual(result['news'][0]['evidence'], news['title'])
        self.assertEqual(result['news'][0]['evidence_field'], 'title')
        self.assertEqual(chat.call_args.args[3], uri)
        self.assertTrue(chat.call_args.args[4])
        self.assertNotIn('indicator', result)

    def test_model_schema_rejects_freeform_news_claims(self):
        from pydantic import ValidationError
        from app.modules.research.chart.chart_review import ChartSummary
        with self.assertRaises(ValidationError):
            ChartSummary(pattern_number=None, similarity='none', visual_basis='', news_picks=[
                {'number': 1, 'relevance': 'direct', 'field': 'title', 'kind': 'reported', 'text': 'Unverified claim.'},
            ])

    def test_chart_review_requires_an_exact_chart_range_and_forwards_it(self):
        from app.modules.research.chart import chart_review
        data = BytesIO()
        Image.new('RGB', (16, 10), 'red').save(data, 'PNG')
        uri = 'data:image/png;base64,' + b64encode(data.getvalue()).decode()
        body = {'ticker': 'TEST', 'image': uri}
        with TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234)) as client, \
             patch('app.modules.auth.dependencies.get_session', return_value='Owner'), \
             patch('app.modules.research.router.snapshot') as portfolio:
            invalid = [body, {**body, 'chart_range': ''}, {**body, 'chart_range': 'YTD'},
                       {'ticker': 'TEST', 'chart_range': '1TD'}]
            for payload in invalid:
                self.assertEqual(client.post(PATH, json=payload, headers=HEADERS).status_code, 422)
            portfolio.assert_not_called()
        for selected in ('1D', '1W', '1M', '3M', '1TD', '1YR', '5YR'):
            self.assertEqual(chart_review.ChartReviewInput(**body, chart_range=selected).chart_range, selected)
        with patch.object(chart_review, 'list_patterns', return_value=[]), \
             patch.object(chart_review, 'snapshot', return_value={'articles': [], 'unavailable_sources': []}), \
             patch.object(chart_review, 'chat_json', side_effect=[{'ticker': 'TEST'}, {'pattern_number': None, 'visual_basis': '',
                 'news_picks': []}]) as chat:
            result = chart_review.review(chart_review.ChartReviewInput(**body, chart_range='1TD'), 'Watchlist')
        self.assertEqual(chat.call_args.args[0]['chart_range'], '1TD')
        self.assertEqual(result['chart_range'], '1TD')

    def test_patterns_after_first_sheet_are_compared(self):
        from app.modules.research.chart import chart_review
        data = BytesIO()
        Image.new('RGB', (16, 10), 'red').save(data, 'PNG')
        uri = 'data:image/png;base64,' + b64encode(data.getvalue()).decode()
        rows = [{'id': str(i), 'name': f'Pattern {i}', 'category': 'bullish', 'image': uri} for i in range(16)]
        candidate = {'pattern_number': 1, 'visual_basis': 'Two lows at the same level.', 'similarity': 'close'}
        with patch.object(chart_review, 'list_patterns', return_value=rows), \
             patch.object(chart_review, 'snapshot', return_value={'articles': [], 'unavailable_sources': ['Google News']}), \
             patch.object(chart_review, 'chat_json', side_effect=[{'ticker': 'TEST'}, {'pattern_number': None, 'visual_basis': ''},
                 candidate, {**candidate, 'news_picks': []}]) as chat:
            result = chart_review.review(chart_review.ChartReviewInput(ticker='TEST', image=uri, chart_range='1D'), 'Watchlist')
        self.assertEqual(chat.call_count, 4)
        self.assertEqual(result['reference_picture_count'], 16)
        self.assertEqual(result['pattern']['id'], '15')
        self.assertEqual(result['news_status'], 'unavailable')
