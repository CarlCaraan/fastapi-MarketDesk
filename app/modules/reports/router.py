import os
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import SQLAlchemyError

from app.modules.auth.dependencies import HEADERS, require_local_session
from .history import ReportHistoryEvent, list_events, record_scan
from .preview import PreviewResult, scan_reports

REPORTS_DIR = Path(__file__).resolve().parents[3] / "local_reports"
router = APIRouter(prefix="/api/v1/reports", tags=["reports"])


def open_reports_folder() -> None:
    # Fixed local folder ang binubuksan; walang path na galing sa browser.
    REPORTS_DIR.mkdir(exist_ok=True)
    os.startfile(str(REPORTS_DIR), "open")


@router.post("/preview", response_model=PreviewResult, dependencies=[Depends(require_local_session)])
def preview_reports(response: Response):
    """Preview local PDFs without saving any trades."""
    response.headers.update(HEADERS)
    try:
        result = scan_reports(REPORTS_DIR)
    except OSError:
        raise HTTPException(503, "Could not read local reports folder", headers=HEADERS) from None
    try:
        record_scan(len(result.reports))
    except (SQLAlchemyError, ValueError):
        raise HTTPException(503, "Could not record report scan", headers=HEADERS) from None
    return result


@router.post("/import", dependencies=[Depends(require_local_session)])
def import_reports(response: Response):
    """I-scan ulit ang source PDFs; hindi nanggagaling sa browser ang figures na ise-save."""
    from app.modules.portfolio.service import save_preview

    response.headers.update(HEADERS)
    try:
        return save_preview(scan_reports(REPORTS_DIR))
    except (SQLAlchemyError, OSError, ValueError):
        raise HTTPException(503, "Portfolio import unavailable", headers=HEADERS) from None


@router.get("/history", response_model=list[ReportHistoryEvent], dependencies=[Depends(require_local_session)])
def report_history(response: Response):
    response.headers.update(HEADERS)
    try:
        return list_events()
    except (SQLAlchemyError, ValueError):
        raise HTTPException(503, "Report history unavailable", headers=HEADERS) from None


@router.post("/open-folder", status_code=204, dependencies=[Depends(require_local_session)])
def open_folder():
    if os.name != "nt":
        raise HTTPException(501, "Requires local Windows", headers=HEADERS)
    try:
        open_reports_folder()
    except OSError:
        raise HTTPException(503, "Could not open File Explorer", headers=HEADERS) from None
    return Response(status_code=204, headers=HEADERS)
