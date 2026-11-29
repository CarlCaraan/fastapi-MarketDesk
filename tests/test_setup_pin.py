import importlib.util
import os
import unittest

from sqlalchemy import text

from database import get_engine


class PinSetupTests(unittest.TestCase):
    def test_hash_requires_six_ascii_digits_and_preserves_leading_zero(self):
        self.assertIsNotNone(importlib.util.find_spec('setup_pin'), 'Local PIN setup module is missing')
        from argon2 import PasswordHasher
        from setup_pin import hash_pin

        for invalid in ('12345', '1234567', '１２３４５６', '12a456', ' 12345'):
            with self.subTest(pin=invalid), self.assertRaises(ValueError):
                hash_pin(invalid)
        stored = hash_pin('012345')
        self.assertTrue(stored.startswith('$argon2id$'))
        self.assertTrue(PasswordHasher().verify(stored, '012345'))
        self.assertNotEqual(stored, hash_pin('012345'))

    @unittest.skipUnless(os.getenv('MARKETDESK_TEST_PIN_DB') == '1', 'Requires disposable PostgreSQL')
    def test_bootstrap_stores_hash_and_refuses_to_replace_existing_pin(self):
        from argon2 import PasswordHasher
        from setup_pin import hash_pin, create_owner

        engine = get_engine()
        self.assertEqual(engine.url.database, 'marketdesk_test', 'Refusing to modify a non-test database')
        self.addCleanup(engine.dispose)
        self.assertTrue(create_owner(engine, hash_pin('012345')))
        self.assertFalse(create_owner(engine, hash_pin('987654')))
        with engine.connect() as connection:
            row = connection.execute(text('SELECT id, display_name, pin_hash FROM public.users')).one()
        self.assertEqual((row.id, row.display_name), (1, 'Carl'))
        self.assertTrue(PasswordHasher().verify(row.pin_hash, '012345'))
