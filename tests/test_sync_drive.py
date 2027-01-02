"""Sync, backup and restore with a Drive in memory. The other device uses the same rules and file as MarketMind."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import get_engine
from app.modules.sync import google, sealed, service
from app.modules.sync.merge import merge_records
from main import app
from test_sync import ALL, ID, PASSWORD, PICTURE, start_empty
from app.modules.sync import records

ORIGIN = 'http://localhost:5173'
HEADERS = {'Origin': ORIGIN, 'Sec-Fetch-Site': 'same-origin'}
URL = '/api/v1/sync'
RENT = f'expense/{ID}'


class FakeDrive:
    """All folders of one Drive."""

    def __init__(self):
        self.folders, self.count, self.fail = {}, 0, False

    def open(self, token, name):
        drive = self

        class Folder:
            def list(self):
                return [file for file, _ in reversed(drive.folders.get(name, []))]

            def download(self, file_id):
                return next(data for files in drive.folders.values() for file, data in files if file.id == file_id)

            def upload(self, file_name, data):
                if drive.fail:
                    raise google.DriveUnavailable
                drive.count += 1
                made = datetime(2027, 1, 2, tzinfo=UTC) + timedelta(seconds=drive.count)
                drive.folders.setdefault(name, []).append((google.DriveFile(f'id{drive.count}', file_name, made), data))

            def delete(self, file_id):
                drive.folders[name] = [item for item in drive.folders[name] if item[0].id != file_id]

        return Folder()

    def names(self, folder):
        return [file.name for file, _ in self.folders.get(folder, [])]


class Phone:
    """Another device, with its records in memory."""

    def __init__(self, drive, now=None, device='phone001'):
        self.folder, self.now, self.book, self.device = drive.open('', service.SYNC_FOLDER), now or {}, {}, device
        self.pictures, self.key = {}, None

    def sync(self, choices=None):
        others = []
        for name, file in service._newest_of_each(self.folder.list()).items():
            if name != self.device:
                data = self.folder.download(file.id)
                self.key = self.key or sealed.key_of(data, PASSWORD)
                files = sealed.unpack(sealed.decrypt(data, self.key))
                others.append({'device': name, 'records': json.loads(files['sync.json'])['records']})
        self.key = self.key or sealed.new_key(PASSWORD)
        result = merge_records({'device': self.device, 'book': self.book, 'now': self.now, 'others': others,
                                'choices': choices or {}})
        for key, value in result['changes'].items():
            if value is None:
                self.now.pop(key)
            else:
                self.now[key] = value
        self.book = result['book']
        body = {'format': 1, 'device': self.device, 'app': 'MarketMind', 'records': self.book}
        files = {'sync.json': json.dumps(body).encode(), **{f'images/{n}': p for n, p in self.pictures.items()}}
        self.folder.upload(f'MarketMind-Sync-{self.device}.marketmind', sealed.encrypt(sealed.pack(files), self.key))
        return result


@unittest.skipUnless(os.getenv('MARKETDESK_TEST_SYNC') == '1', 'Disposable PostgreSQL only')
class DriveTests(unittest.TestCase):
    def setUp(self):
        start_empty(self)
        with get_engine().begin() as db:
            db.execute(text("UPDATE settings.drive_sync SET state = '{}', token_ciphertext = NULL, key_ciphertext = NULL"))
        self.drive = FakeDrive()
        self.copies = Path(self.enterContext(TemporaryDirectory())) / 'copies'
        for target, value in ((service, {'drive': self.drive.open, 'safety_folder': lambda: self.copies}),
                              (google, {'access_token': lambda refresh: refresh, 'client': lambda: ('made-up-client', '')})):
            self.enterContext(patch.multiple(target, **value))
        self.enterContext(patch('app.modules.auth.dependencies.get_session', return_value='Owner'))
        self.web = self.enterContext(TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234), headers=HEADERS))

    def connect(self):
        service.connected('made-up-refresh-token')
        self.call('PUT', '/password', {'password': PASSWORD})

    def call(self, method, path, body=None, status=200):
        response = self.web.request(method, URL + path, json=body)
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        return response.json() if response.content else None

    def run_sync(self, status=200, **body):
        return self.call('POST', '/run', body, status)

    def confirm(self, **body):
        answer = self.run_sync(**body)
        self.assertTrue(answer['waiting'])
        return self.run_sync(confirm=answer['confirm'], **body)

    def now(self):
        with get_engine().connect() as db:
            return {key: value for key, value in records.read(db)[0].items() if not key.startswith('trade/')}

    def write(self, changes, pictures=None):
        with get_engine().begin() as db:
            records.write(db, changes, pictures or {})

    def trades(self):
        with get_engine().connect() as db:
            return {key for key in records.read(db)[0] if key.startswith('trade/')}

    def test_first_sync_waits_for_the_owner_and_then_both_sides_are_equal(self):
        self.write({'watch/AMD': {}, RENT: ALL[RENT]})
        phone = Phone(self.drive, {'watch/NVDA': {}, 'value/1': {'amount': '9', 'currency': 'USD'}})
        phone.sync()
        self.connect()
        before = self.now()
        answer = self.run_sync()
        self.assertEqual({change['key'] for change in answer['changes']}, {'watch/NVDA', 'value/1'})
        self.assertEqual(self.now(), before, 'Nothing is written before the yes')
        self.assertEqual(len(self.drive.names(service.SYNC_FOLDER)), 1)
        self.assertTrue(self.run_sync(confirm='something else')['waiting'])

        self.assertFalse(self.run_sync(confirm=answer['confirm'])['waiting'])
        phone.sync()
        self.assertEqual({k: v for k, v in phone.now.items() if not k.startswith('trade/')}, self.now())
        self.assertEqual(set(self.now()), {'watch/AMD', 'watch/NVDA', RENT, 'value/1'})

    def test_later_changes_and_deletes_go_both_ways(self):
        self.write({'watch/AMD': {}, RENT: ALL[RENT]})
        phone = Phone(self.drive)
        self.connect()
        self.run_sync()
        phone.sync()
        phone.now.pop('watch/AMD')
        phone.now[RENT] = dict(ALL[RENT], amount='20')
        phone.sync()
        self.confirm()
        self.assertEqual(self.now(), {RENT: dict(ALL[RENT], amount='20')})
        self.assertEqual(len(list(self.copies.iterdir())), 1, 'A copy was kept before the change')
        self.write({RENT: None})
        self.assertFalse(self.run_sync()['waiting'])
        phone.sync()
        self.assertNotIn(RENT, phone.now)

    def test_a_conflict_waits_for_an_answer(self):
        self.write({RENT: ALL[RENT]})
        phone = Phone(self.drive)
        self.connect()
        self.run_sync()
        phone.sync()
        phone.now[RENT] = dict(ALL[RENT], amount='20')
        phone.sync()
        self.write({RENT: dict(ALL[RENT], amount='30')})
        conflict = self.run_sync()['conflicts'][0]
        self.assertEqual((conflict['app'], conflict['mine']['amount'], conflict['theirs']['amount']), ('MarketMind', '30', '20'))
        self.assertEqual(self.now()[RENT]['amount'], '30')
        choice = {'take': 'theirs', 'mine': conflict['mine'], 'theirs': conflict['theirs']}
        self.confirm(choices={RENT: [choice]})
        self.assertEqual(self.now()[RENT]['amount'], '20')
        self.assertEqual(phone.sync()['conflicts'], [])

    def test_the_same_deposit_typed_twice(self):
        deposit = ALL[f'deposit/{ID}']
        other = 'deposit/11111111-1111-4111-8111-111111111111'
        self.write({f'deposit/{ID}': deposit})
        phone = Phone(self.drive, {other: deposit})
        phone.sync()
        self.connect()
        pair = self.run_sync()['duplicates'][0]
        self.assertEqual((pair['mine'], pair['theirs'], pair['value']), (f'deposit/{ID}', other, deposit))
        self.confirm(choices={pair['mine']: [{'take': 'same', 'with': pair['theirs']}]})
        phone.sync()
        self.assertEqual(self.now(), {other: deposit})
        self.assertEqual({k: v for k, v in phone.now.items() if not k.startswith('trade/')}, self.now())

    def test_pictures_go_both_ways(self):
        self.write({f'pattern/{ID}': ALL[f'pattern/{ID}']}, {records.picture_name(PICTURE): PICTURE})
        self.connect()
        self.run_sync()
        data = self.drive.folders[service.SYNC_FOLDER][0][1]
        files = sealed.unpack(sealed.decrypt(data, sealed.key_of(data, PASSWORD)))
        self.assertEqual(files[f'images/{records.picture_name(PICTURE)}'], PICTURE)
        phone = Phone(self.drive)
        phone.sync()
        other = 'pattern/11111111-1111-4111-8111-111111111111'
        phone.now[other], phone.pictures = ALL[f'pattern/{ID}'], {records.picture_name(PICTURE): PICTURE}
        phone.sync()
        self.confirm()
        self.assertEqual(self.now()[other], ALL[f'pattern/{ID}'])

    def test_the_drive_gets_only_own_changes_and_only_when_needed(self):
        phone = Phone(self.drive, {'watch/NVDA': {}})
        phone.sync()
        self.connect()
        self.confirm()
        names = self.drive.names(service.SYNC_FOLDER)
        self.assertEqual(len(names), 2)
        count = self.drive.count
        self.run_sync()
        self.assertEqual(self.drive.count, count, 'No upload without a change')
        self.write({'watch/AMD': {}})
        self.run_sync()
        self.assertEqual(sorted(self.drive.names(service.SYNC_FOLDER)), sorted(names))
        for _, data in self.drive.folders[service.SYNC_FOLDER]:
            self.assertTrue(data.startswith(b'MMND'))
            self.assertNotIn(b'NVDA', data)

    def test_a_failed_upload_is_tried_again(self):
        self.write({'watch/AMD': {}})
        self.connect()
        self.drive.fail = True
        self.assertEqual(self.run_sync(503)['detail']['code'], 'offline')
        self.drive.fail = False
        self.run_sync()
        self.assertEqual(len(self.drive.names(service.SYNC_FOLDER)), 1)

    def test_a_bad_file_or_record_changes_nothing(self):
        phone = Phone(self.drive, {'watch/NVDA': {}, RENT: dict(ALL[RENT], category='Something new')})
        phone.sync()
        self.connect()
        answer = self.run_sync()
        self.assertEqual(self.run_sync(503, confirm=answer['confirm'])['detail']['code'], 'database')
        self.assertEqual(self.now(), {})
        self.drive.folders[service.SYNC_FOLDER][0] = (self.drive.folders[service.SYNC_FOLDER][0][0], b'something else')
        self.assertEqual(self.run_sync(409)['detail']['code'], 'damaged')

    def test_password_must_open_the_files_of_the_other_device(self):
        phone = Phone(self.drive, {'watch/NVDA': {}})
        phone.sync()
        service.connected('made-up-refresh-token')
        for password, status, code in (('short', 422, 'weak_password'), ('another password', 409, 'password')):
            self.assertEqual(self.call('PUT', '/password', {'password': password}, status)['detail']['code'], code)
        self.assertEqual(self.run_sync(409)['detail']['code'], 'not_connected')
        self.call('PUT', '/password', {'password': PASSWORD})
        self.confirm()
        # The other device took a new password, so this one must be asked for it.
        phone.key = sealed.new_key('a newer password')
        phone.folder.upload('MarketMind-Sync-phone001.marketmind', sealed.encrypt(b'', phone.key))
        self.assertEqual(self.run_sync(409)['detail']['code'], 'password')
        self.call('PUT', '/password', {'password': 'a newer password'})

    def test_a_new_password_reaches_the_other_device(self):
        self.write({'watch/AMD': {}})
        phone = Phone(self.drive)
        self.connect()
        self.run_sync()
        phone.sync()
        self.call('PUT', '/password', {'password': 'a newer password', 'start_new': True})
        # The file of the phone still has the old password. The own file must get the new one all the same.
        self.assertEqual(self.run_sync(409)['detail']['code'], 'password')
        own = next(data for file, data in self.drive.folders[service.SYNC_FOLDER] if 'phone001' not in file.name)
        files = sealed.unpack(sealed.decrypt(own, sealed.key_of(own, 'a newer password')))
        self.assertIn('watch/AMD', json.loads(files['sync.json'])['records'])
        count = self.drive.count
        self.run_sync(409)
        self.assertEqual(self.drive.count, count, 'Only once')

        phone.key = sealed.key_of(own, 'a newer password')
        phone.now['watch/TSLA'] = {}
        phone.sync()
        self.confirm()
        self.assertIn('watch/TSLA', self.now())

    def test_the_copy_from_before_a_sync_can_be_restored(self):
        self.write({RENT: ALL[RENT]})
        phone = Phone(self.drive)
        self.connect()
        self.run_sync()
        phone.sync()
        phone.now.pop(RENT)
        phone.sync()
        self.confirm()
        self.assertEqual(self.now(), {})
        found = self.call('GET', '/backups')
        self.assertEqual([each['app'] for each in found], ['copy'])
        self.call('POST', '/restore', {'id': found[0]['id'], 'password': PASSWORD})
        self.assertEqual(self.now(), {RENT: ALL[RENT]})
        body = {'id': 'copy/../../.env', 'password': PASSWORD}
        self.assertEqual(self.call('POST', '/restore', body, 409)['detail']['code'], 'damaged')

    def test_backups_keep_the_newest_ten_and_restore(self):
        self.write(ALL, {records.picture_name(PICTURE): PICTURE})
        self.connect()
        self.run_sync()
        old = (google.DriveFile('other', 'MarketDesk-2020-01-01-000000-0ther123.marketmind', datetime(2020, 1, 1, tzinfo=UTC)), b'')
        self.drive.folders[service.BACKUP_FOLDER] = [old]
        self.assertTrue(self.call('POST', '/backups')['saved'])
        self.assertFalse(self.call('POST', '/backups?only_if_due=true')['saved'])
        for _ in range(11):
            self.call('POST', '/backups')
        self.assertEqual(len(self.drive.names(service.BACKUP_FOLDER)), service.KEPT + 1)
        found = self.call('GET', '/backups')
        self.assertEqual(found[0]['app'], 'MarketDesk')

        full, trades = self.now(), self.trades()
        phone = Phone(self.drive)
        phone.sync()
        self.write({key: None for key in full} | {'watch/AMD': {}})
        body = {'id': found[0]['id'], 'password': 'another password'}
        self.assertEqual(self.call('POST', '/restore', body, 409)['detail']['code'], 'password')
        self.call('POST', '/restore', {**body, 'password': PASSWORD})
        self.assertEqual(self.now(), full)
        self.assertEqual(self.trades(), trades)

        # A restore never deletes something on the other device.
        phone.now['watch/TSLA'] = {}
        phone.sync()
        self.confirm()
        phone.sync()
        self.assertIn('watch/TSLA', self.now())
        self.assertEqual({k for k in phone.now if not k.startswith('trade/')}, set(self.now()))
        own = [name for name in self.drive.names(service.SYNC_FOLDER) if 'phone001' not in name]
        self.assertEqual(len(own), 1, 'The file with the old ID is gone')

    def test_disconnect_forgets_the_secrets(self):
        self.write({'watch/AMD': {}})
        self.connect()
        self.run_sync()
        self.call('DELETE', '/connect', status=204)
        status = self.call('GET', '')
        self.assertEqual((status['connected'], status['has_password']), (False, False))
        self.assertEqual(len(self.drive.names(service.SYNC_FOLDER)), 1)

    def test_secrets_are_encrypted_in_the_database(self):
        self.connect()
        with get_engine().connect() as db:
            token, key, state = service._row(db)
        self.assertNotIn(b'made-up-refresh-token', bytes(token))
        self.assertNotIn(service._key(key).key, bytes(key))
        self.assertNotIn('token', json.dumps(state))


class SignInTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(google, 'client', lambda: ('made-up-client', 'made-up-secret')))
        self.sent = []
        self.answer = {'refresh_token': 'made-up-refresh', 'scope': google.SCOPE}

        def send(method, url, headers, body=None, limit=0):
            self.sent.append((url, parse_qs(body.decode())))
            return json.dumps(self.answer).encode(), {}

        self.enterContext(patch.object(google, '_send', send))

    def test_sign_in_works_once_and_only_with_its_own_state(self):
        sign_in = google.SignIn()
        with self.assertRaises(google.NeedsSignIn):
            sign_in.finish('', 'code')
        asked = parse_qs(urlparse(sign_in.start('http://127.0.0.1:5173/api/v1/sync/google')).query)
        self.assertEqual(asked['scope'], ['https://www.googleapis.com/auth/drive.file'])
        self.assertEqual(asked['code_challenge_method'], ['S256'])
        with self.assertRaises(google.NeedsSignIn):
            sign_in.finish('another state', 'code')
        self.assertEqual(sign_in.finish(asked['state'][0], 'code'), 'made-up-refresh')
        self.assertEqual(self.sent[0][0], google.TOKEN)
        self.assertNotIn(self.sent[0][1]['code_verifier'][0], str(asked))
        with self.assertRaises(google.NeedsSignIn):
            sign_in.finish(asked['state'][0], 'code')

    def test_sign_in_without_the_drive_permission_does_not_count(self):
        sign_in = google.SignIn()
        state = parse_qs(urlparse(sign_in.start('http://127.0.0.1:1/')).query)['state'][0]
        self.answer = {**self.answer, 'scope': 'openid'}
        with self.assertRaises(google.NoFolderAccess):
            sign_in.finish(state, 'code')

    def test_routes_need_a_local_browser_and_a_session(self):
        with TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234)) as web:
            for method, path in (('GET', ''), ('POST', '/connect'), ('DELETE', '/connect'), ('PUT', '/password'),
                                 ('POST', '/run'), ('POST', '/backups'), ('GET', '/backups'), ('POST', '/restore')):
                with self.subTest(method=method, path=path):
                    self.assertEqual(web.request(method, URL + path).status_code, 403)
                    self.assertEqual(web.request(method, URL + path, headers=HEADERS).status_code, 401)
            page = web.get(f'{URL}/google', params={'state': '<script>', 'code': 'x'})
            self.assertIn('was not connected', page.text)
            self.assertNotIn('<script>', page.text)
        with TestClient(app, base_url='http://example.test', client=('127.0.0.1', 1)) as web:
            self.assertEqual(web.get(f'{URL}/google').status_code, 403)


class FolderTests(unittest.TestCase):
    """What goes to Google, and that only a file inside the folder counts."""

    def setUp(self):
        self.calls, self.parents = [], ['folder1']

        def send(method, url, headers, body=None, limit=0):
            self.calls.append((method, url, headers, body))
            if 'uploadType' in url:
                return b'', {'Location': google.API + 'upload/1'}
            if method == 'PUT':
                return json.dumps({'id': 'f', 'parents': self.parents}).encode(), {}
            return json.dumps({'files': [{'id': 'folder1', 'name': 'n', 'createdTime': '2027-01-01T00:00:00Z'}]}).encode(), {}

        self.enterContext(patch.object(google, '_send', send))
        self.folder = google.DriveFolder('made-up-token', 'MarketMind Sync')

    def test_upload_goes_into_the_folder(self):
        self.folder.upload('a.marketmind', b'data')
        self.assertEqual(json.loads(self.calls[1][3]), {'name': 'a.marketmind', 'parents': ['folder1']})
        self.assertNotIn('Authorization', self.calls[2][2])
        self.parents = ['somewhere else']
        with self.assertRaises(google.DriveUnavailable):
            self.folder.upload('a.marketmind', b'data')


if __name__ == '__main__':
    unittest.main()
