import unittest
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
    def test_mismatched_or_unreadable_ticker_stops_before_research(self):
        from app.modules.research import chart_review
        data = BytesIO()
        Image.new('RGB', (80, 45), 'white').save(data, 'PNG')
        image = 'data:image/png;base64,' + b64encode(data.getvalue()).decode()
        with TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234)) as client, \
             patch('app.modules.auth.dependencies.get_session', return_value='Owner'), \
             patch('app.modules.research.router.snapshot'), \
             patch('app.modules.research.router.load_watchlist', return_value=['NVDA']), \
             patch.object(chart_review, 'list_patterns', return_value=[]) as patterns, \
             patch.object(chart_review, 'snapshot', return_value={'articles': [], 'unavailable_sources': []}) as news, \
             patch.object(chart_review, 'chat_json', return_value={'ticker': 'WMT', 'pattern_number': None,
                          'visual_basis': '', 'important_news': [], 'pros': [], 'cons': []}) as chat:
            payload = {'ticker': 'NVDA', 'chart_range': '1W', 'image': image}
            mismatch = client.post(PATH, json=payload, headers=HEADERS)
            chat.return_value['ticker'] = None
            unreadable = client.post(PATH, json=payload, headers=HEADERS)
        self.assertEqual(mismatch.status_code, 422)
        self.assertIn('WMT', mismatch.json()['detail'])
        self.assertIn('NVDA', mismatch.json()['detail'])
        self.assertEqual(unreadable.status_code, 422)
        self.assertIn('ticker is visible', unreadable.json()['detail'])
        patterns.assert_not_called()
        news.assert_not_called()
        self.assertEqual(chat.call_count, 2)
        self.assertEqual(chat.call_args.args[0], {})  # No selected ticker in the recognition prompt.

    def test_requires_session_and_chart(self):
        with TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234)) as client:
            self.assertEqual(client.post(PATH, json={'ticker': 'TEST'}, headers=HEADERS).status_code, 401)
            with patch('app.modules.auth.dependencies.get_session', return_value='Owner'):
                self.assertEqual(client.post(PATH, json={'ticker': 'TEST'}, headers=HEADERS).status_code, 422)

    def test_result_uses_inventory_metadata_and_valid_news_citations(self):
        from app.modules.research import chart_review
        data = BytesIO()
        Image.new('RGB', (80, 45), 'red').save(data, 'PNG')
        uri = 'data:image/png;base64,' + b64encode(data.getvalue()).decode()
        row = {'id': 'saved-id', 'name': 'Bearish Flag', 'category': 'bearish', 'image': uri,
               'confirmation': 'Close below support.', 'invalidation': 'Break above flag high.', 'reference': 'Library p. 4'}
        news = {'title': 'TEST lowers guidance', 'source': 'Publisher', 'url': 'https://example.com/guidance',
                'published_at': datetime.now(timezone.utc), 'summary': 'Lower guidance was reported.'}
        with patch.object(chart_review, 'list_patterns', return_value=[row, {**row, 'image': ''}]), \
             patch.object(chart_review, 'snapshot', return_value={'articles': [news], 'unavailable_sources': []}), \
             patch.object(chart_review, 'chat_json', side_effect=[{'ticker': 'TEST'}, {
                'pattern_number': 1, 'visual_basis': 'A sharp drop followed by a narrow rising range.',
                'similarity': 'partial',
                'important_news': [1, 1, 9], 'pros': [{'text': 'Invalid citation.', 'evidence': 9}],
                'cons': [{'text': 'Lower guidance may weigh on sentiment.', 'evidence': 1}],
             }]) as chat:
            result = chart_review.review(chart_review.ChartReviewInput(ticker='TEST', image=uri, chart_range='1D'), 'Watchlist')
        self.assertEqual(result['model'], 'qwen3.5:9b-q4_K_M')
        self.assertEqual((result['pattern']['id'], result['pattern']['name'], result['pattern']['category']),
                         ('saved-id', 'Bearish Flag', 'bearish'))
        self.assertEqual(result['reference_picture_count'], 1)
        self.assertEqual(result['pattern']['similarity'], 'partial')
        self.assertIn('an exact match is not required', chat.call_args.args[1])
        self.assertEqual(result['news'][0]['url'], news['url'])
        self.assertEqual(len(result['news']), 1)
        self.assertEqual(result['pros'], [])
        self.assertEqual(result['cons'][0]['evidence'], 1)
        self.assertEqual(chat.call_args.args[3], uri)
        self.assertTrue(chat.call_args.args[4])
        self.assertNotIn('indicator', result)

    def test_unmatched_cannot_use_pattern_as_a_summary_source(self):
        from app.modules.research.chart_review import evidence_points
        self.assertEqual(evidence_points([{'text': 'Made-up pattern.', 'evidence': 0}], None, set()), [])

    def test_chart_review_requires_an_exact_chart_range_and_forwards_it(self):
        from app.modules.research import chart_review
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
                 'important_news': [], 'pros': [], 'cons': []}]) as chat:
            result = chart_review.review(chart_review.ChartReviewInput(**body, chart_range='1TD'), 'Watchlist')
        self.assertEqual(chat.call_args.args[0]['chart_range'], '1TD')
        self.assertEqual(result['chart_range'], '1TD')

    def test_patterns_after_first_sheet_are_compared(self):
        from app.modules.research import chart_review
        data = BytesIO()
        Image.new('RGB', (16, 10), 'red').save(data, 'PNG')
        uri = 'data:image/png;base64,' + b64encode(data.getvalue()).decode()
        rows = [{'id': str(i), 'name': f'Pattern {i}', 'category': 'bullish', 'image': uri} for i in range(16)]
        candidate = {'pattern_number': 1, 'visual_basis': 'Two lows at the same level.', 'similarity': 'close'}
        with patch.object(chart_review, 'list_patterns', return_value=rows), \
             patch.object(chart_review, 'snapshot', return_value={'articles': [], 'unavailable_sources': ['Google News']}), \
             patch.object(chart_review, 'chat_json', side_effect=[{'ticker': 'TEST'}, {'pattern_number': None, 'visual_basis': ''},
                 candidate, {**candidate, 'important_news': [], 'pros': [], 'cons': []}]) as chat:
            result = chart_review.review(chart_review.ChartReviewInput(ticker='TEST', image=uri, chart_range='1D'), 'Watchlist')
        self.assertEqual(chat.call_count, 4)
        self.assertEqual(result['reference_picture_count'], 16)
        self.assertEqual(result['pattern']['id'], '15')
        self.assertEqual(result['news_status'], 'unavailable')
