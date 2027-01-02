"""News that the owner keeps. It was in the browser before, where it could not sync or be backed up."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_engine
from app.modules.auth.dependencies import HEADERS, require_local_session

COLUMNS = 'url, title, source, published_at, summary'


class SavedArticle(BaseModel, extra='forbid'):
    url: str = Field(min_length=1, max_length=4096, pattern=r'^https?://[^\x00]+$')
    title: str = Field(min_length=1, max_length=2000, pattern=r'^[^\x00]+$')
    source: str = Field(min_length=1, max_length=500, pattern=r'^[^\x00]+$')
    published_at: AwareDatetime
    summary: str = Field(max_length=20_000, pattern=r'^[^\x00]*$')


class SavedUrl(BaseModel, extra='forbid'):
    url: str = Field(min_length=1, max_length=4096, pattern=r'^[^\x00]+$')


def no_store(response: Response):
    response.headers.update(HEADERS)


router = APIRouter(prefix='/api/v1/news/saved', tags=['news'],
                   dependencies=[Depends(require_local_session), Depends(no_store)])


def _run(statement, rows=None):
    try:
        with get_engine().begin() as db:
            result = db.execute(text(statement), rows)
            return result.mappings().all() if result.returns_rows else None
    except (ValueError, SQLAlchemyError):
        raise HTTPException(503, 'Saved news unavailable. Check migration 017_drive_sync.sql.', headers=HEADERS) from None


@router.get('', response_model=list[SavedArticle])
def list_saved():
    return _run(f'SELECT {COLUMNS} FROM settings.saved_news ORDER BY saved_at DESC, url')


@router.post('', status_code=204)
def save(articles: list[SavedArticle]):
    """One article, or all that an older version kept in the browser, with the newest first."""
    if len(articles) > 1000:
        raise HTTPException(422, 'Too many articles', headers=HEADERS)
    if articles:
        rows = [dict(article.model_dump(), age=index) for index, article in enumerate(articles)]
        _run(f'''INSERT INTO settings.saved_news ({COLUMNS}, saved_at)
                 VALUES (:url, :title, :source, :published_at, :summary, now() - :age * interval '1 second')
                 ON CONFLICT (url) DO NOTHING''', rows)
    return Response(status_code=204, headers=HEADERS)


@router.delete('', status_code=204)
def remove(body: SavedUrl):
    _run('DELETE FROM settings.saved_news WHERE url = :url', {'url': body.url})
    return Response(status_code=204, headers=HEADERS)
