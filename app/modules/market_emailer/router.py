import re

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import SQLAlchemyError

from app.modules.auth.dependencies import HEADERS, require_local_session
from . import service
from .schemas import EmailerSettings

router = APIRouter(prefix='/api/v1/market-emailer', tags=['market-emailer'], dependencies=[Depends(require_local_session)])


class Watchlist(BaseModel):
    symbols: list[str] = Field(max_length=25)

    @field_validator('symbols')
    @classmethod
    def normalize(cls, symbols: list[str]) -> list[str]:
        normalized = [symbol.strip().upper() for symbol in symbols]
        if any(not re.fullmatch(r'[A-Z0-9][A-Z0-9.-]{0,14}', symbol) for symbol in normalized):
            raise ValueError('Enter valid ticker symbols, for example NVDA or BRK-B.')
        return sorted(set(normalized))


class WatchlistUpdate(Watchlist):
    @field_validator('symbols')
    @classmethod
    def enforce_limit(cls, symbols: list[str]) -> list[str]:
        if len(symbols) > 3:
            raise ValueError('Save up to 3 unique watchlist tickers.')
        return symbols


@router.get('/watchlist', response_model=Watchlist)
def get_watchlist(response: Response):
    response.headers.update(HEADERS)
    try:
        return {'symbols': service.load_watchlist()}
    except SQLAlchemyError:
        raise HTTPException(503, 'Could not load watchlist. Check migration 008.', headers=HEADERS) from None


@router.put('/watchlist', response_model=Watchlist)
def put_watchlist(watchlist: WatchlistUpdate, response: Response):
    response.headers.update(HEADERS)
    try:
        return {'symbols': service.save_watchlist(watchlist.symbols)}
    except SQLAlchemyError:
        raise HTTPException(503, 'Could not save watchlist. Check migration 008.', headers=HEADERS) from None


@router.get('/settings', response_model=EmailerSettings | None)
def get_settings(response: Response):
    response.headers.update(HEADERS)
    try:
        return service.load_settings()
    except (SQLAlchemyError, ValueError):
        raise HTTPException(503, 'Email settings unavailable. Check migration 008.', headers=HEADERS) from None


@router.put('/settings', response_model=EmailerSettings)
def put_settings(settings: EmailerSettings, response: Response):
    response.headers.update(HEADERS)
    try:
        return service.save_settings(settings)
    except (SQLAlchemyError, ValueError):
        raise HTTPException(503, 'Could not save email settings. Check migration 008.', headers=HEADERS) from None
