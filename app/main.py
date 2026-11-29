from fastapi import FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_engine
from app.modules.auth.router import router as auth_router
from app.modules.reports.router import router as reports_router

APP_VERSION = "0.1.0"

app = FastAPI(title="Market Desk API", version=APP_VERSION)
app.include_router(auth_router)
app.include_router(reports_router)


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "marketdesk-api"}


@app.get("/health/db", responses={503: {"description": "Database unavailable"}})
def database_health_check():
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
    except (ValueError, SQLAlchemyError):
        raise HTTPException(status_code=503, detail="Database unavailable") from None
    return {"status": "ok", "database": "connected"}
