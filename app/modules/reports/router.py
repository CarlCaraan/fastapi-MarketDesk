import os
from pathlib import Path

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from sqlalchemy.exc import SQLAlchemyError

from app.modules.auth.router import COOKIE_NAME
from app.modules.auth.service import get_session
from .preview import PreviewResult, scan_reports

REPORTS_DIR = Path(__file__).resolve().parents[3] / "local_reports"
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
HEADERS = {"Cache-Control": "no-store"}
router = APIRouter(prefix="/api/v1/reports", tags=["reports"])


def open_reports_folder() -> None:
    # Fixed local folder ang binubuksan; walang path na galing sa browser.
    REPORTS_DIR.mkdir(exist_ok=True)
    os.startfile(str(REPORTS_DIR), "open")


def require_local_session(request: Request, session: str | None = Cookie(default=None, alias=COOKIE_NAME)):
    """Dependency: patakbuhin muna ito bago ang route para ma-check ang request at session."""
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
    try:
        if not get_session(session):
            raise HTTPException(401, "Not signed in", headers=HEADERS)
    except (ValueError, SQLAlchemyError):
        raise HTTPException(503, "Session check unavailable", headers=HEADERS) from None


@router.post("/preview", response_model=PreviewResult, dependencies=[Depends(require_local_session)])
def preview_reports(response: Response):
    """Basahin ang local PDF at ibalik ang preview nang walang DB write."""
    response.headers.update(HEADERS)
    try:
        return scan_reports(REPORTS_DIR)
    except OSError:
        raise HTTPException(503, "Could not read local reports folder", headers=HEADERS) from None


@router.post("/import", dependencies=[Depends(require_local_session)])
def import_reports(response: Response):
    """I-scan ulit ang source PDFs; hindi nanggagaling sa browser ang figures na ise-save."""
    from app.modules.portfolio.service import save_preview

    response.headers.update(HEADERS)
    try:
        return save_preview(scan_reports(REPORTS_DIR))
    except (SQLAlchemyError, OSError, ValueError):
        raise HTTPException(503, "Portfolio import unavailable", headers=HEADERS) from None


@router.post("/open-folder", status_code=204, dependencies=[Depends(require_local_session)])
def open_folder():
    if os.name != "nt":
        raise HTTPException(501, "Requires local Windows", headers=HEADERS)
    try:
        open_reports_folder()
    except OSError:
        raise HTTPException(503, "Could not open File Explorer", headers=HEADERS) from None
    return Response(status_code=204, headers=HEADERS)
