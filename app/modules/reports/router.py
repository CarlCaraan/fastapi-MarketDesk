import os
from pathlib import Path

from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from sqlalchemy.exc import SQLAlchemyError

from app.modules.auth.router import COOKIE_NAME
from app.modules.auth.service import get_session

REPORTS_DIR = Path(__file__).resolve().parents[3] / "local_reports"
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
HEADERS = {"Cache-Control": "no-store"}
router = APIRouter(prefix="/api/v1/reports", tags=["reports"])


def open_reports_folder() -> None:
    REPORTS_DIR.mkdir(exist_ok=True)
    os.startfile(str(REPORTS_DIR), "open")


@router.post("/open-folder", status_code=204)
def open_folder(request: Request, session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
    if (
        request.client is None
        or request.client.host not in LOOPBACK
        or request.url.hostname not in LOOPBACK
        or request.headers.get("origin") != f"{request.url.scheme}://{request.url.netloc}"
        or request.headers.get("sec-fetch-site") != "same-origin"
    ):
        raise HTTPException(403, "Available only in a local browser", headers=HEADERS)
    try:
        if not get_session(session):
            raise HTTPException(401, "Not signed in", headers=HEADERS)
    except (ValueError, SQLAlchemyError):
        raise HTTPException(503, "Session check unavailable", headers=HEADERS) from None
    if os.name != "nt":
        raise HTTPException(501, "Requires local Windows", headers=HEADERS)
    try:
        open_reports_folder()
    except OSError:
        raise HTTPException(503, "Could not open File Explorer", headers=HEADERS) from None
    return Response(status_code=204, headers=HEADERS)
