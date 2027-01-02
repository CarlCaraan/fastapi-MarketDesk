import json
import os
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import unittest
from uuid import NAMESPACE_URL, uuid5

from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_engine
from app.modules.sync import records, sealed
from app.modules.sync.merge import merge_records

FIXTURES = Path(__file__).parent / 'fixtures'
PASSWORD = 'correct horse é'
ID = 'b6dd0c9e-17e0-41d3-9477-04de92c3c278'
DEFAULT = uuid5(NAMESPACE_URL, 'marketdesk:10-technical-patterns:pattern-01')


def picture(color='red'):
    with BytesIO() as output:
        Image.new('RGB', (2, 2), color).save(output, 'PNG')
        return output.getvalue()


PICTURE = picture()
ALL = {
    'trade/GT-1': {'symbol': 'AAPL', 'side': 'buy', 'trade_date': '2026-12-01', 'currency': 'USD', 'quantity': '0.5',
                   'price': '200', 'fees': '0.1', 'gross': '-100', 'net': '-100.1'},
    f'deposit/{ID}': {'date': '2026-12-01', 'amount_php': '1000', 'usd_php': '57.125', 'fx_date': '2026-12-01',
                      'amount_usd': '17.51'},
    f'withdrawal/{ID}': {'date': '2026-12-02', 'amount_usd': '5', 'applied_rate': None},
    'value/1': {'amount': '150.5', 'currency': 'USD'},
    'target/1': {'amount': '5000', 'currency': 'PHP'},
    f'expense/{ID}': {'start_date': '2026-12-03', 'description': 'Made-up rent', 'amount': '12.5', 'category': 'Rent',
                      'repeat': 'monthly', 'end_date': None},
    'watch/NVDA': {},
    f'pattern/{ID}': {'name': 'Mine', 'category': 'bullish', 'image': sha256(PICTURE).hexdigest(), 'setup': 'a',
                      'confirmation': '', 'invalidation': '', 'reference': ''},
    'news/https://example.test/1': {'title': 'T', 'source': 'S', 'published_at': '2026-12-01T10:00:00Z', 'summary': '',
                                    'saved_at': '2026-12-02T10:00:00.123Z'},
    'emailer/1': {'to': 'someone@example.test', 'cc': [], 'schedules': ['08:00'], 'alerts': True, 'facebookPages': []},
}


class MergeTests(unittest.TestCase):
    def test_shared_cases(self):
        for case in json.loads((FIXTURES / 'sync-cases.json').read_text('utf8')):
            result = merge_records(case['input'])
            for part, expected in case['expect'].items():
                with self.subTest(case=case['name'], part=part):
                    self.assertEqual(result[part], expected)

    def test_wrong_input_is_refused(self):
        right = {'device': 'a', 'book': {}, 'now': {}, 'others': [], 'choices': {}}
        for wrong in ({'device': ''}, {'now': {'expense/1': 1}}, {'now': {'other/1': {}}}, {'now': {'expense/': {}}},
                      {'others': [{'device': 'b', 'records': {'watch/A': {'value': {}, 'versions': {'b': 'x'}}}}]}):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                merge_records({**right, **wrong})


class SealedTests(unittest.TestCase):
    def test_a_file_from_marketmind_opens(self):
        file = (FIXTURES / 'sync-from-phone.marketmind').read_bytes()
        key = sealed.key_of(file, PASSWORD)
        self.assertEqual(sealed.decrypt(file, key), b'made-up records')
        self.assertEqual(sealed.decrypt(sealed.encrypt(b'more', key), key), b'more')
        self.assertNotIn(key.key.hex(), repr(key))

    def test_wrong_password_and_files(self):
        key = sealed.new_key(PASSWORD)
        file = sealed.encrypt(b'made-up records', key)
        for wrong in ('correct horse e', ''):
            with self.assertRaises(sealed.WrongPassword):
                sealed.key_of(file, wrong)
        with self.assertRaises(sealed.WrongPassword):
            sealed.decrypt(file[:-1] + bytes([file[-1] ^ 1]), key)
        with self.assertRaises(sealed.WrongPassword):
            sealed.decrypt(file, sealed.new_key(PASSWORD))
        with self.assertRaises(sealed.NeedsNewerApp):
            sealed.decrypt(file[:4] + b'\x02' + file[5:], key)
        for other in (b'', b'MMND', b'%PDF' + bytes(100), file[:60]):
            with self.assertRaises(sealed.NotAFile):
                sealed.decrypt(other, key)
        with self.assertRaises(sealed.NotAFile):
            sealed.unpack(b'not a zip')


