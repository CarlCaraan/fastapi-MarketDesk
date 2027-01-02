"""Google Drive backup and sync for the signed-in owner. An error has a `code`, so the screen can say what to do."""
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.exc import SQLAlchemyError

from app.modules.auth.dependencies import HEADERS, LOOPBACK, require_local_session
from . import google, records, sealed, service

ERRORS = {
    service.Busy: (409, 'busy', 'Another sync or backup is still running.'),
    service.NotConnected: (409, 'not_connected', 'Google Drive is not connected yet.'),
    service.WeakPassword: (422, 'weak_password', f'Use at least {service.MIN_PASSWORD} characters, and not only one letter.'),
    google.NeedsSignIn: (409, 'sign_in', 'Google needs you to sign in again.'),
    google.NoFolderAccess: (409, 'no_access', 'Google Drive access was not allowed.'),
    google.DriveUnavailable: (503, 'offline', 'Could not reach Google Drive. Nothing was changed here.'),
    sealed.WrongPassword: (409, 'password', 'This password does not open the file.'),
    sealed.NeedsNewerApp: (409, 'newer_app', 'A newer app made this file. Update MarketDesk first.'),
    sealed.NotAFile: (409, 'damaged', 'The file in the Drive is damaged, or is something else.'),
    records.WrongRecord: (409, 'damaged', 'A record from the other device cannot be saved here. Nothing was changed.'),
    SQLAlchemyError: (503, 'database', 'Nothing was changed. Check migration 017_drive_sync.sql, then try again.'),
    OSError: (503, 'storage', 'This PC could not save or open a file. Nothing was changed.'),
}


class SyncRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def safe_handle(request: Request):
            try:
                response = await handle(request)
            except RequestValidationError:
                # Never echo a password.
                raise HTTPException(422, {'code': 'invalid', 'message': 'Invalid sync request'}, headers=HEADERS) from None
            except tuple(ERRORS) as error:
                status, code, message = next(ERRORS[kind] for kind in ERRORS if isinstance(error, kind))
                raise HTTPException(status, {'code': code, 'message': message}, headers=HEADERS) from None
            response.headers.update(HEADERS)
            return response

        return safe_handle


class Password(BaseModel, extra='forbid'):
    password: SecretStr = Field(max_length=200)


class NewPassword(Password):
    start_new: bool = False


class Choice(BaseModel, extra='forbid'):
    take: Literal['mine', 'theirs', 'same', 'both']
    mine: dict[str, Any] | None = None
    theirs: dict[str, Any] | None = None
    with_: str | None = Field(default=None, alias='with')


class SyncRequest(BaseModel, extra='forbid'):
    choices: dict[str, list[Choice]] = {}
    confirm: str | None = None


class Restore(Password):
    id: str = Field(min_length=1, max_length=200)


class SavedBackup(BaseModel):
    id: str
    app: Literal['MarketDesk', 'MarketMind', 'copy']
    made: datetime


router = APIRouter(prefix='/api/v1/sync', tags=['sync'], route_class=SyncRoute)
owner = [Depends(require_local_session)]


@router.get('', dependencies=owner)
def get_status():
    return service.status()


@router.post('/connect', dependencies=owner)
def connect(request: Request):
    # Google sends the browser back to this PC, through the same port as the page.
    return {'url': service.sign_in.start(f'http://127.0.0.1:{request.url.port or 80}/api/v1/sync/google')}


@router.get('/google', response_class=HTMLResponse)
def finish_sign_in(request: Request, state: str = '', code: str = '', error: str = ''):
    """The way back from Google. It has no session, because the address is different. The one-time state protects it."""
    if request.client is None or request.client.host not in LOOPBACK or request.url.hostname not in LOOPBACK:
        raise HTTPException(403, 'Available only in a local browser', headers=HEADERS)
    message = 'Google Drive is connected. Close this tab and go back to MarketDesk.'
    try:
        if error or not code:
            raise google.NoFolderAccess
        service.connected(service.sign_in.finish(state, code))
    except tuple(ERRORS):
        message = 'Google Drive was not connected. Close this tab, go back to MarketDesk and try again.'
    return HTMLResponse(
        f'<!doctype html><meta charset="utf-8"><title>MarketDesk</title><p>{message}</p>',
        headers={**HEADERS, 'Content-Security-Policy': "default-src 'none'", 'Referrer-Policy': 'no-referrer'})


@router.delete('/connect', dependencies=owner, status_code=204)
def disconnect():
    service.disconnect()
    return Response(status_code=204)


@router.put('/password', dependencies=owner)
def put_password(body: NewPassword):
    service.set_password(body.password.get_secret_value(), body.start_new)
    return service.status()


@router.post('/run', dependencies=owner)
def run(body: SyncRequest):
    choices = {key: [answer.model_dump(by_alias=True) for answer in answers] for key, answers in body.choices.items()}
    return service.sync(choices, body.confirm)


@router.post('/backups', dependencies=owner)
def back_up(only_if_due: bool = False):
    return {'saved': service.back_up(only_if_due), **service.status()}


@router.get('/backups', dependencies=owner, response_model=list[SavedBackup])
def get_backups():
    return service.list_backups()


@router.post('/restore', dependencies=owner)
def restore(body: Restore):
    service.restore(body.id, body.password.get_secret_value())
    return service.status()
