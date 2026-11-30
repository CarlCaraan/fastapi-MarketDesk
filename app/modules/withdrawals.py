"""Record past USD withdrawals locally; never submit a broker transaction."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal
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
    applied: bool


Currency = Literal['USD', 'PHP']
MAX_VALUE = Decimal('9999999999.99')
ACCOUNT = 'SELECT amount, currency FROM portfolio.gotrade_account_value WHERE id = 1'
ROW = 'id, date, amount_usd, applied_rate IS NOT NULL AS applied'


class NewWithdrawal(WithdrawalInput):
    apply_currency: Currency | None = None
    apply_rate: Decimal | None = Field(default=None, ge=Decimal('0.00000001'), le=1_000_000, decimal_places=8)


class AccountValue(BaseModel):
    amount: Decimal = Field(ge=0, le=MAX_VALUE, decimal_places=2)
    currency: Currency


def db_error():
    # Generic error sa browser; hindi inilalabas ang internal database details.
    return HTTPException(503, 'Cash ledger database unavailable. Check migrations 005 and 007.', headers=HEADERS)


@router.get('/account-value', response_model=AccountValue | None)
def get_account_value(response: Response):
    response.headers.update(HEADERS)
    try:
        with get_engine().connect() as db:
            row = db.execute(text(ACCOUNT)).mappings().one()
            return row if row['amount'] is not None else None
    except (SQLAlchemyError, ValueError):
        raise db_error() from None


def replace_account_value(value: AccountValue | None):
    try:
        with get_engine().begin() as db:
            # Manual save replaces the snapshot; it may already include old withdrawals.
            row = db.execute(text('UPDATE portfolio.gotrade_account_value SET amount=:amount, currency=:currency WHERE id=1 RETURNING amount, currency'),
                             value.model_dump() if value else {'amount': None, 'currency': None}).mappings().one()
            db.execute(text('UPDATE portfolio.withdrawals SET applied_rate = NULL WHERE applied_rate IS NOT NULL'))
            return row
    except (SQLAlchemyError, ValueError):
        raise db_error() from None


@router.put('/account-value', response_model=AccountValue)
def save_account_value(body: AccountValue, response: Response):
    response.headers.update(HEADERS)
    return replace_account_value(body)


@router.delete('/account-value', status_code=204)
def clear_account_value():
    replace_account_value(None)
    return Response(status_code=204, headers=HEADERS)


@router.get('', response_model=list[Withdrawal])
def list_withdrawals(response: Response):
    # Basahin ang ledger mula sa PostgreSQL, pinakabagong date muna.
    response.headers.update(HEADERS)
    try:
        with get_engine().connect() as db:
            return db.execute(text(f'SELECT {ROW} FROM portfolio.withdrawals ORDER BY date DESC, id')).mappings().all()
    except (SQLAlchemyError, ValueError):
        raise db_error() from None


def write_withdrawal(query: str, *, creating=False, apply_currency=None, apply_rate=None, **fields):
    # Shared helper para sa add, edit, at delete sa isang database transaction.
    # USD na ang input, kaya walang FX lookup bago mag-save.
    try:
        with get_engine().begin() as db:
            # I-lock muna ang shared balance. Sabay magko-commit ang balance at withdrawal.
            snapshot = db.execute(text(ACCOUNT + ' FOR UPDATE')).mappings().one()
            previous = None if creating else db.execute(text('SELECT amount_usd, applied_rate FROM portfolio.withdrawals WHERE id=:id'),
                                                         {'id': fields['id']}).mappings().one_or_none()
            rate = previous['applied_rate'] if previous else None
            if creating:
                if apply_currency is not None:
                    if snapshot['currency'] != apply_currency:
                        raise HTTPException(409, 'Saved account value changed. Refresh the portfolio and try again.', headers=HEADERS)
                    if apply_currency == 'PHP' and apply_rate is None:
                        raise HTTPException(422, 'A USD/PHP reference rate is required.', headers=HEADERS)
                    rate = Decimal(1) if apply_currency == 'USD' else apply_rate
                fields['applied_rate'] = rate
            if rate is not None:
                # Ibalik ang dating bawas, saka ibawas ang bagong amount gamit ang dating FX rate.
                old = previous['amount_usd'] if previous else Decimal(0)
                new = fields.get('amount_usd', Decimal(0))
                adjusted = snapshot['amount'] + (old * rate).quantize(Decimal('.01'), rounding=ROUND_HALF_UP) - (new * rate).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
                if not 0 <= adjusted <= MAX_VALUE:
                    raise HTTPException(409, 'Withdrawal adjustment exceeds the supported account balance.', headers=HEADERS)
                db.execute(text('UPDATE portfolio.gotrade_account_value SET amount=:amount WHERE id=1'), {'amount': adjusted})
            row = db.execute(text(query), fields).mappings().one_or_none()
            if row is None:
                raise HTTPException(404, 'Withdrawal not found', headers=HEADERS)
            return row
    except (SQLAlchemyError, ValueError):
        raise db_error() from None


@router.post('', status_code=201, response_model=Withdrawal)
def create_withdrawal(body: NewWithdrawal, response: Response):
    # Gumawa ng record na may sariling ID at ibalik ito sa frontend.
    response.headers.update(HEADERS)
    return write_withdrawal(f'INSERT INTO portfolio.withdrawals (id,date,amount_usd,applied_rate) VALUES (:id,:date,:amount_usd,:applied_rate) RETURNING {ROW}',
                            creating=True, id=uuid4(), **body.model_dump())


@router.put('/{withdrawal_id}', response_model=Withdrawal)
def edit_withdrawal(withdrawal_id: UUID, body: WithdrawalInput, response: Response):
    # Palitan ang date at USD amount ng record na may matching ID.
    response.headers.update(HEADERS)
    return write_withdrawal(f'UPDATE portfolio.withdrawals SET date=:date,amount_usd=:amount_usd WHERE id=:id RETURNING {ROW}',
                            id=withdrawal_id, **body.model_dump())


@router.delete('/{withdrawal_id}', status_code=204)
def delete_withdrawal(withdrawal_id: UUID):
    # Burahin ang local record at magbalik ng 204 na walang response body.

    write_withdrawal('DELETE FROM portfolio.withdrawals WHERE id=:id RETURNING id', id=withdrawal_id)
    return Response(status_code=204, headers=HEADERS)
