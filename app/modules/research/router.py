from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError

from app.modules.auth.dependencies import HEADERS, require_local_session
from app.modules.portfolio.service import snapshot
from app.modules.watchlist.service import load_watchlist
from .evidence import catalysts
from .chart import chart_market_data, chart_review
from .evidence import fund_evidence, fundamentals
from .models import service


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(422, 'Invalid research request', headers=HEADERS) from None

        return handle


# Kailangan ng valid local session bago makapasok sa alinmang research endpoint.
router = APIRouter(prefix='/api/v1/research', tags=['research'], route_class=PrivateRoute,
                   dependencies=[Depends(require_local_session)])


@router.get('/fundamentals')
def review_fundamentals(response: Response, ticker: str = Query(pattern=r'^[A-Z][A-Z0-9.-]{0,11}$')):
    response.headers.update(HEADERS)
    try:
        group_for(ticker)
    except SQLAlchemyError:
        raise HTTPException(503, 'Research sources unavailable', headers=HEADERS) from None
    return {'ticker': ticker, **fundamentals.load_fundamentals(ticker)}


@router.get('/fund-evidence')
def review_fund_evidence(response: Response, ticker: str = Query(pattern=r'^[A-Z][A-Z0-9.-]{0,11}$')):
    response.headers.update(HEADERS)
    try:
        group_for(ticker)
    except SQLAlchemyError:
        raise HTTPException(503, 'Research sources unavailable', headers=HEADERS) from None
    return fund_evidence.load_fund_evidence(ticker)


@router.get('/catalysts')
def review_catalysts(response: Response, ticker: str = Query(pattern=r'^[A-Z][A-Z0-9.-]{0,11}$')):
    response.headers.update(HEADERS)
    try:
        group_for(ticker)
    except SQLAlchemyError:
        raise HTTPException(503, 'Research sources unavailable', headers=HEADERS) from None
    return {'ticker': ticker, **catalysts.load_catalysts(ticker)}


@router.get('/daily')
def review_daily(response: Response, ticker: str = Query(pattern=r'^[A-Z][A-Z0-9.-]{0,11}$')):
    response.headers.update(HEADERS)
    try:
        group_for(ticker)
    except SQLAlchemyError:
        raise HTTPException(503, 'Research sources unavailable', headers=HEADERS) from None
    return {'ticker': ticker, 'market_data': chart_market_data.market_data_check(ticker)}


def group_for(ticker):
    if any(row.symbol == ticker and row.shares > 0 for row in snapshot().holdings):
        return 'Current Holdings'
    if ticker in load_watchlist():
        return 'Watchlist'
    raise HTTPException(422, 'Choose a ticker from Holdings or Watchlist', headers=HEADERS)


@router.post('/generate', max_body_size=2 * 1024**2)
def generate(body: service.ResearchInput, response: Response):
    """Legacy readiness formula, retained for rollback and comparison."""
    return run_research(body, response, service.generate)


# Dito tumatawag ang Generate button: POST /api/v1/research/chart-review.
# May 2 MiB na limit ang buong request para hindi sobrang laki ng screenshot payload.
@router.post('/chart-review', max_body_size=2 * 1024**2)
def review_chart(body: chart_review.ChartReviewInput, response: Response):
    # FastAPI ang unang nagva-validate ng ticker, image, at chart range gamit ang input schema.
    # Ipinapasa ang chart_review.review bilang function; tatawagin lang ito pagkatapos ng checks sa ibaba.
    return run_research(body, response, chart_review.review)


def run_research(body, response: Response, generate_result):
    response.headers.update(HEADERS)
    try:
        # I-check muna kung valid na image ang ipinasa bago kumuha ng data o tumawag sa AI.
        service.check_chart(body)
    except ValueError:
        raise HTTPException(422, 'Invalid chart image', headers=HEADERS) from None
    try:
        # Current Holdings ang priority kung nasa holdings at watchlist ang ticker.
        group = group_for(body.ticker)
        # Para sa chart-review, dito na papasok sa chart_review.review():
        # gamitin ang local Ollama para basahin ang ticker sa screenshot,
        # tapos i-review ang chart kasama ang nakuhang patterns at news.
        return generate_result(body, group)
    except chart_review.ChartTickerError as error:
        raise HTTPException(422, str(error), headers=HEADERS) from None
    except service.ResearchUnavailable as error:
        raise HTTPException(503, str(error), headers=HEADERS) from None
    except (SQLAlchemyError, ValueError):
        raise HTTPException(503, 'Research sources unavailable', headers=HEADERS) from None