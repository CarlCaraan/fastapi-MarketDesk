"""Sync, backup and restore through the owner's Google Drive.

Every change here goes in one transaction with what this PC knows about the other devices, or not at all.
"""
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
from threading import Lock
from uuid import uuid4

from dotenv import dotenv_values
from sqlalchemy import text

from app.core import database, dpapi
from . import backup, google, records, sealed
from .merge import merge_records

FORMAT = 1
# A test uses `MarketMind Dev Sync`, as MarketMind Dev does.
_SETTINGS = {**dotenv_values(database.ENV_FILE, interpolate=False), **os.environ}
SYNC_FOLDER = _SETTINGS.get('MARKETDESK_SYNC_FOLDER') or 'MarketMind Sync'
BACKUP_FOLDER = 'MarketDesk Backups'
PHONE_FOLDER = 'MarketMind Backups'
ENDING = '.marketmind'
COPY = 'copy/'
COPY_TIME = 'before-%Y%m%dT%H%M%S%f'
SYNC_START = 'MarketMind-Sync-'
KEPT = 10
# As in MarketMind.
MIN_PASSWORD = 10
BETWEEN_BACKUPS = timedelta(days=1)
_TOKEN_CONTEXT = b'MarketDesk:Google:refresh-token:v1'
_KEY_CONTEXT = b'MarketDesk:Google:sync-key:v1'

# One sync, backup or restore at a time.
_busy = Lock()
sign_in = google.SignIn()


class NotConnected(Exception):
    """Google Drive is not connected, or there is no password yet."""


class WeakPassword(Exception):
    pass


class Busy(Exception):
    pass


class _Working:
    def __enter__(self):
        if not _busy.acquire(blocking=False):
            raise Busy

    def __exit__(self, *_):
        _busy.release()


def safety_folder() -> Path:
    return database.ENV_FILE.with_name('local_backups')


def drive(token: str, folder: str) -> google.DriveFolder:
    return google.DriveFolder(token, folder)


def _row(db):
    return db.execute(text('SELECT token_ciphertext, key_ciphertext, state FROM settings.drive_sync WHERE id = 1')).one()


def _save(db, **fields):
    db.execute(text(f'UPDATE settings.drive_sync SET {", ".join(f"{name} = :{name}" for name in fields)} WHERE id = 1'), fields)


def _save_state(db, state, **changes):
    state.update(changes)
    db.execute(text('UPDATE settings.drive_sync SET state = CAST(:state AS jsonb) WHERE id = 1'), {'state': json.dumps(state)})


def _key(blob) -> sealed.Key | None:
    if blob is None:
        return None
    data = dpapi.decrypt(bytes(blob), _KEY_CONTEXT)
    return sealed.Key(salt=data[:sealed.SALT], key=data[sealed.SALT:])


def _open() -> tuple[str, sealed.Key]:
    """An access token and the key."""
    with database.get_engine().connect() as db:
        token, key, _ = _row(db)
    if token is None or key is None:
        raise NotConnected
    return _access(token), _key(key)


def _access(token) -> str:
    return google.access_token(dpapi.decrypt(bytes(token), _TOKEN_CONTEXT).decode('ascii'))


def status() -> dict:
    with database.get_engine().connect() as db:
        token, key, state = _row(db)
    return {'available': google.client() is not None, 'connected': token is not None, 'has_password': key is not None,
            'synced_at': state.get('synced_at'), 'backed_up_at': state.get('backed_up_at')}


def connected(refresh: str) -> None:
    with database.get_engine().begin() as db:
        _save(db, token_ciphertext=dpapi.encrypt(refresh.encode('ascii'), _TOKEN_CONTEXT))


def disconnect() -> None:
    """The files stay in the Drive. Connecting again starts with the questions of a first sync."""
    with _Working(), database.get_engine().begin() as db:
        _save(db, token_ciphertext=None, key_ciphertext=None)
        _start_again(db)


def _start_again(db) -> None:
    """Forget what the other devices know, and take a new ID. The next sync is then a first sync."""
    state = _row(db).state
    retired = state.get('retired', []) + [state[name] for name in ('device',) if name in state]
    kept = {name: state[name] for name in ('installation', 'backed_up_at', 'backup_mark') if name in state}
    _save_state(db, kept, retired=retired)


