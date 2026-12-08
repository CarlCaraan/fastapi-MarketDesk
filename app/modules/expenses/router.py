from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.modules.auth.dependencies import HEADERS, require_local_session
from . import service
from .schemas import Expense, ExpenseInput


router = APIRouter(prefix='/api/v1/expenses', tags=['expenses'], dependencies=[Depends(require_local_session)])


@router.get('', response_model=list[Expense])
def list_expenses(response: Response, month: Annotated[str, Query(pattern=r'^[0-9]{4}-(0[1-9]|1[0-2])$')]):
    try:
        first = date.fromisoformat(f'{month}-01')
    except ValueError:
        raise HTTPException(422, 'Enter a month as YYYY-MM', headers=HEADERS) from None
    response.headers.update(HEADERS)
    return service.list_expenses(first)


@router.post('', status_code=201, response_model=Expense)
def create_expense(body: ExpenseInput, response: Response):
    response.headers.update(HEADERS)
    return service.create_expense(body)


@router.put('/{expense_id}', response_model=Expense)
def update_expense(expense_id: UUID, body: ExpenseInput, response: Response):
    response.headers.update(HEADERS)
    return service.update_expense(expense_id, body)


@router.delete('/{expense_id}', status_code=204)
def delete_expense(expense_id: UUID):
    service.delete_expense(expense_id)
    return Response(status_code=204, headers=HEADERS)
