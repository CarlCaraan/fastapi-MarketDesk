"""Local deposit ledger: PHP amount plus the historical FX used at entry."""
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, DecimalException, ROUND_HALF_UP
from urllib.request import urlopen
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_engine
from app.modules.reports.router import HEADERS, require_local_session

# Lahat ng deposit routes ay para lang sa signed-in na local browser.
router = APIRouter(prefix='/api/v1/deposits', tags=['deposits'], dependencies=[Depends(require_local_session)])


# Date at PHP amount lang ang galing sa form; backend ang nagko-convert sa USD.
class DepositInput(BaseModel):
    date: date
    amount_php: Decimal = Field(gt=0, le=1_000_000_000, decimal_places=2)

    @field_validator('date')
    @classmethod
    def check_date(cls, value: date) -> date:
        # Philippine date ang basehan para hindi makapag-record ng future deposit.
        if not date(1999, 1, 1) <= value <= datetime.now(timezone(timedelta(hours=8))).date():
            raise ValueError('Enter a deposit date from 1999 through today in the Philippines')
        return value


# Ito ang ibinabalik sa React: original input, record ID, at FX breakdown.
class Deposit(DepositInput):
    id: UUID
    usd_php: Decimal
    fx_date: date
    amount_usd: Decimal


def historical_rate(day: date):
    # Date at currency pair lang ang pinapadala; hindi kasama ang deposit amount.
    url = f'https://api.frankfurter.dev/v2/rates?base=USD&quotes=PHP&from={day - timedelta(days=7)}&to={day}'
    try:
        with urlopen(url, timeout=6) as response:
            rows = json.loads(response.read(32_768), parse_float=Decimal)
        valid = []
        for row in rows:
            if row['base'] != 'USD' or row['quote'] != 'PHP':
                continue
            rate_date, rate = date.fromisoformat(row['date']), Decimal(row['rate'])
            if day - timedelta(days=7) <= rate_date <= day and rate.is_finite() and 1 <= rate <= 1000:
                valid.append((rate_date, rate))
        # Kapag walang rate sa mismong araw, piliin ang pinakabagong naunang rate.
        return max(valid)
    except (OSError, ValueError, TypeError, KeyError, DecimalException):
        raise HTTPException(503, 'Historical USD/PHP rate unavailable. No change saved.', headers=HEADERS) from None


def db_error():
    return HTTPException(503, 'Deposit database unavailable. Check migration 004_deposits.sql.', headers=HEADERS)


def missing():
    return HTTPException(404, 'Deposit not found', headers=HEADERS)


@router.get('', response_model=list[Deposit])
def list_deposits(response: Response):
    # Read-only: kunin ang saved deposits, newest date muna.
    response.headers.update(HEADERS)
    try:
        with get_engine().connect() as db:
            return db.execute(text('SELECT * FROM portfolio.deposits ORDER BY date DESC, id')).mappings().all()
    except (SQLAlchemyError, ValueError):
        raise db_error() from None


def save_deposit(body: DepositInput, deposit_id: UUID | None = None):
    # Shared flow: walang ID para sa bagong deposit; may ID para sa edit.
    try:
        old = None
        if deposit_id is not None:
            with get_engine().connect() as db:
                old = db.execute(text('SELECT * FROM portfolio.deposits WHERE id = :id'), {'id': deposit_id}).mappings().one_or_none()
            if old is None:
                raise missing()
        # Kapag amount lang ang in-edit, gamitin ulit ang dating rate. Kapag date ang nagbago, kumuha ng bagong rate.
        fx_day, rate = (old['fx_date'], old['usd_php']) if old is not None and old['date'] == body.date else historical_rate(body.date)
        # PHP ÷ pesos per dollar = estimated USD. I-round sa cents gamit ang Decimal.
        fields = dict(body.model_dump(), id=deposit_id or uuid4(), fx_date=fx_day, usd_php=rate,
                      amount_usd=(body.amount_php / rate).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
        with get_engine().begin() as db:
            if deposit_id is None:
                query = 'INSERT INTO portfolio.deposits (id,date,amount_php,usd_php,fx_date,amount_usd) VALUES (:id,:date,:amount_php,:usd_php,:fx_date,:amount_usd) RETURNING *'
            else:
                # Iwas overwrite kung may nagbago sa date o amount habang nagpoproseso ang edit.
                query = 'UPDATE portfolio.deposits SET date=:date,amount_php=:amount_php,usd_php=:usd_php,fx_date=:fx_date,amount_usd=:amount_usd WHERE id=:id AND date=:old_date AND amount_php=:old_amount RETURNING *'
                fields.update(old_date=old['date'], old_amount=old['amount_php'])
            result = db.execute(text(query), fields).mappings().one_or_none()
            if result is None:
                raise HTTPException(409, 'Deposit changed. Reload the list and try again.', headers=HEADERS)
            return result
    except (SQLAlchemyError, ValueError):
        raise db_error() from None


@router.post('', status_code=201, response_model=Deposit)
def create_deposit(body: DepositInput, response: Response):
    response.headers.update(HEADERS)
    return save_deposit(body)


@router.put('/{deposit_id}', response_model=Deposit)
def edit_deposit(deposit_id: UUID, body: DepositInput, response: Response):
    response.headers.update(HEADERS)
    return save_deposit(body, deposit_id)


@router.delete('/{deposit_id}', status_code=204)
def delete_deposit(deposit_id: UUID):
    # Isang record lang ang dine-delete gamit ang ID; 404 kapag wala na ito.
    try:
        with get_engine().begin() as db:
            if not db.execute(text('DELETE FROM portfolio.deposits WHERE id=:id'), {'id': deposit_id}).rowcount:
                raise missing()
        return Response(status_code=204, headers=HEADERS)
    except (SQLAlchemyError, ValueError):
        raise db_error() from None
