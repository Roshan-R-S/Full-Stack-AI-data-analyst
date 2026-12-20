<div align="center">

# DATA / ANALYST

**FROM CSV TO VERIFIED INSIGHT.**

[![CI](https://github.com/Roshan-R-S/Full-Stack-AI-data-analyst/actions/workflows/ci.yml/badge.svg)](https://github.com/Roshan-R-S/Full-Stack-AI-data-analyst/actions/workflows/ci.yml)

A local-first AI data engineering and analytics workspace built with **React, TypeScript, FastAPI, Pandas, DuckDB, PyArrow, SQLite, Alembic, and Google Gemini**.

Upload a CSV. Build reusable ETL (Pandas) or ELT (DuckDB SQL) pipelines. Explore verified results. Ask questions in natural language. Visualize and export the outputs.

**`01 / DATASETS` · `02 / ANALYSIS` · `03 / AI CHAT` · `04 / DASHBOARD` · `05 / PIPELINES`**

[Getting Started](#getting-started) · [Features](#features) · [ETL vs. ELT](#etl-versus-elt) · [Architecture](#architecture) · [API Reference](#api-reference) · [Documentation](#documentation)

</div>

---

## Overview

DATA / ANALYST (`v0.2.0`) is a **single-user, local-development application** that combines a shared declarative **ETL/ELT pipeline engine** (backed by **Pandas** and **DuckDB**) with deterministic analytics and an AI-assisted interface. Its design takes inspiration from Nothing's typography-led, high-contrast aesthetic, using restrained accents, compact controls, and smooth view transitions.

**Core engineering principles:**
- **The LLM proposes and explains; deterministic engines calculate.** Neither clients nor Gemini can execute arbitrary SQL or Python. Returned figures come from the dataset—not from model-generated arithmetic.
- **One pipeline contract, two execution modes.** Every `PipelineSpec` compiles against identical semantics to in-memory Pandas (`ETL`) or DuckDB SQL (`ELT`).
- **SQLite and DuckDB stay separated.** SQLite stores application metadata, chats, saved plans, pipeline definitions, run history, and cleanup queues; DuckDB stores analytical `raw.*` and `processed.*` tables.

## Features

| Workspace | Capabilities |
| --- | --- |
| **01 / Datasets** | Drag-and-drop CSV upload, `RAW`/`PROCESSED` & `CSV`/`DUCKDB`/`CSV+DUCKDB` & `ETL`/`ELT` badges, storage health flags, parent/child lineage links, explicit two-step cascade-delete confirmation, paginated preview, column profiling, missing/unique values, duplicate-row counts |
| **02 / Analysis** | Grouping, filtering, sorting, six aggregation functions (`sum`, `mean`, `min`, `max`, `count`, `nunique`), saved analysis configurations, reproducible result tables, CSV/PDF/Excel exports — works across both CSV-backed and DuckDB-backed processed datasets |
| **03 / AI Chat** | Natural-language analytical questions (via Gemini when configured), local dataset-overview responses without an API key, verified Pandas evidence, applicable visualizations, persistent SQLite conversation history |
| **04 / Dashboard** | Compact KPI cards, grouped analytics, six chart types (`bar`, `horizontal`, `line`, `area`, `pie`, `donut`), individual Excel downloads, and multi-chart Excel exports |
| **05 / Pipelines** | Reusable pipeline CRUD, `Existing Dataset` vs. `New CSV Upload` ingest, `ETL / Pandas` vs. `ELT / DuckDB SQL` mode toggle, visual editor for all 8 transformation steps, backend-driven zero-write dry-run preview & validation report, paginated & filterable run history, run detail snapshots, and direct navigation to processed outputs |

### Verified analytics

- Aggregations: `sum`, `mean`, `min`, `max`, `count`, `nunique`.
- Filters: `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `in`, `contains`.
- Grouped and ungrouped operations, sorting, and bounded result limits (`1`–`100`).
- Validated column references and metric types before executing a plan.
- Saved analyses can be named, loaded, updated, rerun, renamed, and deleted.
- Repeated legacy CSV reads benefit from a bounded, fingerprint-checked in-memory cache (`2` entries / `64 MiB`).

### AI analyst

For supported quantitative questions, the flow is:

1. The application sends the question and relevant dataset schema context to Gemini.
2. Gemini proposes a structured analysis plan (not executable Python or SQL).
3. The backend validates the plan against the real dataset.
4. Pandas computes the verified result (across CSV or DuckDB-backed datasets via `read_dataset_df()`).
5. Gemini explains a bounded set of computed results (counts, columns, and up to 10 returned rows).
6. The UI displays the explanation, evidence table, and an applicable chart.

Common dataset-overview prompts, such as **“What is this data about?”** and **“Describe this dataset”**, are answered locally using dataset profiling (`model: "local-profile"`) without a Gemini call. AI Chat conversations and messages are saved in local SQLite storage and can be reopened, renamed, or deleted.

### Interactive visualizations

Charts use **Recharts** and are lazy-loaded to reduce initial frontend bundle size:

| Chart | Best suited to |
| --- | --- |
| Vertical bar | Comparing numerical results across categories |
| Horizontal bar | Comparing categories with longer labels |
| Line | Ordered or time-based changes |
| Area | Ordered trends with visual emphasis on magnitude |
| Pie | Shares of a complete, additive total |
| Donut | Compact presentation of those same proportions |

Only chart modes appropriate for the returned data are enabled. Pie/Donut charts require **complete, nonnegative `sum` or `count` results** with at least two categories and a positive total; Line/Area require an ordered numeric or date-like grouping axis. Large Pie/Donut views combine smaller categories into an **Other** slice while preserving their combined value. View transitions and navigation scrolling respect `prefers-reduced-motion`.

### Export formats & multi-chart Excel export

| Format | Contents | Workspace |
| --- | --- | --- |
| CSV | UTF-8-BOM verified analysis results (formula-safe) | Analysis |
| PDF | Formatted analysis report (ReportLab) | Analysis |
| Single-chart Excel | One editable native Excel chart (`Chart` + `Verified Data` sheets) | Analysis and Dashboard |
| Multi-chart Excel | 2–6 editable native Excel charts in one workbook (`Charts`, `Chart Data`, `Verified Data` sheets) | Dashboard and API |

To export multiple charts from the Dashboard:

1. Upload, select, or generate a dataset.
2. Open **Dashboard** and configure your analysis, then click **UPDATE DASHBOARD**.
3. Under **EXPORT MULTIPLE CHARTS**, choose a metric and chart type for each chart and click **ADD CHART** as needed.
4. Click **EXPORT CHARTS TO EXCEL** to download the workbook.

The selector disables ineligible options and prevents duplicate metric/chart combinations. XlsxWriter runs with `strings_to_formulas=False` and `strings_to_urls=False`. Exports use backend-computed results and respect analysis row limits; they do not necessarily contain the entire source dataset.

---

## ETL versus ELT

Both modes share the same declarative `PipelineSpec` (up to 25 sequential steps), canonical all-text UTF-8/RFC-4180 CSV ingestion contract, hidden deterministic `_row_id`, and output table layer (`processed.ds_<uuid_hex>`):

| Aspect | `ETL` (`mode="etl"`) | `ELT` (`mode="elt"`) |
| --- | --- | --- |
| Execution engine | **Pandas** (in-memory pre-load) | **DuckDB SQL** (post-load) |
| New CSV ingest (`POST /pipelines/ingest`) | No persistent raw CSV in `data/uploads/` and no `raw.*` table; `source_dataset_id = NULL` | Persists `data/uploads/<src_uuid>.csv` and `raw.ds_<src_hex>`, then transforms via SQL (full rollback on failure) |
| Existing CSV dataset (`POST /pipelines/run`) | Reads existing CSV canonically without duplicating it | Materializes `raw.ds_<src_hex>` (and upgrades source metadata to `csv+duckdb` in the final SQLite commit); drops newly created `raw.*` on failure |
| Output persistence | Written through explicit PyArrow null-bitmap conversion (`NaN` → SQL `NULL`) to `processed.ds_<out_hex>` | Promoted from `processed._tmp_<run_hex>` to `processed.ds_<out_hex>` |
| Downstream compatibility | Identical `read_dataset_df()` bridge (strips `_row_id`, preserves nullable `Int64` and typed columns) across Datasets, Analysis, AI Chat, Dashboard, and Exports | Same |

> **ETL privacy note:** Starlette's `UploadFile` (`SpooledTemporaryFile`) can spill uploads above 1 MiB to OS temp files, and `LocalRequestGuard` buffers requests in memory. `v0.2.0` guarantees no persistent raw CSV in `data/uploads/`, no `raw.*` DuckDB table in `ETL` ingest mode, cleanup of temp handles, and no raw cell values in logs/errors — not a zero-OS-temp-disk upload guarantee.

## Supported Transformations (8 Core Steps)

All step schemas enforce strict Pydantic types (`extra="forbid"`, booleans rejected for numeric fields) and **exact case-sensitive column matching** resolved sequentially across `rename_columns`:

| `step_type` | Summary |
| --- | --- |
| `trim_strings` | Trims shared ASCII/Unicode whitespace constant; optional `case`: `"none" \| "lower" \| "upper"` (simple 1-to-1 Unicode parity) |
| `drop_nulls` | Drops rows with `"any"` or `"all"` listed columns `NULL`; preserves `_row_id` order |
| `fill_nulls` | Constant fill only (type-matched: `str`, `int`, `float`, `bool`; `date`/`timestamp` unsupported; rejects non-finite floats and out-of-INT64 ints) |
| `deduplicate` | `NULL == NULL`; deterministic `keep="first" \| "last"` using hidden `_row_id`; `subset=None` checks all data columns (`subset=[]` rejected) |
| `cast_type` | Target `"int" \| "float" \| "string" \| "bool" \| "date" \| "timestamp"`, `on_error="null" \| "fail"`; strict regex/calendar checks; floats→int require finite whole INT64 values; naive timestamps interpreted as UTC; float→string uses `%.15g` |
| `rename_columns` | Simultaneous/atomic mapping (swaps supported); rejects empty/whitespace-only, `>128` char, `_row_id`, and case-insensitive colliding target names |
| `drop_columns` | Removes listed columns while requiring at least 1 data column to remain |
| `filter_rows` | Strict `FilterSpec` (`eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `in` 1–20 items, `contains`); `NULL` excluded for all operators; `gt/gte/lt/lte` rejected for `string`/`bool`; `contains` requires string column and string literal |

Deferred outside `v0.2.0`: Excel (`.xlsx`)/Parquet ingestion, external DB/API connectors, joins, scheduling/background queues, statistical `fill_nulls` (`mean`/`median`/`mode`), `replace_values`, `derive_column`, `title` case, CSV-upload dry-run preview, DuckDB SQL pushdown inside `/api/v1/analysis`, and AI-generated pipeline steps.

---

## Technology Stack

| Layer | Technology |
| --- | --- |
| Frontend | React 19, TypeScript 7, Vite 8 |
| Charts | Recharts 3 (lazy-loaded) |
| Styling | Tailwind CSS 4, custom CSS, Nothing-inspired monochrome theme (dark/light) |
| Backend | Python 3.12, FastAPI, Pydantic |
| Data processing & ETL/ELT | Pandas, NumPy, DuckDB (`1.5.6`), PyArrow (`24.0.0`) |
| AI integration | Google Gemini via `google-genai` (optional for non-AI workflows) |
| Persistence & migrations | SQLite, SQLAlchemy, Alembic (`0001_baseline`, `0002_etl_duckdb`) |
| Reports and spreadsheets | ReportLab, XlsxWriter |
| Dependency management | `uv` (backend), `npm` (frontend) |
| Quality checks & CI | pytest, Vitest, Ruff, TypeScript, GitHub Actions |

## Architecture

```text
                 React 19 + TypeScript + Vite 8
        Datasets | Analysis | AI Chat | Dashboard | Pipelines
                              |
                       FastAPI /api/v1
        (LocalRequestGuard + StructuredHTTPException)
                              |
        +---------------------+---------------------+
        |                     |                     |
   ETL/ELT Engine     Legacy CSV Cache       Gemini Planner
 (Pandas / DuckDB)    (2 items / 64 MiB)      + Explainer
        |                     |                     |
        +---------------------+---------------------+
                              |
          +-------------------+-------------------+
          |                                       |
   SQLite (data/app.db)               DuckDB (data/analytics.duckdb)
   metadata, chats, plans,            raw.* & processed.* tables
   pipelines, runs, cleanups          + data/uploads/<uuid>.csv
                              |
                      CSV / PDF / XLSX
```

- **Single Uvicorn worker (`--workers 1`)** with a writer-preferring `DUCKDB_RW_LOCK` (`2s` bounded wait; `409 code="storage_busy"` with `Retry-After: 2`).
- **Lock acquisition order:** always `DUCKDB_RW_LOCK` → short SQLite write transaction.
- **Alembic-only startup:** runtime `Base.metadata.create_all()` has been removed. Fresh databases auto-migrate to head (`0002_etl_duckdb`); verified unmigrated `v0.1.0` databases remain unmodified in compatibility mode with a warning; incompatible or stale-revision databases refuse startup.
- **Bidirectional crash recovery:** runs before accepting HTTP traffic (`.deleting` CSV reconciliation, non-terminal run cleanup, abandoned new-ELT uploads, `_tmp_*` drop, `pending_cleanups`, DuckDB↔SQLite invariant scan).
- **Lineage & safe deletion:** `DELETE /api/v1/datasets/{id}` returns top-level `409 code="has_dependents"` unless `?cascade=true` is explicitly passed. Cascade commits SQLite metadata + `pending_cleanups` before dropping DuckDB tables or unlinking staged CSVs.
- **Gemini privacy:** the full uploaded CSV is not sent during quantitative AI questions; only the question, schema context (names/types/row count), and up to 10 verified result rows are sent. See [docs/SECURITY.md](docs/SECURITY.md).

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for sequence diagrams and full details.

---

## Getting Started

The commands below target **Windows PowerShell** from the repository root. This project runs **locally** and is not configured for public multi-user hosting.

### Prerequisites

- Git
- Python **3.12** and `uv` ([installation instructions](https://docs.astral.sh/uv/getting-started/installation/))
- Node.js **22+** and `npm`
- Optional: a Google Gemini API key **for AI-powered analytical questions** (`GEMINI_API_KEY` in `backend/.env`). Uploads, profiling, ETL/ELT pipelines, local overview chat, manual Pandas analysis, dashboard, and exports all work without an API key.

### 1. Clone and install backend dependencies

```powershell
git clone https://github.com/Roshan-R-S/Full-Stack-AI-data-analyst.git
Set-Location .\Full-Stack-AI-data-analyst
uv python install 3.12
uv sync --project .\backend --python 3.12
```

### 2. Configure Gemini (optional)

```powershell
Copy-Item .\backend\.env.example .\backend\.env
notepad .\backend\.env
```

```dotenv
GEMINI_API_KEY=your_api_key_here
GEMINI_MODEL=your_supported_gemini_model
```

`GEMINI_MODEL` is optional; if omitted, the backend uses its configured default. **Never commit a real API key or `.env` file.**

### 3. Start the backend (single worker required for DuckDB)

```powershell
uv run --project .\backend uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 --workers 1
```

- Health check: <http://127.0.0.1:8000/api/v1/health>
- FastAPI docs: <http://127.0.0.1:8000/docs>

### 4. Start the frontend (second terminal)

```powershell
npm.cmd --prefix .\frontend install
npm.cmd --prefix .\frontend run dev
```

Open **<http://localhost:5173/>** in a browser.

### 5. Migrating an existing `v0.1.0` database

Stop the backend first, then take a WAL-safe backup and upgrade `data/app.db`:

```powershell
uv run --project .\backend python -c "from pathlib import Path; import sys; sys.path.insert(0, 'backend'); from app.db.migration_helper import backup_sqlite_db, migrate_database; db = Path('data/app.db'); print('backup:', backup_sqlite_db(db)); print('outcome:', migrate_database(db))"
```

`migrate_database()` verifies the exact `v0.1.0` baseline schema fingerprint before stamping `0001_baseline` and upgrading to `0002_etl_duckdb`; incompatible schemas are refused without modification.

### 6. Try the sample dataset and pipeline workflow

1. Open **01 / DATASETS** and upload `data/samples/sales_sample.csv`.
2. Inspect the column profile, data preview, and storage badges.
3. Open **05 / PIPELINES**, create or select a pipeline, choose **EXISTING DATASET** or **NEW CSV UPLOAD**, and pick **ETL / PANDAS** or **ELT / DUCKDB SQL**.
4. Add and reorder up to 25 transformation steps from the 8 supported types.
5. For stored datasets, click **PREVIEW & VALIDATE** for a zero-write diff and `ValidationReport`. (CSV-upload dry-run preview is deferred.)
6. Click **RUN VIA ETL** / **RUN VIA ELT** (or **INGEST VIA ...**), inspect **06 / RUN HISTORY**, and click **INSPECT OUTPUT DATASET**.
7. Explore the processed dataset in **02 / ANALYSIS** (group/aggregate/export CSV or PDF), **04 / DASHBOARD** (single/multi-chart Excel export), and **03 / AI CHAT** (local overview or Gemini-backed question if configured).

---

## Testing and Quality Checks

```powershell
uv run --project .\backend ruff check .\backend\app .\backend\migrations .\backend\tests
uv run --project .\backend pytest -q
npm.cmd --prefix .\frontend run test
npm.cmd --prefix .\frontend run typecheck
npm.cmd --prefix .\frontend run build
```

### Verified `v0.2.0` Release-Gate Results

| Check | Result |
| --- | --- |
| Backend Ruff (`app`, `migrations`, `tests`) | Passed (`All checks passed!`) |
| Backend `pytest -q` | `176` collected (`175 passed, 1 skipped, 1 warning` — pre-existing `StarletteDeprecationWarning` for `httpx` in `fastapi/testclient.py:1`; `test_migration_against_copy_of_real_local_db` skips when local `data/app.db` is absent or already migrated, while the self-contained `v0.1.0` fixture migration test continues to run) |
| Frontend Vitest | `11/11` test files, `54/54` tests passed |
| TypeScript (`tsc --noEmit`) & Vite build | Passed |
| Isolated E2E (HTTP + Playwright MCP browser) | Verified CSV upload, preview (zero writes), Pandas ETL & DuckDB ELT runs, `Int64` & leading-zero preservation, zero `_row_id` leakage, Analysis, local AI Chat overview (`local-profile`), CSV/PDF/single-chart XLSX/multi-chart XLSX exports on DuckDB processed datasets, failed ingest rollback, pipeline delete preserving history, and two-step cascade delete (`CANCEL` + `CASCADE DELETE ALL`). Live `data/app.db` SHA-256 unchanged. |
| Not tested live | Gemini-backed natural-language planning (no external API key used; covered by mocked backend tests) |

### GitHub Actions

Automated CI is configured in `.github/workflows/ci.yml`:
- Backend job: Python 3.12, Ruff (`backend/app` and `backend/tests`; local verification above also includes `backend/migrations`), and pytest.
- Frontend job: Node.js 22, Vitest, and Vite build.
- Runs on pushes to `main`, pull requests, and manual dispatch.

[View GitHub Actions](https://github.com/Roshan-R-S/Full-Stack-AI-data-analyst/actions)

---

## API Reference

All routes are prefixed with `/api/v1` (see [docs/API.md](docs/API.md) and `/docs` for full schemas and examples):

| Group | Endpoints |
| --- | --- |
| System & Datasets | `GET /health`, `GET/POST /datasets`, `GET/DELETE /datasets/{id}` (`?cascade=true\|false`), `GET /datasets/{id}/preview`, `GET /datasets/{id}/profile` |
| Pipelines | `POST /pipelines/preview`, `POST /pipelines/ingest`, `POST /pipelines/run`, `GET /pipelines/runs`, `GET /pipelines/runs/{run_id}`, `GET/POST /pipelines`, `GET/PUT/DELETE /pipelines/{pipeline_id}` |
| Analysis & Saved Plans | `POST /analysis`, `GET/POST /saved-analyses`, `GET/PATCH/DELETE /saved-analyses/{id}`, `PUT /saved-analyses/{id}/plan`, `POST /saved-analyses/{id}/run` |
| AI Chat & History | `POST /chat/ask`, `GET /conversations`, `GET/PATCH/DELETE /conversations/{id}` |
| Exports | `POST /exports/analysis/csv`, `POST /exports/analysis/pdf`, `POST /exports/analysis/xlsx`, `POST /exports/analysis/xlsx/multi`, `POST /exports/analysis/xlsx/dashboard` |

## Project Structure

```text
Full-Stack-AI-data-analyst/
├── backend/
│   ├── alembic.ini
│   ├── migrations/              # Alembic 0001_baseline & 0002_etl_duckdb
│   ├── app/
│   │   ├── ai/                  # Gemini client, planner, explanations
│   │   ├── analytics/           # Legacy CSV loader, plan validator, Pandas executor
│   │   ├── api/v1/              # REST endpoints (datasets, pipelines, analysis, chat, exports, ...)
│   │   ├── core/                # Config, errors.py (409 envelope), local security, request limits
│   │   ├── db/                  # SQLite engine/session (FKs ON), migration_helper.py
│   │   ├── etl/                 # Shared ETL/ELT contract, Pandas/DuckDB runners, store, recovery, engine
│   │   ├── models/              # SQLAlchemy ORM models
│   │   ├── schemas/             # Pydantic request/response schemas
│   │   └── services/            # dataset_io, CSV cache, profiling, overview, PDF/XLSX builders
│   ├── tests/                   # Unit, integration, parity, migration, and fixture tests
│   ├── .env.example
│   ├── pyproject.toml
│   └── uv.lock
├── frontend/
│   └── src/
│       ├── components/          # Datasets, chat, charts, dashboard, and pipelines components
│       ├── pages/               # DatasetsPage, AnalystPage, ChatPage, DashboardPage, PipelinesPage
│       ├── services/            # Typed HTTP client, active dataset store, and API wrappers
│       └── types/               # Shared TypeScript interfaces
├── data/
│   ├── samples/                 # Versioned example datasets
│   ├── uploads/                 # Raw CSV retention (runtime, ignored by Git)
│   ├── app.db                   # Local SQLite database (runtime, ignored by Git)
│   └── analytics.duckdb         # Local DuckDB database (runtime, ignored by Git)
├── docs/                        # API, Architecture, Database, PRD, Roadmap, Security, Release Notes
├── CHANGELOG.md
└── README.md
```

## Configuration, Limits & Security

Defined in `backend/app/core/config.py` and `backend/app/core/request_limits.py`:

- Upload: `10 MiB` max CSV (`12 MiB` multipart body), `100,000` data rows (excluding header), `100` columns
- DuckDB: `memory_limit='512MB'`, `threads=2`, `temp_directory=data/.duckdb_tmp`, `2s` RW lock timeout
- Execution: `30s` pipeline timeout (DuckDB `interrupt()`, cooperative Pandas), `5s` shutdown grace period, max `500` unreferenced terminal runs retained
- Preview: max `10,000` input rows, `100` output rows, `256 KiB` JSON, `500` chars per cell
- Rate limits (60s sliding window): `pipeline-run: 12`, `pipeline-preview: 30`, `upload: 12`, `gemini: 12`, `analysis: 60`, `export: 30`, `saved-run: 30`
- Localhost Host/Origin checks, size caps, and rate limits are **not authentication or user isolation**. Do not expose publicly or commit sensitive data/keys. See [docs/SECURITY.md](docs/SECURITY.md).

## Documentation

- [docs/API.md](docs/API.md) — Full REST API reference, examples, error envelopes, and limits
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — SQLite + DuckDB architecture, ETL/ELT & analytics flows, caching, locking, recovery, lineage
- [docs/DATABASE.md](docs/DATABASE.md) — Schema reference, ER diagram, storage invariants, Alembic migrations, Arrow mappings, inspection commands
- [docs/PRD.md](docs/PRD.md) — Product goals, functional/non-functional requirements, UI/UX, and deferred scope
- [docs/ROADMAP.md](docs/ROADMAP.md) — Completed `v0.1.0`/`v0.2.0` milestones and proposed post-`v0.2.0` work
- [docs/SECURITY.md](docs/SECURITY.md) — Threat model, trust boundaries, Gemini privacy, SQL/CSV/export defenses, disclosure guidance
- [CHANGELOG.md](CHANGELOG.md) — Release history
- [docs/RELEASE_NOTES_v0.2.0.md](docs/RELEASE_NOTES_v0.2.0.md) — User-facing and technical summary for `v0.2.0`

---

## Author

**Roshan RS** · [GitHub](https://github.com/Roshan-R-S)

[Repository](https://github.com/Roshan-R-S/Full-Stack-AI-data-analyst)

**Built for clarity, reproducibility, and more accessible data analysis.**
