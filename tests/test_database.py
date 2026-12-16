import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from database import get_engine
from main import app


class DatabaseHealthTests(unittest.TestCase):
    def setUp(self):
        self.reset_engine()
        self.addCleanup(self.reset_engine)

    def reset_engine(self):
        if get_engine.cache_info().currsize:
            get_engine().dispose()
            get_engine.cache_clear()

    def test_missing_password_returns_503_without_affecting_api_health(self):
        with patch.dict(os.environ, {"DB_PASSWORD": ""}), TestClient(app) as client:
            response = client.get("/health/db")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json(), {"detail": "Database unavailable"})
            self.assertEqual(client.get("/health").status_code, 200)

    @unittest.skipUnless(os.getenv("MARKETDESK_TEST_DB") == "1", "Requires configured PostgreSQL")
    def test_configured_database_responds_to_query(self):
        with TestClient(app) as client:
            response = client.get("/health/db")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"status": "ok", "database": "connected"})


if __name__ == "__main__":
    unittest.main()