def start_empty(test):
    test.assertEqual(get_engine().url.database, 'marketdesk_test', 'Refusing non-test database')
    # The app cannot delete trades, so the test leaves them.
    with get_engine().begin() as db:
        for name in ('portfolio.deposits', 'portfolio.withdrawals', 'portfolio.target', 'portfolio.expenses',
                     'technical_analysis.patterns', 'settings.saved_news'):
            db.execute(text(f'DELETE FROM {name}'))
        db.execute(text("INSERT INTO public.market_emailer_settings VALUES (1, '{}') "
                        "ON CONFLICT (id) DO UPDATE SET settings = EXCLUDED.settings"))
        db.execute(text('UPDATE portfolio.gotrade_account_value SET amount = NULL, currency = NULL'))


@unittest.skipUnless(os.getenv('MARKETDESK_TEST_SYNC') == '1', 'Disposable PostgreSQL only')
class RecordTests(unittest.TestCase):
    def setUp(self):
        start_empty(self)

    def read(self):
        with get_engine().connect() as db:
            return records.read(db)

    def write(self, changes, pictures=None):
        with get_engine().begin() as db:
            records.write(db, changes, pictures or {})

    def test_every_record_goes_in_and_comes_out_the_same(self):
        self.write(ALL, {sha256(PICTURE).hexdigest(): PICTURE})
        found, pictures = self.read()
        self.assertEqual(found, ALL)
        self.assertEqual(list(pictures.values()), [PICTURE])

    def test_changes_and_deletes(self):
        self.write(ALL, {sha256(PICTURE).hexdigest(): PICTURE})
        rent = dict(ALL[f'expense/{ID}'], amount='13', end_date='2027-01-31')
        self.write({key: None for key in ALL if not key.startswith('trade/')} | {f'expense/{ID}': rent})
        self.assertEqual(self.read()[0], {'trade/GT-1': ALL['trade/GT-1'], f'expense/{ID}': rent})

    def test_default_patterns_stay_out(self):
        with get_engine().begin() as db:
            db.execute(text('INSERT INTO technical_analysis.patterns (id, name, category, image) VALUES (:id, :n, :c, :i)'),
                       {'id': DEFAULT, 'n': 'Default', 'c': 'bullish',
                        'i': 'data:image/png;base64,' + b64encode(PICTURE).decode()})
        self.assertFalse([key for key in self.read()[0] if key.startswith('pattern/')])
        with self.assertRaises(records.WrongRecord):
            self.write({f'pattern/{DEFAULT}': None})

    def test_one_wrong_record_changes_nothing(self):
        rent, pattern = ALL[f'expense/{ID}'], ALL[f'pattern/{ID}']
        for key, wrong in {
            'expense/not-an-id': rent,
            f'expense/{ID}': dict(rent, amount='NaN'),
            f'expense/{DEFAULT}': dict(rent, amount='-1'),
            f'deposit/{ID}': {'date': '2026-12-01'},
            f'pattern/{ID}': pattern,  # without its picture
            'news/javascript:alert(1)': ALL['news/https://example.test/1'],
            'trade/GT-1': None,
        }.items():
            with self.subTest(key=key), self.assertRaises((records.WrongRecord, SQLAlchemyError)):
                self.write({'watch/AMD': {}, 'target/1': ALL['target/1'], key: wrong})
            self.assertNotIn('target/1', self.read()[0])


if __name__ == '__main__':
    unittest.main()
