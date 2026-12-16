from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.modules.auth.dependencies import HEADERS as NO_STORE, require_local_session

from . import alpaca_credentials, service
from .schemas import AlpacaCredentialsStatus, AlpacaCredentialsWrite, SecContact


class SettingsRoute(APIRoute):
    invalid_detail = 'Invalid SEC contact request'
    unavailable_error = service.ContactUnavailable
    unavailable_detail = 'SEC contact setting unavailable'

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def safe_handle(request: Request):
            try:
                response = await handle(request)
            except RequestValidationError:
                raise HTTPException(422, self.invalid_detail, headers=NO_STORE) from None
            except self.unavailable_error:
                raise HTTPException(503, self.unavailable_detail, headers=NO_STORE) from None
            except StarletteHTTPException as error:
                error.headers = {**(error.headers or {}), **NO_STORE}
                raise
            response.headers.update(NO_STORE)
            return response

        return safe_handle


class AlpacaCredentialsRoute(SettingsRoute):
    invalid_detail = 'Invalid Alpaca credentials request'
    unavailable_error = alpaca_credentials.CredentialsUnavailable
    unavailable_detail = 'Alpaca credentials setting unavailable'


router = APIRouter(prefix='/api/v1/settings', tags=['settings'], route_class=SettingsRoute,
                   dependencies=[Depends(require_local_session)])


@router.get('/sec-contact', response_model=SecContact)
def get_sec_contact():
    return service.load_sec_contact()


@router.put('/sec-contact', response_model=SecContact)
def put_sec_contact(body: SecContact):
    service.save_sec_contact(body)
    return body


alpaca_router = APIRouter(route_class=AlpacaCredentialsRoute)


@alpaca_router.get('/alpaca-credentials', response_model=AlpacaCredentialsStatus)
def get_alpaca_credentials():
    return AlpacaCredentialsStatus(configured=alpaca_credentials.load_credentials() is not None)


@alpaca_router.put('/alpaca-credentials', response_model=AlpacaCredentialsStatus)
def put_alpaca_credentials(body: AlpacaCredentialsWrite):
    alpaca_credentials.save_credentials(body.key_id.get_secret_value(), body.secret_key.get_secret_value())
    return AlpacaCredentialsStatus(configured=True)


@alpaca_router.delete('/alpaca-credentials', response_model=AlpacaCredentialsStatus)
def delete_alpaca_credentials():
    alpaca_credentials.remove_credentials()
    return AlpacaCredentialsStatus(configured=False)


router.include_router(alpaca_router)
