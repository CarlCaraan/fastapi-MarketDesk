"""Record past USD withdrawals locally; never submit a broker transaction."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_engine
from app.modules.reports.router import HEADERS, require_local_session

# Lahat ng withdrawal endpoints ay para lang sa naka-sign in na local user.
router = APIRouter(prefix='/api/v1/withdrawals', tags=['withdrawals'], dependencies=[Depends(require_local_session)])


class WithdrawalInput(BaseModel):
    date: date
    # Decimal para eksakto ang cents; dapat positive at hanggang dalawang decimal places.
    amount_usd: Decimal = Field(gt=0, le=1_000_000_000, decimal_places=2)

    @field_validator('date')
    @classmethod
    def check_date(cls, value: date) -> date:
        # Completed withdrawals lang: bawal ang future date ayon sa oras sa Pilipinas.
        if not date(1999, 1, 1) <= value <= datetime.now(timezone(timedelta(hours=8))).date():
            raise ValueError('Enter a withdrawal date from 1999 through today in the Philippines')
        return value


class Withdrawal(WithdrawalInput):
    id: UUID


def db_error():
    # Generic error sa browser; hindi inilalabas ang internal database details.
    return HTTPException(503, 'Withdrawal database unavailable. Check migration 005_withdrawals.sql.', headers=HEADERS)


@router.get('', response_model=list[Withdrawal])
def list_withdrawals(response: Response):
    # Basahin ang ledger mula sa PostgreSQL, pinakabagong date muna.
    response.headers.update(HEADERS)
    try:
        with get_engine().connect() as db:
            return db.execute(text('SELECT id, date, amount_usd FROM portfolio.withdrawals ORDER BY date DESC, id')).mappings().all()
    except (SQLAlchemyError, ValueError):
        raise db_error() from None


def write_withdrawal(query: str, **fields):
    # Shared helper para sa add, edit, at delete sa isang database transaction.
    # USD na ang input, kaya walang FX lookup bago mag-save.
    try:
        with get_engine().begin() as db:
            # Hiwalay ang values sa SQL. Kapag walang row na ibinalik, walang matching ID.
            row = db.execute(text(query), fields).mappings().one_or_none()
            if row is None:
                raise HTTPException(404, 'Withdrawal not found', headers=HEADERS)
            return row
    except (SQLAlchemyError, ValueError):
        raise db_error() from None


@router.post('', status_code=201, response_model=Withdrawal)
def create_withdrawal(body: WithdrawalInput, response: Response):
    # Gumawa ng record na may sariling ID at ibalik ito sa frontend.
    response.headers.update(HEADERS)
    return write_withdrawal('INSERT INTO portfolio.withdrawals (id,date,amount_usd) VALUES (:id,:date,:amount_usd) RETURNING *',
                            id=uuid4(), **body.model_dump())


@router.put('/{withdrawal_id}', response_model=Withdrawal)
def edit_withdrawal(withdrawal_id: UUID, body: WithdrawalInput, response: Response):
    # Palitan ang date at USD amount ng record na may matching ID.
    response.headers.update(HEADERS)
    return write_withdrawal('UPDATE portfolio.withdrawals SET date=:date,amount_usd=:amount_usd WHERE id=:id RETURNING *',
                            id=withdrawal_id, **body.model_dump())


@router.delete('/{withdrawal_id}', status_code=204)
def delete_withdrawal(withdrawal_id: UUID):
    # Burahin ang local record at magbalik ng 204 na walang response body.
    # Ledger lang ang hawak dito. Sa browser ina-adjust ang saved Gotrade value kung naka-link.
    write_withdrawal('DELETE FROM portfolio.withdrawals WHERE id=:id RETURNING id', id=withdrawal_id)
    return Response(status_code=204, headers=HEADERS)
