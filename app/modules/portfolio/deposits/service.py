import json
from datetime import date, timedelta
from decimal import Decimal, DecimalException, ROUND_HALF_UP
from urllib.request import urlopen
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_engine
from app.modules.auth.dependencies import HEADERS
from .schemas import DepositInput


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


def list_deposits():
    # Read-only: kunin ang saved deposits, newest date muna.
    try:
        with get_engine().connect() as db:
            return db.execute(text('SELECT * FROM portfolio.deposits ORDER BY date DESC, id')).mappings().all()
    except (SQLAlchemyError, ValueError):
        raise db_error() from None


def delete_deposit(deposit_id: UUID):
    # Isang record lang ang dine-delete gamit ang ID; 404 kapag wala na ito.
    try:
        with get_engine().begin() as db:
            if not db.execute(text('DELETE FROM portfolio.deposits WHERE id=:id'), {'id': deposit_id}).rowcount:
                raise missing()
    except (SQLAlchemyError, ValueError):
        raise db_error() from None
