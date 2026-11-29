# MarketDesk Backend

MarketDesk’s API is designed to support investment tracking, portfolio calculations, stock news, and AI-assisted research and learning goals. It does not execute trades.

**Current stack:** Python, FastAPI, Uvicorn, PostgreSQL, SQLAlchemy, and Psycopg.  
**Planned:** Alembic and Ollama.

**Version:** `0.1.0` — see `APP_VERSION` in `main.py` and the API version in `/docs`.

**Status:** API starter with `/health`, a PostgreSQL check at `/health/db`, and interactive docs at `/docs`.

## Local setup (Windows Command Prompt)

```cmd
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --port 8000
```

Before starting Uvicorn, fill in `DB_PASSWORD` in `.env` with the PostgreSQL app role password, not the app PIN. Keep `.env` local. `/health/db` runs a read-only `SELECT 1`; it does not create tables or authenticate app users.

[Frontend repository](https://github.com/CarlCaraan/reactjs-MarketDesk)
