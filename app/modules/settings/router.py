from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from app.modules.auth.dependencies import HEADERS as NO_STORE, require_local_session

from . import service
from .schemas import SecContact


class SettingsRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def safe_handle(request: Request):
            try:
                response = await handle(request)
            except RequestValidationError:
                raise HTTPException(422, 'Invalid SEC contact request', headers=NO_STORE) from None
            except service.ContactUnavailable:
                raise HTTPException(503, 'SEC contact setting unavailable', headers=NO_STORE) from None
            response.headers.update(NO_STORE)
            return response

        return safe_handle


router = APIRouter(prefix='/api/v1/settings', tags=['settings'], route_class=SettingsRoute,
                   dependencies=[Depends(require_local_session)])


@router.get('/sec-contact', response_model=SecContact)
def get_sec_contact():
    return service.load_sec_contact()


@router.put('/sec-contact', response_model=SecContact)
def put_sec_contact(body: SecContact):
    service.save_sec_contact(body)
    return body
