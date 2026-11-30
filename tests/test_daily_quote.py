import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from main import app


class DailyQuoteTests(unittest.TestCase):
    def test_extracts_only_text_and_author_from_zenquotes(self):
        from app.modules.quotes.service import parse_quote
        payload = [{'q': 'Keep going.', 'a': 'Example Author', 'h': '<b>Ignore</b>'}]
        self.assertEqual(parse_quote('motivation', payload), {'text': 'Keep going.', 'source': 'Example Author'})
        with self.assertRaises(ValueError):
            parse_quote('motivation', [{'q': '', 'a': 'Unknown'}])

    def test_builds_bible_reference_from_structured_response(self):
        from app.modules.quotes.service import parse_quote
        payload = {'translation': {'identifier': 'kjv'}, 'random_verse': {
            'book': 'Psalms', 'chapter': 23, 'verse': 1, 'text': 'The LORD is\nmy shepherd.'}}
        self.assertEqual(parse_quote('bible', payload), {'text': 'The LORD is my shepherd.', 'source': 'Psalms 23:1 · KJV'})
        with self.assertRaises(ValueError):
            parse_quote('bible', {'random_verse': {'book': 'Psalms'}})

    def test_unavailable_provider_returns_a_generic_error(self):
        headers = {'Sec-Fetch-Site': 'same-origin'}
        with TestClient(app, base_url='http://localhost:5173', client=('127.0.0.1', 2468)) as client:
            endpoint = '/api/v1/daily-quote/motivation'
            self.assertEqual(client.get(endpoint, headers=headers).status_code, 401)
            with patch('app.modules.auth.dependencies.get_session', return_value=True):
                with patch('app.modules.quotes.router.get_daily_quote', side_effect=OSError('provider detail')):
                    response = client.get(endpoint, headers=headers)
                self.assertEqual(response.status_code, 503)
                self.assertNotIn('provider detail', response.text)
