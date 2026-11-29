from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import SQLAlchemyError

from app.modules.reports.router import HEADERS, require_local_session
from .service import Snapshot, snapshot

router = APIRouter(prefix='/api/v1/portfolio', tags=['portfolio'])


# I-check muna ang session; Snapshot ang hugis ng JSON na ibabalik sa React.
@router.get('', response_model=Snapshot, dependencies=[Depends(require_local_session)])
def get_portfolio(response: Response):
    response.headers.update(HEADERS)
    try:
        return snapshot()
    except (SQLAlchemyError, ValueError):
        raise HTTPException(503, 'Portfolio database unavailable', headers=HEADERS) from None
