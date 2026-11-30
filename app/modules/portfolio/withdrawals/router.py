from uuid import UUID

from fastapi import APIRouter, Depends, Response

from app.modules.auth.dependencies import HEADERS, require_local_session
from . import service
from .schemas import AccountValue, NewWithdrawal, Withdrawal, WithdrawalInput


# Lahat ng withdrawal endpoints ay para lang sa naka-sign in na local user.
router = APIRouter(prefix='/api/v1/withdrawals', tags=['withdrawals'], dependencies=[Depends(require_local_session)])


@router.get('/account-value', response_model=AccountValue | None)
def get_account_value(response: Response):
    response.headers.update(HEADERS)
    return service.get_account_value()


@router.put('/account-value', response_model=AccountValue)
def save_account_value(body: AccountValue, response: Response):
    response.headers.update(HEADERS)
    return service.replace_account_value(body)


@router.delete('/account-value', status_code=204)
def clear_account_value():
    service.replace_account_value(None)
    return Response(status_code=204, headers=HEADERS)


@router.get('', response_model=list[Withdrawal])
def list_withdrawals(response: Response):
    response.headers.update(HEADERS)
    return service.list_withdrawals()


@router.post('', status_code=201, response_model=Withdrawal)
def create_withdrawal(body: NewWithdrawal, response: Response):
    # Gumawa ng record na may sariling ID at ibalik ito sa frontend.
    response.headers.update(HEADERS)
    return service.add_withdrawal(body)


@router.put('/{withdrawal_id}', response_model=Withdrawal)
def edit_withdrawal(withdrawal_id: UUID, body: WithdrawalInput, response: Response):
    # Palitan ang date at USD amount ng record na may matching ID.
    response.headers.update(HEADERS)
    return service.edit_withdrawal(withdrawal_id, body)


@router.delete('/{withdrawal_id}', status_code=204)
def delete_withdrawal(withdrawal_id: UUID):
    # Burahin ang local record at magbalik ng 204 na walang response body.

    service.delete_withdrawal(withdrawal_id)
    return Response(status_code=204, headers=HEADERS)