def set_password(password: str, start_new: bool = False) -> None:
    """Take the key that the other devices already use. With [start_new], make another one."""
    if len(password) < MIN_PASSWORD or len(set(password)) == 1:
        raise WeakPassword
    with _Working():
        with database.get_engine().connect() as db:
            token, _, state = _row(db)
        if token is None:
            raise NotConnected
        folder = drive(_access(token), SYNC_FOLDER)
        keys = []
        for device, file in ({} if start_new else _newest_of_each(folder.list())).items():
            try:
                keys.append(sealed.key_of(folder.download(file.id), password))
            except sealed.WrongPassword:
                # The own file may still have an older password.
                if device not in [state.get('device'), *state.get('retired', [])]:
                    raise
        # Devices that began apart each have their own salt. All take the smallest, so they end up the same.
        key = min(keys, key=lambda each: each.salt) if keys else sealed.new_key(password)
        with database.get_engine().begin() as db:
            _save(db, key_ciphertext=dpapi.encrypt(key.salt + key.key, _KEY_CONTEXT))
            state = _row(db).state
            _save_state(db, state, uploaded=None)


def _newest_of_each(files: list[google.DriveFile]) -> dict[str, google.DriveFile]:
    newest = {}
    for file in sorted(files, key=lambda each: each.made, reverse=True):
        if file.name.startswith(SYNC_START) and file.name.endswith(ENDING):
            newest.setdefault(file.name[len(SYNC_START):-len(ENDING)], file)
    return newest


def _read_sync_file(file: bytes, key: sealed.Key, device: str) -> tuple[dict, dict[str, bytes]]:
    files = sealed.unpack(sealed.decrypt(file, key))
    try:
        found = json.loads(files['sync.json'])
        if found['format'] > FORMAT:
            raise sealed.NeedsNewerApp
        if found['device'] != device:
            raise sealed.NotAFile
        pictures = {name.removeprefix('images/'): data for name, data in files.items() if name.startswith('images/')}
        return {'device': device, 'app': str(found['app']), 'records': found['records']}, pictures
    except (KeyError, TypeError, ValueError):
        raise sealed.NotAFile from None


def sync(choices: dict | None = None, confirm: str | None = None) -> dict:
    """Take the changes of the other devices, then share the ones from here.

    If the owner must see the changes first, nothing is written. The next call repeats `confirm` of that answer.
    """
    with _Working():
        token, key = _open()
        folder = drive(token, SYNC_FOLDER)
        files = folder.list()
        with database.get_engine().connect() as db:
            state = _row(db).state
        device, retired = state.get('device') or uuid4().hex[:8], state.get('retired', [])
        others, pictures = [], {}
        try:
            for name, file in sorted(_newest_of_each(files).items()):
                if name != device and name not in retired:
                    other, theirs = _read_sync_file(folder.download(file.id), key, name)
                    others.append(other)
                    pictures.update(theirs)
        except sealed.WrongPassword:
            # After a new password here, the other device needs a file with it. Without one, both would wait forever.
            if state.get('book'):
                with database.get_engine().connect() as db:
                    _share(folder, files, key, device, state['book'], records.read(db)[1], retired)
            raise

        # A record that somebody changes meanwhile makes this transaction fail, so nothing is lost.
        with database.get_engine().connect().execution_options(isolation_level='REPEATABLE READ') as db, db.begin():
            state = _row(db).state
            now, own_pictures = records.read(db)
            result = merge_records({'device': device, 'book': state.get('book', {}), 'now': now,
                                    'others': [{'device': o['device'], 'records': o['records']} for o in others],
                                    'choices': choices or {}})
            answer = _answer(result, now, {o['device']: o['app'] for o in others})
            if result['ask'] and confirm != answer['confirm']:
                return answer
            if any(path in now for path in result['changes']):
                _keep_copy(db, key)
            records.write(db, result['changes'], pictures)
            _save_state(db, state, device=device, book=result['book'])
        answer['waiting'] = False

        _share(folder, files, key, device, result['book'], {**pictures, **own_pictures}, retired)
        return answer


def _share(folder, files, key, device, book, pictures, retired):
    """Upload the book if the Drive does not have it yet, then delete the older files of this PC only."""
    needed = {record['value']['image'] for path, record in book.items()
              if path.startswith('pattern/') and record['value'] is not None}
    body = json.dumps({'format': FORMAT, 'device': device, 'app': 'MarketDesk', 'records': book}, sort_keys=True)
    mark = sha256(key.salt + body.encode()).hexdigest()
    own = [file for file in files if file.name == f'{SYNC_START}{device}{ENDING}']
    with database.get_engine().connect() as db:
        uploaded = _row(db).state.get('uploaded')
    if not own or uploaded != mark:
        plain = sealed.pack({'sync.json': body.encode(), **{f'images/{name}': pictures[name] for name in needed & pictures.keys()}})
        folder.upload(f'{SYNC_START}{device}{ENDING}', sealed.encrypt(plain, key))
        for file in own:
            folder.delete(file.id)
    for file in files:
        if file.name in [f'{SYNC_START}{name}{ENDING}' for name in retired]:
            folder.delete(file.id)
    with database.get_engine().begin() as db:
        _save_state(db, _row(db).state, uploaded=mark, synced_at=_now(), retired=[])


