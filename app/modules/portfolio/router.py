from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_engine
from app.modules.auth.dependencies import HEADERS, require_local_session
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


class Target(BaseModel):
    amount: Decimal = Field(gt=0, le=1_000_000_000, decimal_places=2)
    currency: Literal['PHP', 'USD']


@router.get('/target', response_model=Target | None, dependencies=[Depends(require_local_session)])
def get_target(response: Response):
    response.headers.update(HEADERS)
    try:
        with get_engine().connect() as db:
            return db.execute(text('SELECT amount, currency FROM portfolio.target WHERE id = 1')).mappings().one_or_none()
    except (SQLAlchemyError, ValueError):
        raise HTTPException(503, 'Portfolio target unavailable. Check migration 006_portfolio_target.sql.', headers=HEADERS) from None


@router.put('/target', response_model=Target, dependencies=[Depends(require_local_session)])
def save_target(target: Target, response: Response):
    response.headers.update(HEADERS)
    try:
        # Iisang shared target; insert sa unang save, update sa mga susunod.
        with get_engine().begin() as db:
            return db.execute(text('''
                INSERT INTO portfolio.target (id, amount, currency) VALUES (1, :amount, :currency)
                ON CONFLICT (id) DO UPDATE SET amount = EXCLUDED.amount, currency = EXCLUDED.currency
                RETURNING amount, currency
            '''), target.model_dump()).mappings().one()
    except (SQLAlchemyError, ValueError):
        raise HTTPException(503, 'Portfolio target unavailable. Check migration 006_portfolio_target.sql.', headers=HEADERS) from None
