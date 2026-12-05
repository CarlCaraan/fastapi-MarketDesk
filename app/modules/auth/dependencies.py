"""Shared FastAPI dependency for signed-in local-browser requests."""
from fastapi import Cookie, HTTPException, Request
from sqlalchemy.exc import SQLAlchemyError

from .service import get_session

COOKIE_NAME = "marketdesk_session"
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
HEADERS = {"Cache-Control": "no-store"}


def require_local_browser(request: Request):
    origin = request.headers.get("origin")
    expected_origin = f"{request.url.scheme}://{request.url.netloc}"
    # Same-origin GET fetches normally omit Origin; writes still require it.
    origin_ok = origin == expected_origin or (request.method == "GET" and origin is None)
    if (
        request.client is None
        or request.client.host not in LOOPBACK
        or request.url.hostname not in LOOPBACK
        or not origin_ok
        or request.headers.get("sec-fetch-site") != "same-origin"
    ):
        raise HTTPException(403, "Available only in a local browser", headers=HEADERS)


def require_local_session(request: Request, session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
    """Dependency: patakbuhin muna ito bago ang route para ma-check ang request at session."""
    require_local_browser(request)
    try:
        if not get_session(session):
            raise HTTPException(401, "Not signed in", headers=HEADERS)
    except (ValueError, SQLAlchemyError):
        raise HTTPException(503, "Session check unavailable", headers=HEADERS) from None
