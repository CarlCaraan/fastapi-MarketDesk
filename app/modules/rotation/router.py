from fastapi import APIRouter, Depends, HTTPException, Response

from app.modules.auth.dependencies import HEADERS, require_local_session
from . import service

router = APIRouter(prefix='/api/v1/rotation', tags=['rotation'], dependencies=[Depends(require_local_session)])


@router.get('')
def get_rotation(response: Response):
    response.headers.update(HEADERS)
    try:
        return service.load_rotation()
    except service.RotationUnavailable:
        raise HTTPException(503, 'Market prices unavailable', headers=HEADERS) from None
