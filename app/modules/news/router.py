import re

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.modules.auth.dependencies import HEADERS, require_local_session
from . import service

router = APIRouter(prefix='/api/v1/news', tags=['news'], dependencies=[Depends(require_local_session)])


@router.get('')
def get_news(response: Response, symbols: str = Query('', max_length=800),
             ticker: str = Query('', pattern=r'^(?:[A-Za-z0-9][A-Za-z0-9.-]{0,14})?$')):
    tickers = sorted(set(symbols.upper().split(','))) if symbols else []
    if len(tickers) > 50 or any(not re.fullmatch(r'[A-Z0-9][A-Z0-9.-]{0,14}', symbol) for symbol in tickers):
        raise HTTPException(422, 'Invalid news tickers.', headers=HEADERS)
    response.headers.update(HEADERS)
    return service.snapshot(tuple(tickers), ticker.upper())