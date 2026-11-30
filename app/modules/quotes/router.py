from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app.modules.auth.dependencies import HEADERS, require_local_session
from .service import QuoteKind, get_daily_quote

router = APIRouter(prefix='/api/v1/daily-quote', tags=['quotes'])


class QuoteResponse(BaseModel):
    text: str
    source: str


@router.get('/{kind}', response_model=QuoteResponse, dependencies=[Depends(require_local_session)])
def daily_quote(kind: QuoteKind, response: Response):
    response.headers.update(HEADERS)
    try:
        return get_daily_quote(kind)
    except (OSError, ValueError):
        raise HTTPException(503, 'Quote provider unavailable', headers=HEADERS) from None
