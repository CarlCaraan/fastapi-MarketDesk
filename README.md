# MarketDesk Backend

![Python](docs/badges/python.svg)
![FastAPI](docs/badges/fastapi.svg)
![PostgreSQL](docs/badges/postgresql.svg)
![SQLAlchemy](docs/badges/sqlalchemy.svg)

MarketDesk’s API supports local workspace access today and is designed to support stock market research, investment tracking, portfolio calculations, and LLM-assisted analysis. It does not execute trades. See the [React frontend](https://github.com/CarlCaraan/reactjs-MarketDesk).

## Tech stack

Badge logos from [Simple Icons](https://simpleicons.org/).

| Technology | Verified local version | Purpose |
| --- | --- | --- |
| Python / FastAPI / Uvicorn | 3.14.10 / 0.165.0 / 0.55.0 | Runtime, REST API, and local server |
| Pydantic | 2.14.4 | Request and response validation |
| PostgreSQL / pgAdmin 4 | 18.7 / — | Database and local administration |
| SQLAlchemy / Psycopg | 2.1.9 / 3.3.9 | Database access and PostgreSQL driver |
| python-dotenv | 1.2.4 | Local environment configuration |
| argon2-cffi | 25.1.0 | Argon2id PIN hashing and verification |
| unittest / HTTPX2 | stdlib / 2.16.2 | API tests; database integration tests use a disposable PostgreSQL instance |
| Git / GitHub | 2.56.1 / — | Source control and version tags |

**Planned:** Alembic for managed migrations and Ollama for local LLM workflows. They are not integrated into MarketDesk yet.

## Architecture and authentication

Feature-based modular monolith: routers and Pydantic schemas handle HTTP, services enforce rules, and repositories run SQL through SQLAlchemy. The first feature is `app/modules/auth/`; shared database setup lives in `app/core/`.

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | API liveness |
| `GET /health/db` | Read-only PostgreSQL connection check |
| `POST /api/v1/auth/unlock` | Verify a six-digit PIN and issue an HttpOnly session cookie |
| `GET /api/v1/auth/session` | Validate the active session |
| `POST /api/v1/auth/logout` | Revoke the session |
| `GET /docs` | Interactive OpenAPI documentation |

The owner row lives in `public.users`. The PIN is stored as an Argon2id hash, and PostgreSQL stores the attempt counter and session-token hashes. Five incorrect PIN attempts trigger a five-minute cooldown; a session lasts eight hours. The cookie uses `SameSite=Strict` and `Secure` over HTTPS. This PIN gate is intended for localhost only.

## Run locally (Windows Command Prompt)

Prerequisites: PostgreSQL with a `marketdesk` database, a `marketdesk_app` runtime role, and the owner table `public.users`. Run [`sql/001_auth.sql`](sql/001_auth.sql) as `postgres` against that database to add the auth tables and grants. If the owner record is missing, run `setup_pin.py` locally after installing requirements; do not rerun it to change an existing PIN.

```cmd
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

If you do not already have `.env`, copy `.env.example` to `.env` and fill in the **database role password**, not your PIN. Keep `.env` out of Git. Then start the API:

```cmd
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --port 8000
```

Verify [API health](http://127.0.0.1:8000/health), [database health](http://127.0.0.1:8000/health/db), and [API docs](http://127.0.0.1:8000/docs). For tests, install `requirements-dev.txt` and run `.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v`. Only enable integration-test flags against a disposable test database.

## Local Gotrade reports

In the signed-in frontend, choose **Portfolio → Open reports folder** to open `BackEnd/local_reports/` in Windows File Explorer. Paste report PDFs there manually. The folder is created if absent and ignored by Git. The localhost-only endpoint opens this fixed directory; it does not serve, upload, parse, or import documents. Do not expose this desktop integration through a public proxy.

## Version 0.1.0 — Change Notes

**Development baseline**, not a published release. `APP_VERSION` is defined in `app/main.py` and exposed through OpenAPI.

| Area | Change notes | Verification |
| --- | --- | --- |
| API | Feature-based structure, health endpoints, and PostgreSQL configuration | API tests passed |
| Database | Scoped app role, existing single-owner row, and separate attempt and session tables | Schema verified locally |
| Authentication | Local PIN bootstrap, Argon2id, database-backed cooldown, HttpOnly session, refresh and logout support | API and browser flow tested against temporary PostgreSQL |
| Portfolio / AI | Transaction CRUD, stock news, LLM-assisted research, and learning goals are not implemented yet | Planned |

Use `MAJOR.MINOR.PATCH` for app metadata and `vMAJOR.MINOR.PATCH` for verified release tags. Frontend and backend releases are independent.
