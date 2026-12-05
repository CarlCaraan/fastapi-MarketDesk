# MarketDesk Backend

![Python](docs/badges/python.svg)
![FastAPI](docs/badges/fastapi.svg)
![PostgreSQL](docs/badges/postgresql.svg)
![SQLAlchemy](docs/badges/sqlalchemy.svg)

MarketDesk’s local API handles stock news, watchlists, Gotrade PDF imports, portfolio calculations, and chart research powered by local retrieval-augmented generation (RAG). It does not execute trades. See the [React frontend](https://github.com/CarlCaraan/reactjs-MarketDesk).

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
| pdfplumber | 0.11.11 | Extract trade rows from supported Gotrade PDF layouts |
| Pillow | 13.0.0 | Validate uploaded technical-analysis chart images |
| urllib.request | Python stdlib | Fetch public data and call the local Ollama API |
| Ollama / Qwen | 0.40.21 / `qwen3.5:9b-q4_K_M` | Local text and image inference for chart research |
| unittest / HTTPX2 | stdlib / 2.16.2 | API tests; database integration tests use a disposable PostgreSQL instance |
| Git / GitHub | 2.56.1 / — | Source control and version tags |

Database changes are managed with numbered SQL scripts in [`sql/`](sql/); Alembic is not integrated.

## Architecture and authentication

Feature-based modular monolith: routers and Pydantic schemas handle HTTP, services enforce rules, and SQLAlchemy connects to PostgreSQL. Shared database setup lives in [`app/core/database.py`](app/core/database.py).

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | API liveness |
| `GET /health/db` | Read-only PostgreSQL connection check |
| `GET /api/v1/auth/setup-status`, `POST /api/v1/auth/setup` | Check first-run status and create the local owner |
| `PATCH /api/v1/auth/profile` | Update the signed-in owner's display name |
| `POST /api/v1/auth/unlock` | Verify a six-digit PIN and issue an HttpOnly session cookie |
| `GET /api/v1/auth/session` | Validate the active session |
| `POST /api/v1/auth/change-pin` | Verify the current PIN, save a new hash, and revoke all sessions (signed-in local browser only) |
| `POST /api/v1/auth/logout` | Revoke the session |
| `POST /api/v1/reports/open-folder` | Open the fixed local reports folder in Windows Explorer |
| `POST /api/v1/reports/preview` | Scan and validate PDFs without saving trades |
| `POST /api/v1/reports/import` | Re-scan PDFs and save ready trades without duplicates |
| `GET /api/v1/reports/history` | List saved scan and import events, newest first |
| `GET /api/v1/portfolio` | Return saved trades, share balances, fees, and net cash history |
| `GET /api/v1/news` | Recent RSS headlines, optionally filtered by ticker |
| `GET`, `PUT /api/v1/market-emailer/watchlist` | Read or save the watchlist; writes allow up to five unique tickers |
| `POST /api/v1/research/chart-review` | Review a screenshot against saved patterns and recent ticker news |
| `POST /api/v1/research/generate` | Legacy daily-candle and readiness analysis; not called by the current UI |
| `GET /api/v1/daily-quote/{kind}` | Fetch a daily quote; `kind` is `bible` or `motivation` |
| `GET`, `POST /api/v1/technical-analysis/patterns` | List saved chart patterns or create one |
| `PUT`, `DELETE /api/v1/technical-analysis/patterns/{id}` | Replace or delete a custom chart pattern |
| `GET /docs` | Interactive OpenAPI documentation |

The owner row lives in `public.users`. The PIN is stored as an Argon2id hash, and PostgreSQL stores the attempt counter and session-token hashes. Five incorrect PIN attempts trigger a five-minute cooldown; a session lasts eight hours. The cookie uses `SameSite=Strict` and `Secure` over HTTPS. This PIN gate is intended for localhost only.

Use **Settings → Change PIN** to change an existing PIN. Wrong current PINs share the same attempt counter as unlock. A successful change signs out every session. If your existing installation does not already have the required column-level UPDATE grants, run [`sql/003_change_pin.sql`](sql/003_change_pin.sql) as a PostgreSQL administrator against `marketdesk`. It does not change the PIN or upgrade the runtime role to a schema owner.

### Reading the Python backend

Start in [`app/main.py`](app/main.py): `include_router(...)` attaches each feature to one FastAPI app. In a feature folder, `router.py` handles HTTP requests, `schemas.py` validates API inputs and shapes outputs, and `service.py` handles business rules and transactions. Auth also has `repository.py` for its PostgreSQL queries.

| Looking for | Start here |
| --- | --- |
| Deposits, PHP-to-USD conversion, and historical FX | [`portfolio/deposits/router.py`](app/modules/portfolio/deposits/router.py) → [`service.py`](app/modules/portfolio/deposits/service.py) |
| Withdrawals and saved Gotrade account value | [`portfolio/withdrawals/router.py`](app/modules/portfolio/withdrawals/router.py) → [`service.py`](app/modules/portfolio/withdrawals/service.py) |
| PIN, sessions, and shared local-browser protection | [`auth/router.py`](app/modules/auth/router.py), [`auth/dependencies.py`](app/modules/auth/dependencies.py) |
| Portfolio summaries and target endpoints | [`portfolio/router.py`](app/modules/portfolio/router.py), [`portfolio/service.py`](app/modules/portfolio/service.py) |
| Gotrade PDF parser | [`reports/preview.py`](app/modules/reports/preview.py) |
| Daily quote providers and cache | [`quotes/service.py`](app/modules/quotes/service.py) |
| Saved ticker watchlist | [`watchlist/router.py`](app/modules/watchlist/router.py), [`schemas.py`](app/modules/watchlist/schemas.py), [`service.py`](app/modules/watchlist/service.py) |
| Market news feed | [`news/router.py`](app/modules/news/router.py), [`service.py`](app/modules/news/service.py) |
| Technical Analysis chart patterns | [`technical_analysis/router.py`](app/modules/technical_analysis/router.py), [`schemas.py`](app/modules/technical_analysis/schemas.py), [`service.py`](app/modules/technical_analysis/service.py) |
| Local RAG chart review | [`research/router.py`](app/modules/research/router.py) → [`chart_review.py`](app/modules/research/chart_review.py) → [`service.py`](app/modules/research/service.py) |

Watchlist has its own module and API docs group. The existing `GET` and `PUT /api/v1/market-emailer/watchlist` URL and stored JSON key are unchanged; no new migration is needed.

Deposits and withdrawals are Portfolio submodules. Their public API paths stay `/api/v1/deposits` and `/api/v1/withdrawals`. For a withdrawal breakpoint, start at `return service.add_withdrawal(body)` in `app/modules/portfolio/withdrawals/router.py`. The linked account-value adjustment runs inside `write_withdrawal` in the adjacent `service.py`.

## Run locally (Windows Command Prompt)

Prerequisites: PostgreSQL with a `marketdesk` database and a `marketdesk_app` runtime role. On a fresh database, apply the SQL files in numerical order starting with [`000_owner.sql`](sql/000_owner.sql) as a database administrator against `marketdesk`, not the default `postgres` database. Leave the owner row empty: the landing page collects a display name, a six-digit PIN, and its confirmation. On an existing installation, apply [`011_owner_profile.sql`](sql/011_owner_profile.sql) to enable display-name edits. This migration does not change the saved owner or PIN.

```cmd
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

If you do not already have `.env`, copy `.env.example` to `.env` and fill in the **database role password**, not your PIN. Keep `.env` out of Git. Then start the API:

```cmd
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

Run these commands from the backend repository. Verify [API health](http://127.0.0.1:8000/health), [database connectivity](http://127.0.0.1:8000/health/db), and [API docs](http://127.0.0.1:8000/docs). The database health check does not verify migrations. Press **Ctrl+C** to stop the API. For tests, install `requirements-dev.txt` and run `.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v`. Only enable integration-test flags against a disposable test database.

## Local Gotrade reports

In the signed-in frontend, choose **Portfolio → Open reports folder** to open `BackEnd/local_reports/` in Windows File Explorer. Paste report PDFs there manually. The folder is created if absent and ignored by Git. The localhost-only endpoint opens this fixed directory; it does not serve or upload documents. **Scan reports** previews every PDF directly in this folder, with any filename and a case-insensitive `.pdf` extension. Each PDF is limited to 5 MiB and 35 pages. The preview checks trade dates, amounts, and duplicate candidates. It records a scan event but does not save any trades or call AI. Do not expose this desktop integration through a public proxy.

### Save trades and load the dashboard

Run [`sql/002_portfolio.sql`](sql/002_portfolio.sql) and then [`sql/009_report_history.sql`](sql/009_report_history.sql) as a database administrator against `marketdesk`. Existing installations with the trades table only need `009` for report history. It adds a history table without modifying existing trades. The app role can select and insert on both tables.

In Portfolio, click **Scan reports → Import ready trades**. The backend re-scans the current folder, saves only validated trades, and skips already stored broker order IDs. Alternatively, run `.\.venv\Scripts\python.exe import_portfolio.py` from the backend to import locally and read back the stored count. PDFs stay local; the API never returns broker order IDs.

`GET /api/v1/reports/history` requires a signed-in local browser and returns an array of `{action, occurred_at, files_scanned, imported}`. Times are ISO 8601 UTC. The file count includes PDFs with warnings or duplicate bytes; the import count includes only newly saved trades. An import records one import event (not a second scan event), even if no new trades were saved.

The Overview derives fees, signed trade cash, and share balances from saved rows. These are scoped to imported reports and do not represent live market value or P&L.

## Deposit ledger

Apply [`sql/004_deposits.sql`](sql/004_deposits.sql) as the database administrator after `002_portfolio.sql`. The runtime role has CRUD access only to the new `portfolio.deposits` table for this feature. `GET` and `POST /api/v1/deposits` list and create deposits; `PUT` and `DELETE /api/v1/deposits/{deposit_id}` edit and remove them. All require a signed-in local browser. The backend requests only historical dates and the currency pair from Frankfurter, then stores the original PHP amount, the reference rate/date, and the estimated USD amount.

## Withdrawals

Apply [`sql/005_withdrawals.sql`](sql/005_withdrawals.sql) as a database administrator after `002_portfolio.sql`. `GET` and `POST /api/v1/withdrawals` list and create local USD records; `PUT` and `DELETE /api/v1/withdrawals/{withdrawal_id}` edit and remove them. These routes require a signed-in local browser. No FX lookup or broker action is performed.

Apply [`sql/007_gotrade_account_value.sql`](sql/007_gotrade_account_value.sql) after `005` to enable the current withdrawal routes and shared account value. `GET`, `PUT`, and `DELETE /api/v1/withdrawals/account-value` read, replace, and clear the manual snapshot. Linked withdrawals and snapshot adjustments commit in one transaction. A linked PHP withdrawal keeps the supplied reference rate for later edits or deletion. A new manual snapshot resets links without deleting ledger entries.

### Shared portfolio target

Apply [`sql/006_portfolio_target.sql`](sql/006_portfolio_target.sql) as a database administrator to the existing `marketdesk` database. `GET /api/v1/portfolio/target` reads the shared PHP/USD goal (`null` before the first save), and `PUT /api/v1/portfolio/target` sets it. Both require a signed-in local browser. The migration does not change existing trade or cash records.

## Market Emailer settings

Apply [`sql/008_market_emailer_settings.sql`](sql/008_market_emailer_settings.sql) as an administrator on the existing `marketdesk` database. `GET /api/v1/market-emailer/settings` reads the shared settings (`null` before the first save); `PUT` validates and saves the To and CC addresses, daily Philippine-time schedules, and news alert preference. Both require a signed-in local browser. See [`app/modules/market_emailer/`](app/modules/market_emailer/). FastAPI does not send email or manage Google Apps Script triggers.

## Daily quotes

The signed-in frontend requests either a KJV verse from [Bible API](https://bible-api.com/) or an inspirational quote from [ZenQuotes](https://zenquotes.io/). The backend caches successful responses in memory per quote type and Philippine calendar day. It returns only quote text and attribution, never provider HTML, and sends no PIN, session, or portfolio details to the providers. When a provider is unavailable, the route returns `503` and the frontend can use its built-in fallback. No database migration or API key is needed for this feature.

## Technical Analysis chart patterns

Apply [`sql/010_technical_analysis_patterns.sql`](sql/010_technical_analysis_patterns.sql) as a database administrator against `marketdesk`. It adds a dedicated table and grants its CRUD permissions to `marketdesk_app`. The routes require an existing signed-in local browser session.

`GET /api/v1/technical-analysis/patterns` returns an array ordered by name and ID. `POST` returns the saved row (`201`), including its generated UUID string. `PUT /api/v1/technical-analysis/patterns/{id}` replaces editable fields on a custom pattern (`200`); `DELETE` returns `204`. System defaults are read-only (`403`). Updating or deleting an unknown pattern returns `404`.

Both `POST` and `PUT` need a nonblank `name` (up to 120 characters), a `category` of `bullish` or `bearish`, and an `image` with a base64 `data:image/png`, `data:image/jpeg`, or `data:image/webp` URL. The decoded raster must match its MIME type, be no larger than 1 MiB, and contain at most 16,777,216 pixels. SVG and remote URLs are not supported. Edits must resubmit the image, even when keeping the old one. `setup`, `confirmation`, and `invalidation` accept plain text up to 1,000 characters; `reference` accepts up to 300. Omitted text fields default to an empty string.

To opt into the PostgreSQL test, provision an empty disposable database named `marketdesk_technical_analysis_test` with the usual owner table, apply migrations `001` and `010` as administrator, and seed the test owner (ID `1`) with the hash of fixture PIN `012345`. Point `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, and `DB_PASSWORD` at the disposable instance using the `marketdesk_app` role. Set `MARKETDESK_TEST_TECHNICAL_ANALYSIS_DB=1` and run `.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_technical_analysis.py -v`. Do not enable this flag against a working database.

## Local RAG chart review

Install [Ollama](https://ollama.com/download/windows), start it locally, and download the configured model once:

```cmd
ollama pull qwen3.5:9b-q4_K_M
```

1. The authenticated `POST /api/v1/research/chart-review` accepts one saved holding or watchlist ticker, a screenshot, and a chart range. The API checks that the screenshot identifies the selected ticker.
2. The backend retrieves chart examples from PostgreSQL and recent ticker headlines or excerpts from RSS. It arranges pattern images into numbered sheets; news is ranked by title keywords and recency. There are no embeddings, vector searches, or vector database in this flow.
3. The backend sends the screenshot, reference images, and news context to Ollama at `127.0.0.1:11434`. It resolves the model's selected indices against the retrieved evidence and returns saved pattern details, source links, and pros and cons. A no-match result is valid; the endpoint does not produce a trade verdict.

Inference stays local with no cloud fallback, and research screenshots are not persisted. News retrieval still requires network access. The legacy daily-candle formula remains available at `/api/v1/research/generate`.

## Version 1.0.2 — Change Notes

- Aligned the API version with the frontend release. The market schedule dialog is a frontend-only change; no API or database changes are required for this update.

## Version 1.0.1 — Change Notes

- **Owner setup and profile:** The local landing page can check whether an owner exists and create the first owner with a display name and confirmed six-digit PIN. The PIN is stored only as an Argon2id hash, and setup cannot overwrite an existing owner. Signed-in owners can update their display name without changing their PIN.
- **Database setup:** Fresh databases start with [`000_owner.sql`](sql/000_owner.sql). Existing databases need [`011_owner_profile.sql`](sql/011_owner_profile.sql) for display-name edits. The migration grants permissions without replacing the owner or PIN.
- **AI Research:** Local chart review reads the ticker from the screenshot without being given the selected ticker, then rejects mismatches or unreadable headers before looking up news or matching patterns. The legacy research formula is unchanged.

`APP_VERSION` is defined in `app/main.py` and exposed through OpenAPI. This is an app version update, not a GitHub release announcement.

## Version 1.0.0 — Change Notes

- Watchlist writes accept up to five unique normalized tickers instead of three. No migration is required.

- Visual chart review accepts a partial resemblance when the screenshot shares distinctive pattern structure. No-match results are still supported, and visual similarity does not confirm a signal.

- `POST /api/v1/research/chart-review` requires a valid screenshot and an explicit `chart_range`. The selected range is passed to local Qwen as context, not treated as the candle interval. The legacy formula endpoint is unchanged.

- The AI Research button now calls the authenticated `POST /api/v1/research/chart-review`. Local Qwen 3.5 9B compares the chart with the pictured pattern inventory and selects recent ticker RSS leads. The response uses saved pattern metadata and source links, and separates pros from cons without giving an order or buy/sell verdict. The original daily-candle and readiness formula remains intact in `POST /api/v1/research/generate` (`app/modules/research/service.py`) for rollback; the new UI does not call it.

- Added an experimental short-range check: prior 5-session swing levels buffered by 0.25× the simple mean of the prior 14 true ranges, the existing 1.5× relative-volume floor, and directionally aligned 20-session price return versus a sector ETF (Nasdaq profile mapping, SPY market fallback). It does not influence Ollama, the original 20-session decision, or its scores. Reproduce the technical-only historical comparison with `python -m scripts.research_backtest MSFT AMD WMT SNDK NVDA JPM XOM` from `BackEnd`.

- AI Research returns independent **Buy Readiness** and **Sell Readiness** percentages, 25 points per completed-close, trend, volume, and news/full-review check. A directional news claim must point to a supplied headline. Unavailable evidence or short history is not scored; the verdict and experimental setup remain separate.

- AI Research keeps **Hold** for holdings without a confirmed direction. On watchlist-only tickers, an unconfirmed range break aligned with the daily trend is **Bullish Watch** or **Bearish Watch**; otherwise a neutral result is **No Setup**. These are research labels, not changes to the trade-signal rules.

- AI Research returns **Limited History** for valid short daily histories. It reports the available comparison window and news, but withholds trade signals until at least 50 completed sessions are available.

- AI Research uses completed Yahoo Finance daily OHLCV. The backend computes 20-/50-session moving averages, the previous 20-session range and relative volume, and rejects a directional signal that the daily evidence does not confirm. Missing/stale data is **Insufficient Data**, separate from **Hold**. A screenshot is optional; ticker news and scheduled market phase remain part of the review.

- AI Research uses an authenticated local endpoint to review one saved holding or watchlist ticker with `qwen3.5:9b-q4_K_M`. It passes recent ticker RSS headlines/excerpts, Technical Analysis pattern notes, the optional chart, and the schedule phase from the workspace. Ollama must listen on `127.0.0.1:11434`; no cloud-model fallback, persisted charts, or trade execution.

- Gotrade trade confirmation preview combines validated fills under one broker order ID, including fills on different pages. The preview shows the fill count and order totals; incomplete or inconsistent orders are not imported. The explicit import step and duplicate protection are unchanged.

**First release version.** `APP_VERSION` is defined in `app/main.py` and exposed through OpenAPI. This version number does not indicate that a GitHub release has been published.

## Current features and verification

| Area | Implemented | Verification |
| --- | --- | --- |
| API and database | Feature-based routes, health checks, numbered SQL migrations, and scoped PostgreSQL role | API suite; database integration tests require a disposable database |
| Authentication | First-run owner setup, editable display name, Argon2id PINs, cooldown, and HttpOnly sessions | Owner setup/profile, PIN, and session tests |
| Portfolio | Gotrade split-fill parsing, explicit preview/import, duplicate protection, holdings, cash ledger, and shared target | Parser, import, and portfolio calculation tests |
| Watchlist and news | Five unique saved tickers and recent ticker or market RSS headlines | Watchlist limit and news API tests |
| Technical Analysis | Saved pattern images and notes, with read-only system defaults | Image validation and default-pattern protection tests |
| AI Research | Local Ollama RAG chart review with validated pattern and news references; separate legacy readiness route | Chart review and research API tests; model inference is separate from mocked API tests |
| Market Emailer | Shared briefing settings and holdings/watchlist inputs; Apps Script runs delivery | Settings API tests; FastAPI does not send email |
| Daily quotes | Bible API and ZenQuotes with a Philippine-day cache | Quote-provider and failure handling tests |

Use `MAJOR.MINOR.PATCH` for app metadata and `vMAJOR.MINOR.PATCH` for verified release tags. Frontend and backend releases are independent.
