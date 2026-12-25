from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import SQLAlchemyError

from app.modules.auth.dependencies import HEADERS, require_local_session
from app.modules.portfolio.service import snapshot
from app.modules.watchlist.service import load_watchlist
from . import service

router = APIRouter(prefix='/api/v1/rotation', tags=['rotation'], dependencies=[Depends(require_local_session)])


@router.get('')
def get_rotation(response: Response):
    response.headers.update(HEADERS)
    try:
        holdings = tuple(row.symbol for row in snapshot().holdings if row.shares > 0)
        watchlist = tuple(load_watchlist())
    except SQLAlchemyError:
        raise HTTPException(503, 'Could not load holdings or watchlist', headers=HEADERS) from None
    try:
        return service.load_rotation(holdings, watchlist)
    except service.RotationUnavailable:
        raise HTTPException(503, 'Market prices unavailable', headers=HEADERS) from None
