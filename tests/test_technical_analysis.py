import json
import os
import unittest
from base64 import b64decode, b64encode
from io import BytesIO
from unittest.mock import patch
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi.testclient import TestClient
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from app.core.database import get_engine
from main import app


PATTERNS = '/api/v1/technical-analysis/patterns'
ORIGIN = 'http://localhost:5173'
CLIENT = dict(base_url=ORIGIN, client=('127.0.0.1', 1234),
              headers={'Origin': ORIGIN, 'Sec-Fetch-Site': 'same-origin'})
EXAMPLE_ID = 'b6dd0c9e-17e0-41d3-9477-04de92c3c278'


def raster_data_url(fmt='PNG', size=(2, 2), **options):
    with BytesIO() as output:
        Image.new('RGB', size, 'red').save(output, fmt, **options)
        return f'data:image/{fmt.lower()};base64,' + b64encode(output.getvalue()).decode('ascii')


class TechnicalAnalysisTests(unittest.TestCase):
    def test_pdf_defaults_are_read_only_and_identified_by_id_not_source_text(self):
        ids = [uuid5(NAMESPACE_URL, f'marketdesk:10-technical-patterns:pattern-{i:02}') for i in range(1, 16)]
        body = dict(name='Example', category='bullish', image=raster_data_url(), reference='10 Technical Patterns, p. 3 (PDF page)')
        items = [dict(body, id=id) for id in [*ids, UUID(EXAMPLE_ID)]]
        with TestClient(app, **CLIENT) as client, \
             patch('app.modules.auth.dependencies.get_session', return_value='Owner'), \
             patch('app.modules.technical_analysis.service.list_patterns', return_value=items), \
             patch('app.modules.technical_analysis.service.get_engine', side_effect=AssertionError('Protected writes must not reach PostgreSQL')):
            self.assertEqual([item.get('system_default') for item in client.get(PATTERNS).json()], [True] * 15 + [False])
            for id in ids:
                for method, payload in [('PUT', {'json': body}), ('DELETE', {})]:
                    denied = client.request(method, f'{PATTERNS}/{id}', **payload)
                    self.assertEqual(denied.status_code, 403)
                    self.assertEqual(denied.headers['Cache-Control'], 'no-store')

    def test_all_pattern_methods_require_a_local_session(self):
        with TestClient(app, **CLIENT) as client:
            for method, url in [('GET', PATTERNS), ('POST', PATTERNS),
                                ('PUT', f'{PATTERNS}/{EXAMPLE_ID}'), ('DELETE', f'{PATTERNS}/{EXAMPLE_ID}')]:
                with self.subTest(method=method):
                    body = {'json': {}} if method in ('POST', 'PUT') else {}
                    self.assertEqual(client.request(method, url, **body).status_code, 401)
                    self.assertEqual(client.request(method, url, headers={'Origin': 'https://example.test'},
                                                    **body).status_code, 403)

    def test_post_and_put_reject_missing_or_unsafe_images_without_echoing_them(self):
        png = raster_data_url()
        svg = b64encode(b'<svg xmlns="http://www.w3.org/2000/svg"/>').decode('ascii')
        invalid_images = {
            'missing': {},
            'empty': {'image': ''},
            'remote': {'image': 'https://example.test/private.png'},
            'svg': {'image': 'data:image/svg+xml;base64,' + svg},
            'disguised SVG': {'image': 'data:image/png;base64,' + svg},
            'wrong MIME': {'image': png.replace('image/png', 'image/jpeg')},
            'malformed base64': {'image': png[:-4] + '!?=='},
            'truncated raster': {'image': png[:-32]},
            'too many pixels': {'image': raster_data_url(size=(4097, 4097))},
            'too many bytes': {'image': 'data:image/png;base64,' + b64encode(b'x' * (1024**2 + 1)).decode('ascii')},
        }
        with TestClient(app, **CLIENT) as client, \
             patch('app.modules.auth.dependencies.get_session', return_value='Owner'):
            for method, url in [('POST', PATTERNS), ('PUT', f'{PATTERNS}/{EXAMPLE_ID}')]:
                for case, image in invalid_images.items():
                    with self.subTest(method=method, case=case):
                        response = client.request(method, url, json=dict(name='Pattern', category='bullish', **image))
                        self.assertEqual(response.status_code, 422)
                        self.assertEqual(response.headers['Cache-Control'], 'no-store')
                        self.assertNotIn('base64,', response.text)

    def test_rejects_bad_categories_empty_names_and_non_plain_string_fields(self):
        valid = dict(name='Pattern', category='bullish', image=raster_data_url('JPEG'))
        invalid = [dict(category='neutral'), dict(name='  '), dict(name='x' * 121),
                   dict(setup=['Chart']), dict(confirmation='x' * 1001), dict(reference='x' * 301),
                   dict(invalidation='broken\x00text'), dict(reference='\ud800')]
        with TestClient(app, **CLIENT) as client, \
             patch('app.modules.auth.dependencies.get_session', return_value='Owner'):
            for fields in invalid:
                with self.subTest(field=next(iter(fields))):
                    response = client.post(PATTERNS, content=json.dumps(dict(valid, **fields)),
                                           headers={'Content-Type': 'application/json'})
                    self.assertEqual(response.status_code, 422)

    def test_rejects_an_oversized_json_body_before_parsing_it(self):
        with TestClient(app, **CLIENT) as client:
            response = client.post(PATTERNS, content=b'x' * (2 * 1024**2 + 1),
                                   headers={'Content-Type': 'application/json'})
            self.assertEqual(response.status_code, 413)


