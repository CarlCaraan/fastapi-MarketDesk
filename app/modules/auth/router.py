from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy.exc import SQLAlchemyError

from . import schemas, service
from .dependencies import COOKIE_NAME, HEADERS as NO_STORE, LOOPBACK, require_local_browser


class AuthRoute(APIRoute):
    """Use generic errors so submitted PINs and database details stay private."""
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def safe_handle(request: Request):
            try:
                response = await handle(request)
            except RequestValidationError:
                raise HTTPException(422, "Invalid auth request", headers={"Cache-Control": "no-store"}) from None
            except (SQLAlchemyError, ValueError, InvalidHashError, VerificationError, service.OwnerUnavailable):
                raise HTTPException(503, "Authentication unavailable", headers={"Cache-Control": "no-store"}) from None
            response.headers["Cache-Control"] = "no-store"
            return response

        return safe_handle


router = APIRouter(prefix="/api/v1/auth", tags=["auth"], route_class=AuthRoute)


@router.get('/setup-status', response_model=schemas.SetupStatus)
def setup_status(request: Request):
    require_local_browser(request)
    return {'display_name': service.owner_name()}


@router.post('/setup', status_code=201, response_model=schemas.SessionResponse)
def setup(body: schemas.SetupRequest, request: Request, response: Response):
    require_local_browser(request)
    try:
        token, display_name = service.setup_owner(body.display_name, body.pin)
    except service.OwnerAlreadyConfigured:
        raise HTTPException(409, 'Workspace already set up', headers=NO_STORE) from None
    response.set_cookie(COOKIE_NAME, token, max_age=service.SESSION_SECONDS, httponly=True,
                        samesite='strict', secure=request.url.scheme == 'https')
    return {'display_name': display_name}


@router.patch('/profile', response_model=schemas.SessionResponse)
def update_profile(body: schemas.ProfileRequest, request: Request,
                   marketdesk_session: str | None = Cookie(default=None)):
    require_local_browser(request)
    try:
        return {'display_name': service.rename_owner(marketdesk_session, body.display_name)}
    except service.SessionExpired:
        raise HTTPException(401, 'Not signed in', headers=NO_STORE) from None


# Ang decorator ang nagpapaalam sa FastAPI kung aling HTTP request ang papasok dito.
@router.post("/unlock", response_model=schemas.SessionResponse)
def unlock(body: schemas.UnlockRequest, request: Request, response: Response):
    try:
        token, display_name = service.unlock(body.pin)
    except service.InvalidPin:
        raise HTTPException(401, "Invalid PIN", headers={"Cache-Control": "no-store"}) from None
    except service.UnlockBlocked as error:
        raise HTTPException(429, "Try again later", headers={"Retry-After": str(error.retry_after), "Cache-Control": "no-store"}) from None
    # HttpOnly: hindi mababasa ng React/JavaScript ang session token.
    response.set_cookie(COOKIE_NAME, token, max_age=service.SESSION_SECONDS, httponly=True,
                        samesite="strict", secure=request.url.scheme == "https")
    return {"display_name": display_name}


@router.get("/session", response_model=schemas.SessionResponse)
def session(marketdesk_session: str | None = Cookie(default=None)):
    display_name = service.get_session(marketdesk_session)
    if display_name is None:
        raise HTTPException(401, "Not signed in", headers={"Cache-Control": "no-store"})
    return {"display_name": display_name}


@router.post("/change-pin", status_code=204)
def change_pin(body: schemas.ChangePinRequest, request: Request, response: Response,
               marketdesk_session: str | None = Cookie(default=None)):
    """Accept PIN changes only from the signed-in, same-origin local app."""
    expected_origin = f"{request.url.scheme}://{request.url.netloc}"
    if (request.client is None or request.client.host not in LOOPBACK
            or request.url.hostname not in LOOPBACK
            or request.headers.get("origin") != expected_origin
            or request.headers.get("sec-fetch-site") != "same-origin"):
        raise HTTPException(403, "Available only in a local browser", headers=NO_STORE)
    try:
        service.change_pin(marketdesk_session, body.current_pin, body.new_pin)
    except service.SessionExpired:
        raise HTTPException(401, "Not signed in", headers=NO_STORE) from None
    except service.InvalidPin:
        raise HTTPException(400, "Current PIN is incorrect", headers=NO_STORE) from None
    except service.UnchangedPin:
        raise HTTPException(409, "Choose a different PIN", headers=NO_STORE) from None
    except service.UnlockBlocked as error:
        raise HTTPException(429, "Try again later", headers={**NO_STORE, "Retry-After": str(error.retry_after)}) from None
    # The server already revoked the token; this removes the browser copy.
    response.delete_cookie(COOKIE_NAME, httponly=True, samesite="strict", secure=request.url.scheme == "https")


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, marketdesk_session: str | None = Cookie(default=None)):
    service.logout(marketdesk_session)
    response.delete_cookie(COOKIE_NAME, httponly=True, samesite="strict", secure=request.url.scheme == "https")
