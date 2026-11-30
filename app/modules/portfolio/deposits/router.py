from uuid import UUID

from fastapi import APIRouter, Depends, Response

from app.modules.auth.dependencies import HEADERS, require_local_session
from . import service
from .schemas import Deposit, DepositInput


# Lahat ng deposit routes ay para lang sa signed-in na local browser.
router = APIRouter(prefix='/api/v1/deposits', tags=['deposits'], dependencies=[Depends(require_local_session)])


@router.get('', response_model=list[Deposit])
def list_deposits(response: Response):
    response.headers.update(HEADERS)
    return service.list_deposits()


@router.post('', status_code=201, response_model=Deposit)
def create_deposit(body: DepositInput, response: Response):
    response.headers.update(HEADERS)
    return service.save_deposit(body)


@router.put('/{deposit_id}', response_model=Deposit)
def edit_deposit(deposit_id: UUID, body: DepositInput, response: Response):
    response.headers.update(HEADERS)
    return service.save_deposit(body, deposit_id)


@router.delete('/{deposit_id}', status_code=204)
def delete_deposit(deposit_id: UUID):
    service.delete_deposit(deposit_id)
    return Response(status_code=204, headers=HEADERS)
