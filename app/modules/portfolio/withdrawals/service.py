from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_engine
from app.modules.auth.dependencies import HEADERS
from .schemas import AccountValue, MAX_VALUE, NewWithdrawal, WithdrawalInput


ACCOUNT = 'SELECT amount, currency FROM portfolio.gotrade_account_value WHERE id = 1'
ROW = 'id, date, amount_usd, applied_rate IS NOT NULL AS applied'


def db_error():
    # Generic error sa browser; hindi inilalabas ang internal database details.
    return HTTPException(503, 'Cash ledger database unavailable. Check migrations 005 and 007.', headers=HEADERS)


def get_account_value():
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


def list_withdrawals():
    # Basahin ang ledger mula sa PostgreSQL, pinakabagong date muna.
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




def add_withdrawal(body: NewWithdrawal):
    return write_withdrawal(f'INSERT INTO portfolio.withdrawals (id,date,amount_usd,applied_rate) VALUES (:id,:date,:amount_usd,:applied_rate) RETURNING {ROW}',
                            creating=True, id=uuid4(), **body.model_dump())


def edit_withdrawal(withdrawal_id: UUID, body: WithdrawalInput):
    return write_withdrawal(f'UPDATE portfolio.withdrawals SET date=:date,amount_usd=:amount_usd WHERE id=:id RETURNING {ROW}',
                            id=withdrawal_id, **body.model_dump())


def delete_withdrawal(withdrawal_id: UUID):
    write_withdrawal('DELETE FROM portfolio.withdrawals WHERE id=:id RETURNING id', id=withdrawal_id)
