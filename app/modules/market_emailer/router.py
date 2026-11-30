from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import SQLAlchemyError

from app.modules.auth.dependencies import HEADERS, require_local_session
from . import service
from .schemas import EmailerSettings

router = APIRouter(prefix='/api/v1/market-emailer', tags=['market-emailer'], dependencies=[Depends(require_local_session)])


@router.get('/settings', response_model=EmailerSettings | None)
def get_settings(response: Response):
    response.headers.update(HEADERS)
    try:
        return service.load_settings()
    except (SQLAlchemyError, ValueError):
        raise HTTPException(503, 'Email settings unavailable. Check migration 008.', headers=HEADERS) from None


@router.put('/settings', response_model=EmailerSettings)
def put_settings(settings: EmailerSettings, response: Response):
    response.headers.update(HEADERS)
    try:
        return service.save_settings(settings)
    except (SQLAlchemyError, ValueError):
        raise HTTPException(503, 'Could not save email settings. Check migration 008.', headers=HEADERS) from None
