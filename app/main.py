from fastapi import FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_engine
from app.modules.auth.router import router as auth_router
from app.modules.reports.router import router as reports_router
from app.modules.portfolio.router import router as portfolio_router
from app.modules.quotes.router import router as quotes_router
from app.modules.portfolio.deposits.router import router as deposits_router
from app.modules.expenses.router import router as expenses_router
from app.modules.portfolio.withdrawals.router import router as withdrawals_router
from app.modules.market_emailer.router import router as market_emailer_router
from app.modules.watchlist.router import router as watchlist_router
from app.modules.news.router import router as news_router
from app.modules.technical_analysis.router import router as technical_analysis_router
from app.modules.research.router import router as research_router
from app.modules.rotation.router import router as rotation_router
from app.modules.settings.router import router as settings_router
from app.modules.sync.router import router as sync_router
from app.modules.news.saved import router as saved_news_router

APP_VERSION = "2.11.0"

# Gumawa ng FastAPI app, tapos ikabit ang routes ng bawat feature.
app = FastAPI(title="Market Desk API", version=APP_VERSION)
app.include_router(auth_router)
app.include_router(reports_router)
app.include_router(portfolio_router)
app.include_router(quotes_router)
app.include_router(deposits_router)
app.include_router(expenses_router)
app.include_router(withdrawals_router)
app.include_router(market_emailer_router)
app.include_router(watchlist_router)
app.include_router(news_router)
app.include_router(technical_analysis_router)
app.include_router(research_router)
app.include_router(rotation_router)
app.include_router(settings_router)
app.include_router(sync_router)
app.include_router(saved_news_router)


@app.get("/health")
def health_check():
    """Sinasagot kung buhay ang API; hindi nito kailangan ang database."""
    return {"status": "ok", "service": "marketdesk-api"}


@app.get("/health/db", responses={503: {"description": "Database unavailable"}})
def database_health_check():
    """Subukan ang DB connection gamit ang read-only query, hindi migration."""
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
    except (ValueError, SQLAlchemyError):
        raise HTTPException(status_code=503, detail="Database unavailable") from None
    return {"status": "ok", "database": "connected"}
