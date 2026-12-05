import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from main import app


class WatchlistTests(unittest.TestCase):
    def test_watchlist_is_documented_as_its_own_feature(self):
        paths = app.openapi()['paths']
        self.assertEqual(paths['/api/v1/market-emailer/watchlist']['get']['tags'], ['watchlist'])
        self.assertEqual(paths['/api/v1/market-emailer/settings']['get']['tags'], ['market-emailer'])

    def test_watchlist_requires_session_and_validates_symbols(self):
        origin = 'http://localhost:5173'
        route = '/api/v1/market-emailer/watchlist'
        with TestClient(app, base_url=origin, client=('127.0.0.1', 1234),
                        headers={'Origin': origin, 'Sec-Fetch-Site': 'same-origin'}) as client:
            self.assertEqual(client.get(route).status_code, 401)
            self.assertEqual(client.put(route, json={'symbols': []}).status_code, 401)
            with patch('app.modules.auth.dependencies.get_session', return_value='Owner'), \
                 patch('app.modules.watchlist.service.save_watchlist', side_effect=lambda symbols: symbols) as save:
                self.assertEqual(client.put(route, json={'symbols': ['bad/ticker']}).status_code, 422)
                self.assertEqual(client.put(route, json={'symbols': ['NVDA', 'SNDK', 'AAPL', 'AMD', 'ANT', 'MSFT']}).status_code, 422)
                save.assert_not_called()
                response = client.put(route, json={'symbols': [' nvda ', 'SNDK', 'AAPL', 'AMD', 'ANT', 'NVDA']})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {'symbols': ['AAPL', 'AMD', 'ANT', 'NVDA', 'SNDK']})
                save.assert_called_once_with(['AAPL', 'AMD', 'ANT', 'NVDA', 'SNDK'])
            with patch('app.modules.auth.dependencies.get_session', return_value='Owner'), \
                 patch('app.modules.watchlist.service.load_watchlist', return_value=['AAPL', 'AMD', 'NVDA', 'SNDK']):
                self.assertEqual(client.get(route).json(), {'symbols': ['AAPL', 'AMD', 'NVDA', 'SNDK']})