@unittest.skipUnless(os.getenv('MARKETDESK_TEST_TECHNICAL_ANALYSIS_DB') == '1', 'Disposable PostgreSQL only')
class TechnicalAnalysisIntegrationTests(unittest.TestCase):
    def test_signed_in_owner_can_create_list_replace_and_delete_patterns(self):
        self.assertEqual(get_engine().url.database, 'marketdesk_technical_analysis_test')
        # Adjust the PNG text chunk to exercise the exact decoded byte limit.
        def sized_png(padding):
            png_info = PngInfo()
            png_info.add_text('Description', 'x' * padding)
            return raster_data_url(pnginfo=png_info)

        empty_size = len(b64decode(sized_png(0).split(',')[1]))
        body = dict(name='Ascending Triangle', category='bullish', image=sized_png(1024**2 - empty_size))
        with TestClient(app, **CLIENT) as client:
            self.assertEqual(client.post('/api/v1/auth/unlock', json={'pin': '012345'}).status_code, 200)
            self.assertEqual(client.get(PATTERNS).json(), [])
            created = client.post(PATTERNS, json=body)
            self.assertEqual(created.status_code, 201)
            self.assertEqual(created.headers['Cache-Control'], 'no-store')
            item = created.json()
            self.assertIsInstance(item['id'], (int, str))
            url = f"{PATTERNS}/{item['id']}"
            self.addCleanup(self.remove_pattern, url)
            self.assertEqual(item, dict(body, id=item['id'], setup='', confirmation='', invalidation='', reference='', system_default=False))

            # Reopen the database connection and use a new client with the signed-in cookie.
            get_engine().dispose()
            with TestClient(app, **CLIENT, cookies=client.cookies) as another:
                self.assertEqual(another.get(PATTERNS).json(), [item])
                replacement = dict(body, image=raster_data_url('WEBP'), category='bearish', name='x' * 120,
                                   setup='s' * 1000, confirmation='c' * 1000, invalidation='i' * 1000,
                                   reference='r' * 300)
                updated = another.put(url, json=replacement)
                self.assertEqual(updated.status_code, 200, updated.text)
                expected = dict(replacement, id=item['id'], system_default=False)
                self.assertEqual(updated.json(), expected)
                self.assertEqual(another.get(PATTERNS).json(), [expected])
                jpeg = dict(body, image=raster_data_url('JPEG'))
                self.assertEqual(another.put(url, json=jpeg).json(), dict(item, image=jpeg['image']))
                deleted = another.delete(url)
                self.assertEqual((deleted.status_code, deleted.content), (204, b''))
                self.assertEqual(another.get(PATTERNS).json(), [])
                self.assertEqual(another.delete(url).status_code, 404)
                self.assertEqual(another.put(url, json=replacement).status_code, 404)

    def remove_pattern(self, url):
        with TestClient(app, **CLIENT) as client:
            client.post('/api/v1/auth/unlock', json={'pin': '012345'})
            self.assertIn(client.delete(url).status_code, (204, 404))
