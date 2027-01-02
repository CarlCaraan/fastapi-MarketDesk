"""Google sign-in for this PC, and one folder in the owner's own Google Drive.

The only permission is drive.file: Google shows the files that MarketDesk and MarketMind made, and nothing else.
"""
from base64 import urlsafe_b64encode
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from http.client import HTTPException
import json
import os
import secrets
import ssl
from threading import Lock
from time import monotonic
from urllib import request
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode

from dotenv import dotenv_values

from app.core import database

SCOPE = 'https://www.googleapis.com/auth/drive.file'
SIGN_IN = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN = 'https://oauth2.googleapis.com/token'
API = 'https://www.googleapis.com/'
FOLDER = 'application/vnd.google-apps.folder'
MAX_ANSWER = 1_000_000
MAX_FILE = 100 * 1024**2
SIGN_IN_SECONDS = 600


class DriveUnavailable(Exception):
    """No internet, or Google did not answer as expected."""


class NeedsSignIn(Exception):
    """Google needs the owner to sign in again."""


class NoFolderAccess(Exception):
    """The owner did not allow the Drive permission."""


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward the token.
        raise HTTPError(req.full_url, code, msg, headers, fp)


def _send(method, url, headers, body=None, limit=MAX_ANSWER):
    opener = request.build_opener(_NoRedirect(), request.HTTPSHandler(context=ssl.create_default_context()))
    try:
        with opener.open(request.Request(url, data=body, headers=headers, method=method), timeout=60) as response:
            data = response.read(limit + 1)
            if len(data) > limit:
                raise DriveUnavailable
            return data, response.headers
    except HTTPError as error:
        with error:
            # Google answers 400 when a saved sign-in was removed or is too old.
            if error.code == 401 or (url == TOKEN and error.code == 400):
                raise NeedsSignIn from None
        raise DriveUnavailable from None
    except (URLError, OSError, HTTPException):
        raise DriveUnavailable from None


def _json(data):
    try:
        answer = json.loads(data)
        if not isinstance(answer, dict):
            raise ValueError
        return answer
    except ValueError:
        raise DriveUnavailable from None


def client() -> tuple[str, str] | None:
    """The Desktop app client that the owner made in Google Cloud."""
    settings = {**dotenv_values(database.ENV_FILE, interpolate=False), **os.environ}
    client_id = (settings.get('MARKETDESK_GOOGLE_CLIENT_ID') or '').strip()
    return (client_id, (settings.get('MARKETDESK_GOOGLE_CLIENT_SECRET') or '').strip()) if client_id else None


class SignIn:
    """One sign-in at a time. Its secret parts stay in memory and work once."""

    def __init__(self):
        self._lock = Lock()
        self._open = None

    def start(self, redirect: str) -> str:
        found = client()
        if found is None:
            raise DriveUnavailable
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
        with self._lock:
            self._open = state, verifier, redirect, monotonic() + SIGN_IN_SECONDS
        challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip('=')
        return SIGN_IN + '?' + urlencode({
            'client_id': found[0], 'redirect_uri': redirect, 'response_type': 'code', 'scope': SCOPE, 'state': state,
            'code_challenge': challenge, 'code_challenge_method': 'S256', 'access_type': 'offline', 'prompt': 'consent',
        })

    def finish(self, state: str, code: str) -> str:
        """Return the refresh token."""
        with self._lock:
            opened = self._open
            if opened is None or not secrets.compare_digest(opened[0].encode(), state.encode()):
                raise NeedsSignIn
            self._open = None
        _, verifier, redirect, until = opened
        if monotonic() > until:
            raise NeedsSignIn
        answer = _token({'grant_type': 'authorization_code', 'code': code, 'code_verifier': verifier,
                         'redirect_uri': redirect})
        if SCOPE not in str(answer.get('scope', '')).split():
            raise NoFolderAccess
        refresh = answer.get('refresh_token')
        if not isinstance(refresh, str) or not refresh:
            raise DriveUnavailable
        return refresh


def access_token(refresh: str) -> str:
    token = _token({'grant_type': 'refresh_token', 'refresh_token': refresh}).get('access_token')
    if not isinstance(token, str) or not token:
        raise DriveUnavailable
    return token


def _token(fields):
    found = client()
    if found is None:
        raise DriveUnavailable
    client_id, secret = found
    body = urlencode({**fields, 'client_id': client_id, **({'client_secret': secret} if secret else {})}).encode()
    return _json(_send('POST', TOKEN, {'Content-Type': 'application/x-www-form-urlencoded'}, body)[0])


@dataclass(frozen=True)
class DriveFile:
    id: str
    name: str
    made: datetime


class DriveFolder:
    def __init__(self, token: str, name: str):
        self._headers = {'Authorization': f'Bearer {token}'}
        self._name = name

    def list(self) -> list[DriveFile]:
        """The newest first. Empty if there is no folder yet."""
        folder = self._folder()
        return self._find(f"'{folder}' in parents") if folder else []

    def download(self, file_id: str) -> bytes:
        return _send('GET', f'{API}drive/v3/files/{quote(file_id, safe="")}?alt=media', self._headers, limit=MAX_FILE)[0]

    def delete(self, file_id: str) -> None:
        """For good. It does not go to the trash of the Drive."""
        _send('DELETE', f'{API}drive/v3/files/{quote(file_id, safe="")}', self._headers)

    def upload(self, name: str, file: bytes) -> None:
        folder = self._folder() or self._make_folder()
        # Google first gives an address for this one file.
        _, headers = _send('POST', f'{API}upload/drive/v3/files?uploadType=resumable&fields=id,parents',
                           {**self._headers, 'Content-Type': 'application/json'},
                           json.dumps({'name': name, 'parents': [folder]}).encode())
        place = headers.get('Location') or ''
        if not place.startswith(API):
            raise DriveUnavailable
        stored = _json(_send('PUT', place, {'Content-Type': 'application/octet-stream'}, file)[0])
        # It counts only if Google says that the file is in the folder.
        if folder not in (stored.get('parents') or []):
            raise DriveUnavailable

    def _folder(self):
        found = self._find(f"name = '{self._name}' and mimeType = '{FOLDER}'")
        return found[0].id if found else None

    def _make_folder(self):
        body = json.dumps({'name': self._name, 'mimeType': FOLDER}).encode()
        made = _json(_send('POST', f'{API}drive/v3/files?fields=id',
                           {**self._headers, 'Content-Type': 'application/json'}, body)[0])
        if not isinstance(made.get('id'), str):
            raise DriveUnavailable
        return made['id']

    def _find(self, query):
        url = f'{API}drive/v3/files?' + urlencode({
            'q': f'{query} and trashed = false', 'orderBy': 'createdTime desc', 'pageSize': '100',
            'fields': 'files(id,name,createdTime)'})
        try:
            return [DriveFile(file['id'], file['name'], datetime.fromisoformat(file['createdTime']))
                    for file in _json(_send('GET', url, self._headers)[0])['files']]
        except (KeyError, TypeError, ValueError):
            raise DriveUnavailable from None
