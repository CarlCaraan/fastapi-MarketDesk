from calendar import monthrange
from datetime import date, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_engine
from app.modules.auth.dependencies import HEADERS
from .schemas import ExpenseInput, Repeat


MONTH_STEPS = {'monthly': 1, 'quarterly': 3, 'yearly': 12}
DAY_STEPS = {'daily': 1, 'weekly': 7}


def db_error():
    return HTTPException(503, 'Expense database unavailable. Check migration 012_expenses.sql.', headers=HEADERS)


def first_expense_date(body: ExpenseInput) -> date:
    first_occurrence = body.date
    if body.repeat == 'semimonthly':
        first_occurrence = body.date.replace(day=15 if body.date.day <= 15 else monthrange(body.date.year, body.date.month)[1])
        if body.end_date is not None and body.end_date < first_occurrence:
            raise HTTPException(422, 'End date must be on or after the first cutoff.', headers=HEADERS)
    return first_occurrence


def create_expense(body: ExpenseInput):
    first_occurrence = first_expense_date(body)
    try:
        with get_engine().begin() as db:
            row = db.execute(text('''
                INSERT INTO portfolio.expenses (id, start_date, description, amount, category, repeat, end_date)
                VALUES (:id, :date, :description, :amount, :category, :repeat, :end_date)
                RETURNING id, start_date, description, amount, category, repeat, end_date
            '''), dict(body.model_dump(), id=uuid4())).mappings().one()
            return dict(row, date=first_occurrence)
    except (SQLAlchemyError, ValueError):
        raise db_error() from None


def update_expense(expense_id: UUID, body: ExpenseInput):
    first_occurrence = first_expense_date(body)
    try:
        with get_engine().begin() as db:
            row = db.execute(text('''
                UPDATE portfolio.expenses
                SET start_date = :date, description = :description, amount = :amount,
                    category = :category, repeat = :repeat, end_date = :end_date
                WHERE id = :id
                RETURNING id, start_date, description, amount, category, repeat, end_date
            '''), dict(body.model_dump(), id=expense_id)).mappings().one_or_none()
            if row is None:
                raise HTTPException(404, 'Expense not found', headers=HEADERS)
            return dict(row, date=first_occurrence)
    except (SQLAlchemyError, ValueError):
        raise db_error() from None


def occurrence_dates(start: date, end: date | None, repeat: Repeat, first: date, last: date):
    lower = max(start, first)
    upper = min(end, last) if end is not None else last
    if lower > upper:
        return
    if repeat in DAY_STEPS:
        step = DAY_STEPS[repeat]
        # Jump to the first matching day in the requested window.
        offset = (start - lower).days % step
        for days in range(offset, (upper - lower).days + 1, step):
            yield lower + timedelta(days=days)
    elif repeat == 'semimonthly':
        for day in (first.replace(day=15), last):
            if lower <= day <= upper:
                yield day
    elif repeat in MONTH_STEPS:
        offset = (first.year - start.year) * 12 + first.month - start.month
        if offset % MONTH_STEPS[repeat] == 0:
            # Always clamp the original day, not the previous occurrence's day.
            day = first.replace(day=min(start.day, last.day))
            if lower <= day <= upper:
                yield day
    elif lower <= start <= upper:
        yield start


def list_expenses(first: date):
    last = first.replace(day=monthrange(first.year, first.month)[1])
    try:
        with get_engine().connect() as db:
            rows = db.execute(text('''
                SELECT id, start_date, description, amount, category, repeat, end_date
                FROM portfolio.expenses
                WHERE start_date <= :last
                  AND (end_date IS NULL OR end_date >= :first)
                  AND (repeat <> 'none' OR start_date >= :first)
            '''), {'first': first, 'last': last}).mappings().all()
    except (SQLAlchemyError, ValueError):
        raise db_error() from None
    occurrences = (
        dict(row, date=day)
        for row in rows
        for day in occurrence_dates(row['start_date'], row['end_date'], row['repeat'], first, last)
    )
    return sorted(occurrences, key=lambda item: (item['date'], item['id']))


def delete_expense(expense_id: UUID):
    try:
        with get_engine().begin() as db:
            if not db.execute(text('DELETE FROM portfolio.expenses WHERE id = :id'), {'id': expense_id}).rowcount:
                raise HTTPException(404, 'Expense not found', headers=HEADERS)
    except (SQLAlchemyError, ValueError):
        raise db_error() from None
