from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import SQLAlchemyError

from app.modules.auth.dependencies import HEADERS, require_local_session
from . import service
from .schemas import Watchlist, WatchlistUpdate

# Keep the existing URL so the frontend does not need a coordinated upgrade.
router = APIRouter(prefix='/api/v1/market-emailer/watchlist', tags=['watchlist'], dependencies=[Depends(require_local_session)])


@router.get('', response_model=Watchlist)
def get_watchlist(response: Response):
    response.headers.update(HEADERS)
    try:
        return {'symbols': service.load_watchlist()}
    except SQLAlchemyError:
        raise HTTPException(503, 'Could not load watchlist. Check migration 008.', headers=HEADERS) from None


@router.put('', response_model=Watchlist)
def put_watchlist(watchlist: WatchlistUpdate, response: Response):
    response.headers.update(HEADERS)
    try:
        return {'symbols': service.save_watchlist(watchlist.symbols)}
    except SQLAlchemyError:
        raise HTTPException(503, 'Could not save watchlist. Check migration 008.', headers=HEADERS) from None