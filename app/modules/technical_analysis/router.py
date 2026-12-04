from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError

from app.modules.auth.dependencies import HEADERS, require_local_session
from . import service
from .defaults import SystemDefaultPatternError
from .images import validate_image
from .schemas import Pattern, PatternInput

MAX_REQUEST_BYTES = 2 * 1024**2


class PatternRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def private_response(request: Request):
            try:
                response = await handle(request)
            except RequestValidationError:
                # Never echo submitted chart images or notes in validation responses.
                raise HTTPException(422, 'Invalid pattern request', headers=HEADERS) from None
            except (SQLAlchemyError, ValueError):
                raise HTTPException(503, 'Technical analysis unavailable', headers=HEADERS) from None
            except SystemDefaultPatternError:
                raise HTTPException(403, 'System default patterns are read-only', headers=HEADERS) from None
            response.headers.update(HEADERS)
            return response

        return private_response


def require_valid_image(image: str) -> None:
    try:
        validate_image(image)
    except ValueError as error:
        raise HTTPException(422, str(error), headers=HEADERS) from None


router = APIRouter(
    prefix='/api/v1/technical-analysis/patterns',
    tags=['technical-analysis'],
    dependencies=[Depends(require_local_session)],
    route_class=PatternRoute,
)


@router.get('', response_model=list[Pattern])
def list_patterns():
    return service.list_patterns()


@router.post('', response_model=Pattern, status_code=201, max_body_size=MAX_REQUEST_BYTES)
def create_pattern(body: PatternInput):
    require_valid_image(body.image)
    return service.create_pattern(body)


@router.put('/{pattern_id}', response_model=Pattern, max_body_size=MAX_REQUEST_BYTES)
def update_pattern(pattern_id: UUID, body: PatternInput):
    require_valid_image(body.image)
    pattern = service.update_pattern(pattern_id, body)
    if pattern is None:
        raise HTTPException(404, 'Pattern not found', headers=HEADERS)
    return pattern


@router.delete('/{pattern_id}', status_code=204)
def delete_pattern(pattern_id: UUID):
    if not service.delete_pattern(pattern_id):
        raise HTTPException(404, 'Pattern not found', headers=HEADERS)
    return Response(status_code=204)
