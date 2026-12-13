import unittest
import json
from base64 import b64decode, b64encode
from io import BytesIO
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image
from main import app

PATH = '/api/v1/research/generate'
BODY = {'ticker': 'NVDA', 'market_phase': 'pre-market'}
NEWS = {'title': 'NVDA reports results', 'source': 'Publisher', 'url': 'https://example.com/story', 'summary': 'Excerpt', 'published_at': '2026-12-04'}
TECH = {'trend': 'Mixed', 'range_signal': 'Inside range', 'volume_confirmed': False,
        'prior_20_high': 140.03, 'prior_20_low': 67.02}


class ResearchTests(unittest.TestCase):
    def test_chart_and_numbered_reference_images_reach_ollama(self):
        from app.modules.research.models import service
        data = BytesIO()
        Image.new('RGB', (80, 40), 'navy').save(data, 'PNG')
        uri = 'data:image/png;base64,' + b64encode(data.getvalue()).decode()
        refs = [{'name': 'Double Bottom', 'category': 'bullish', 'image': uri},
                {'name': 'Bad image', 'category': 'bearish', 'image': 'not an image'}]
        reply = json.dumps({'message': {'content': json.dumps({'indicator': 'Hold', 'explanation': 'Wait for confirmation.',
                                                              'news_direction': 'neutral', 'news_index': None})}}).encode()
        with patch.object(service, 'snapshot', return_value={'articles': [NEWS]}), \
             patch.object(service, 'load_daily', return_value=TECH), \
             patch.object(service, 'pattern_references', return_value=refs), \
             patch.object(service, 'build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value = reply
            result = service.generate(service.ResearchInput(**BODY, image=uri), 'Watchlist')
        payload = json.loads(opener.return_value.open.call_args.args[0].data)
        self.assertEqual(payload['model'], 'qwen3.5:9b-q4_K_M')
        message = payload['messages'][1]
        self.assertEqual(len(message['images']), 2)
        self.assertEqual(b64decode(message['images'][0]), data.getvalue())
        with Image.open(BytesIO(b64decode(message['images'][1]))) as sheet:
            self.assertGreater(sheet.width, 80)
            self.assertEqual(sheet.convert('RGB').getpixel((30, 35)), (0, 0, 128))
        notes = json.loads(message['content'])['pattern_references']
        self.assertEqual(notes[0]['picture_number'], 1)
        self.assertNotIn('picture_number', notes[1])
        self.assertTrue(all('image' not in note for note in notes))
        self.assertEqual(result['reference_picture_count'], 1)

    def test_local_session_required(self):
        with TestClient(app, base_url='http://localhost:5173', client=('127.0.0.1', 1234)) as client:
            self.assertEqual(client.post(PATH, json=BODY, headers={'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-origin'}).status_code, 401)

    def test_generation_uses_news_references_phase_and_valid_daily_without_screenshot(self):
        from app.modules.research.models import service
        tech = {'trend': 'Uptrend', 'range_signal': 'Breakout', 'volume_confirmed': True,
                'short_setup': {'signal': 'Experimental bearish setup'}}
        with patch.object(service, 'snapshot', return_value={'articles': [NEWS], 'unavailable_sources': []}), \
             patch.object(service, 'load_daily', return_value=tech), \
             patch.object(service, 'pattern_references', return_value=[{'name': 'Double Bottom', 'category': 'bullish'}]), \
             patch.object(service, 'run_ollama', return_value={'indicator': 'Strong Buy', 'explanation': 'The news reports results.',
                                                              'news_direction': 'positive', 'news_index': 0}) as model:
            result = service.generate(service.ResearchInput(**BODY), 'Watchlist')
        context, image = model.call_args.args
        self.assertIsNone(image)
        self.assertEqual(context['market_phase'], 'pre-market')
        self.assertEqual(context['news'][0]['title'], NEWS['title'])
        self.assertEqual(context['pattern_references'][0]['name'], 'Double Bottom')
        self.assertEqual(context['daily_technical'], {key: value for key, value in tech.items() if key != 'short_setup'})
        self.assertEqual(result['daily_technical']['short_setup'], tech['short_setup'])
        self.assertEqual(result['indicator'], 'Strong Buy')
        self.assertEqual(result['readiness']['buy']['percentage'], 100)
        self.assertEqual(result['readiness']['sell']['percentage'], 25)
        self.assertEqual(result['readiness']['news_source_index'], 0)
        self.assertEqual(result['sources'][0]['url'], NEWS['url'])

    def test_model_cannot_override_unconfirmed_daily_setup(self):
        from app.modules.research.models import service
        with patch.object(service, 'load_daily', return_value=TECH), \
             patch.object(service, 'snapshot', return_value={'articles': [NEWS]}), \
             patch.object(service, 'pattern_references', return_value=[]), \
             patch.object(service, 'run_ollama', return_value={'indicator': 'Sell', 'explanation': 'Fixture',
                                                              'news_direction': 'neutral', 'news_index': None}):
            holding = service.generate(service.ResearchInput(**BODY), 'Current Holdings')
            watchlist = service.generate(service.ResearchInput(**BODY), 'Watchlist')
        self.assertEqual(holding['indicator'], 'Hold')
        self.assertEqual(watchlist['indicator'], 'No Setup')
        self.assertEqual(watchlist['readiness']['buy']['percentage'], 0)
        self.assertEqual(watchlist['readiness']['sell']['percentage'], 0)
        self.assertEqual(watchlist['confirmation'], {'breakout_above': 140.03, 'breakdown_below': 67.02,
                                                     'minimum_relative_volume': 1.5})
        self.assertNotIn('Fixture', watchlist['explanation'])

    def test_unconfirmed_aligned_move_is_watch_only_for_watchlist(self):
        from app.modules.research.models import service
        for trend, range_signal, model_signal, expected in (
            ('Uptrend', 'Breakout', 'Strong Buy', 'Bullish Watch'),
            ('Downtrend', 'Breakdown', 'Sell', 'Bearish Watch'),
        ):
            with self.subTest(trend=trend), \
                 patch.object(service, 'load_daily', return_value={**TECH, 'trend': trend, 'range_signal': range_signal}), \
                 patch.object(service, 'snapshot', return_value={'articles': [NEWS]}), \
                 patch.object(service, 'pattern_references', return_value=[]), \
                 patch.object(service, 'run_ollama', return_value={'indicator': model_signal, 'explanation': 'Fixture',
                                                                  'news_direction': 'positive' if trend == 'Uptrend' else 'negative',
                                                                  'news_index': 0}):
                body = service.ResearchInput(**BODY)
                watchlist = service.generate(body, 'Watchlist')
                holding = service.generate(body, 'Current Holdings')
                self.assertEqual(watchlist['indicator'], expected)
                self.assertEqual(holding['indicator'], 'Hold')
                self.assertEqual(watchlist['readiness'], holding['readiness'])
                side = 'buy' if trend == 'Uptrend' else 'sell'
                self.assertEqual(holding['readiness'][side], {'percentage': 75,
                    'checks': {'daily_close': True, 'trend': True, 'volume': False, 'news': True}})

    def test_news_citation_is_required_to_confirm_direction_or_show_readiness(self):
        from app.modules.research.models import service
        daily = {**TECH, 'trend': 'Downtrend', 'range_signal': 'Breakdown', 'volume_confirmed': True}
        review = {'indicator': 'Sell', 'explanation': 'Fixture', 'news_direction': 'negative', 'news_index': 4}
        with patch.object(service, 'load_daily', return_value=daily), \
             patch.object(service, 'snapshot', return_value={'articles': [NEWS]}), \
             patch.object(service, 'pattern_references', return_value=[]), \
             patch.object(service, 'run_ollama', return_value=review):
            rejected = service.generate(service.ResearchInput(**BODY), 'Current Holdings')
            review['news_index'] = 0
            confirmed = service.generate(service.ResearchInput(**BODY), 'Current Holdings')
            review['indicator'] = 'Hold'
            pending = service.generate(service.ResearchInput(**BODY), 'Current Holdings')
        self.assertEqual(rejected['indicator'], 'Hold')
        self.assertNotIn('readiness', rejected)
        self.assertIn('news', rejected['readiness_unavailable'].lower())
        self.assertEqual(confirmed['readiness']['sell']['percentage'], 100)
        self.assertEqual(confirmed['indicator'], 'Sell')
        self.assertEqual(pending['readiness']['sell']['percentage'], 75)
        self.assertTrue(pending['readiness']['review_pending'])