def _answer(result, now, apps) -> dict:
    changes = [{'key': key, 'before': now.get(key), 'after': value} for key, value in result['changes'].items()]
    shown = json.dumps(changes, sort_keys=True).encode()
    book = result['book']
    return {
        # True while the changes wait for the owner. Nothing was written then.
        'waiting': result['ask'], 'confirm': sha256(shown).hexdigest(), 'changes': changes,
        'conflicts': [{**each, 'app': apps[each['device']]} for each in result['conflicts']],
        'duplicates': [{**each, 'app': apps[each['device']], 'value': book[each['mine']]['value']}
                       for each in result['duplicates']],
        'differing_trades': result['differing_trades'],
    }


def _keep_copy(db, key) -> None:
    """An encrypted copy of all records before a change or a restore. The newest 10 stay on this PC."""
    folder = safety_folder()
    folder.mkdir(exist_ok=True)
    name = datetime.now(UTC).strftime(COPY_TIME) + ENDING
    (folder / name).write_bytes(sealed.encrypt(sealed.pack(backup.make(db)), key))
    for old in sorted(folder.glob(f'before-*{ENDING}'))[:-KEPT]:
        with suppress(OSError):
            old.unlink()


def back_up(only_if_due: bool = False) -> bool:
    """Upload a backup, and keep the newest 10 of this PC. False if none was due."""
    with _Working():
        token, key = _open()
        with database.get_engine().connect() as db:
            state = _row(db).state
            found, _ = records.read(db)
            mark = sha256(key.salt + json.dumps(found, sort_keys=True).encode()).hexdigest()
            if only_if_due and not _is_due(state, mark):
                return False
            plain = sealed.pack(backup.make(db))
        folder = drive(token, BACKUP_FOLDER)
        installation = state.get('installation') or uuid4().hex[:8]
        name = f'MarketDesk-{datetime.now():%Y-%m-%d-%H%M%S}-{installation}{ENDING}'
        folder.upload(name, sealed.encrypt(plain, key))
        with database.get_engine().begin() as db:
            _save_state(db, _row(db).state, installation=installation, backed_up_at=_now(), backup_mark=mark)
        # Never those of another installation.
        for old in [file for file in folder.list() if file.name.endswith(f'-{installation}{ENDING}')][KEPT:]:
            folder.delete(old.id)
        return True


def _is_due(state, mark) -> bool:
    last = state.get('backed_up_at')
    return last is None or (state.get('backup_mark') != mark
                            and abs(datetime.now(UTC) - datetime.fromisoformat(last)) > BETWEEN_BACKUPS)


def list_backups() -> list[dict]:
    """Backups of both apps in the Drive, and the copies on this PC from before a change. The newest first."""
    token, _ = _open()
    found = [(file, app) for app, name in (('MarketDesk', BACKUP_FOLDER), ('MarketMind', PHONE_FOLDER))
             for file in drive(token, name).list()]
    listed = [{'id': file.id, 'app': app, 'made': file.made} for file, app in found]
    for file in safety_folder().glob(f'before-*{ENDING}'):
        with suppress(ValueError):
            made = datetime.strptime(file.name.removesuffix(ENDING), COPY_TIME).replace(tzinfo=UTC)
            listed.append({'id': COPY + file.name, 'app': 'copy', 'made': made})
    return sorted(listed, key=lambda each: each['made'], reverse=True)


def _read_copy(name: str) -> bytes:
    # Only a file of that folder, whatever the request says.
    file = next((file for file in safety_folder().glob(f'before-*{ENDING}') if file.name == name), None)
    if file is None:
        raise sealed.NotAFile
    return file.read_bytes()


def restore(file_id: str, password: str) -> None:
    """Replace the records with a backup. Trades are only added.

    This PC then gets a new ID, so the next sync asks instead of deleting what the backup does not have.
    """
    with _Working():
        token, key = _open()
        copy = file_id.startswith(COPY)
        file = _read_copy(file_id.removeprefix(COPY)) if copy else drive(token, BACKUP_FOLDER).download(file_id)
        saved, pictures = backup.read(sealed.unpack(sealed.decrypt(file, sealed.key_of(file, password))))
        with database.get_engine().connect().execution_options(isolation_level='REPEATABLE READ') as db, db.begin():
            now, _ = records.read(db)
            _keep_copy(db, key)
            changes = {path: saved.get(path) for path in now.keys() | saved.keys() if now.get(path) != saved.get(path)}
            changes = {path: value for path, value in changes.items()
                       if not path.startswith('trade/') or path not in now}
            records.write(db, changes, pictures)
            _start_again(db)


def _now() -> str:
    return records.time_text(datetime.now(UTC))
