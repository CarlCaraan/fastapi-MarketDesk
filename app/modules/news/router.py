from datetime import date, datetime
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from app.modules.auth.dependencies import HEADERS, require_local_session
from . import analysis, service

router = APIRouter(prefix='/api/v1/news', tags=['news'], dependencies=[Depends(require_local_session)])
TICKER_PATTERN = r'^(?:[A-Za-z0-9][A-Za-z0-9.-]{0,14})?$'


class AnalyzeNewsInput(BaseModel, extra='forbid'):
    url: str = Field(min_length=1, max_length=4096)
    ticker: str = Field(default='', pattern=TICKER_PATTERN)
    symbols: str = Field(default='', max_length=800)


class NewsEvidence(BaseModel):
    title: str
    publisher: str
    url: str
    quote: str
    published_at: datetime | date
    kind: Literal['aggregator_headline', 'publisher_headline', 'publisher_excerpt', 'primary_source']


class NewsCompany(BaseModel):
    ticker: str
    relevance: Literal['direct', 'indirect', 'mentioned']
    reason: str


class NewsHorizon(BaseModel):
    term: Literal['short', 'medium', 'long']
    reason: str


class NewsObservation(BaseModel):
    ticker: str
    source: str
    publication_at: datetime
    start_at: datetime
    end_at: datetime
    start_price: float
    end_price: float
    change_pct: float
    volume: int | None
    baseline_volume: float | None
    relative_volume: float | None


class NewsReaction(BaseModel):
    observed: str | None
    possible: str | None
    observed_reason: str | None
    possible_reason: str | None
    observation: NewsObservation | None


class NewsAcquisition(BaseModel):
    buyer: str
    buyer_ticker: str
    target: str
    target_ticker: str | None
    status: Literal['agreed', 'completed']
    deal_price: str | None
    source_index: int = Field(ge=1)


class NewsAnalysisResponse(BaseModel):
    evidence_status: Literal['single_report', 'primary_source', 'corroborated', 'conflicting', 'insufficient']
    evidence: list[NewsEvidence]
    companies: list[NewsCompany]
    horizons: list[NewsHorizon]
    interpretation: str | None
    reaction: NewsReaction
    analysis_status: Literal['available', 'limited', 'unavailable']
    acquisition: NewsAcquisition | None = None


def parse_symbols(symbols):
    tickers = sorted(set(symbols.upper().split(','))) if symbols else []
    if len(tickers) > 50 or any(not re.fullmatch(r'[A-Z0-9][A-Z0-9.-]{0,14}', symbol) for symbol in tickers):
        raise HTTPException(422, 'Invalid news tickers.', headers=HEADERS)
    return tuple(tickers)


@router.get('')
def get_news(response: Response, symbols: str = Query('', max_length=800),
             ticker: str = Query('', pattern=TICKER_PATTERN)):
    response.headers.update(HEADERS)
    return service.snapshot(parse_symbols(symbols), ticker.upper())


@router.post('/analyze', response_model=NewsAnalysisResponse)
def analyze_news(body: AnalyzeNewsInput, response: Response):
    _, rows, _ = service.current_rows(parse_symbols(body.symbols), body.ticker.upper())
    matches = [row for row in rows if row['url'] == body.url]
    if not matches:
        raise HTTPException(404, 'Article is no longer in the current news feed.', headers=HEADERS)
    response.headers.update(HEADERS)
    return analysis.analyze(max(matches, key=lambda row: (row['published_at'], bool(row['summary']))), rows)