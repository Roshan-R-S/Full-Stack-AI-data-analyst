<div align="center">

# DATA / ANALYST

**FROM CSV TO VERIFIED INSIGHT.**

[![CI](https://github.com/Roshan-R-S/Full-Stack-AI-data-analyst/actions/workflows/ci.yml/badge.svg)](https://github.com/Roshan-R-S/Full-Stack-AI-data-analyst/actions/workflows/ci.yml)

A local-first AI data engineering and analytics workspace built with **React, TypeScript, FastAPI, Pandas, DuckDB, PyArrow, SQLite, Alembic, and Google Gemini**.

Upload a CSV. Build reusable ETL (Pandas) or ELT (DuckDB SQL) pipelines. Explore verified results. Ask questions in natural language. Visualize and export the outputs.

**`01 / DATASETS` · `02 / ANALYSIS` · `03 / AI CHAT` · `04 / DASHBOARD` · `05 / PIPELINES`**

[Getting Started](#getting-started) · [ETL vs. ELT](#etl-versus-elt) · [Features](#features) · [Architecture](#architecture) · [API Reference](#api-reference) · [Documentation](#documentation)

</div>

---

## Overview

DATA / ANALYST (`v0.2.0`) is a **single-user, local-development application** that combines a shared declarative **ETL/ELT pipeline engine** (backed by **Pandas** and **DuckDB**) with deterministic analytics and an AI-assisted interface.

**Core engineering principles:**
- **The LLM proposes and explains; deterministic engines calculate.** Neither clients nor Gemini can execute arbitrary SQL or Python.
- **One pipeline contract, two execution modes.** Every pipeline specification compiles identically to in-memory Pandas (`ETL`) or DuckDB SQL (`ELT`).
- **SQLite and DuckDB stay separated.** SQLite stores application metadata, chats, saved plans, pipeline definitions, run history, and cleanup queues; DuckDB stores analytical `raw.*` and `processed.*` tables.

## Features

| Workspace | Capabilities |
| --- | --- |
| **01 / Datasets** | Drag-and-drop CSV upload, `RAW`/`PROCESSED` & `CSV`/`DUCKDB`/`CSV+DUCKDB` & `ETL`/`ELT` badges, storage health flags, parent/child lineage links, explicit two-step cascade-delete confirmation, paginated preview, column profiling |
| **02 / Analysis** | Grouping, filtering, sorting, six aggregation functions (`sum`, `mean`, `min`, `max`, `count`, `nunique`), saved analysis configurations, CSV/PDF/Excel exports — works across both CSV-backed and DuckDB-backed processed datasets |
| **03 / AI Chat** | Natural-language analytical questions (via Gemini when configured), local dataset-overview responses without an API key, verified Pandas evidence, applicable charts, persistent SQLite conversation history |
| **04 / Dashboard** | Compact KPI cards, grouped analytics, six chart types (`bar`, `horizontal`, `line`, `area`, `pie`, `donut`), individual and multi-chart Excel exports |
| **05 / Pipelines** | Reusable pipeline CRUD, `Existing Dataset` vs. `New CSV Upload` ingest, `ETL / Pandas` vs. `ELT / DuckDB SQL` mode toggle, visual editor for all 8 transformation steps, backend-driven zero-write dry-run preview & validation report, paginated & filterable run history, run detail snapshots, and direct navigation to processed outputs |

## ETL versus ELT

Both modes share the same declarative `PipelineSpec` (up to 25 sequential steps), canonical all-text UTF-8 CSV ingestion contract, hidden deterministic `_row_id`, and output table layer (`processed.ds_<uuid_hex>`):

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

## Architecture

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for full diagrams, lock ordering, crash recovery, and storage invariants.

- **Single Uvicorn worker (`--workers 1`)** with a writer-preferring `DUCKDB_RW_LOCK` (`2s` bounded wait; `409 code="storage_busy"` with `Retry-After: 2`).
- **Lock acquisition order:** always `DUCKDB_RW_LOCK` → short SQLite write transaction.
- **Startup schema authority:** Alembic only (`0001_baseline` → `0002_etl_duckdb`); no runtime `Base.metadata.create_all()`. Fresh databases auto-migrate to head; verified unmigrated `v0.1.0` databases remain unmodified in compatibility mode with a warning; incompatible or stale-revision databases refuse startup.
- **Bidirectional crash recovery:** runs before accepting HTTP traffic (reconciles `.deleting` CSVs, non-terminal runs, abandoned new-ELT uploads, `_tmp_*` tables, `pending_cleanups`, and both DuckDB↔SQLite directions).
- **Lineage & safe deletion:** `DELETE /api/v1/datasets/{id}` returns top-level `409 code="has_dependents"` with recursive dependents and conversation/saved-analysis counts unless `?cascade=true` is explicitly passed. Cascade commits SQLite metadata + `pending_cleanups` before dropping DuckDB tables or unlinking staged CSVs. `pipelines` templates survive (`source_dataset_id = NULL`) and bounded `pipeline_runs` audit history (up to 500 unreferenced terminal runs) survives with availability flags set to `0`.

## Getting Started

### Prerequisites

- Python `3.12` and `uv`
- Node.js `22`+ and `npm`
- Optional: `GEMINI_API_KEY` in `backend/.env` for natural-language AI Chat planning (uploads, analysis, pipelines, local overview chat, dashboard, and exports all work without an API key)

### Local Startup (Windows PowerShell)

**Terminal 1 — Backend (single worker required for DuckDB):**

```powershell
Set-Location D:\full-stack-ai-data-analyst
uv sync --project .\backend --python 3.12
uv run --project .\backend uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 --workers 1
```

**Terminal 2 — Frontend:**

```powershell
Set-Location D:\full-stack-ai-data-analyst
npm.cmd --prefix .\frontend install
npm.cmd --prefix .\frontend run dev
```

Open `http://localhost:5173` (API docs at `http://127.0.0.1:8000/docs`).

### Migrating an Existing `v0.1.0` Database

Always create a WAL-safe backup before migrating an existing `data/app.db`:

```powershell
uv run --project .\backend python -c "from pathlib import Path; import sys; sys.path.insert(0, 'backend'); from app.db.migration_helper import backup_sqlite_db, migrate_database; db = Path('data/app.db'); print('backup:', backup_sqlite_db(db)); print('outcome:', migrate_database(db))"
```

`migrate_database()` verifies the exact `v0.1.0` baseline fingerprint before stamping `0001_baseline` and upgrading to `0002_etl_duckdb`; incompatible schemas are refused without modification.

### Pipeline Workflow

1. Open **`05 / PIPELINES`**.
2. Create or load a saved pipeline in **`01 / PIPELINE DEFINITION`**.
3. Pick **`EXISTING DATASET`** or **`NEW CSV UPLOAD`** and choose **`ETL / PANDAS`** or **`ELT / DUCKDB SQL`** in **`02 / SOURCE & MODE`**.
4. Add, configure, and reorder up to 25 steps in **`03 / TRANSFORMATIONS`**.
5. For stored datasets, click **`PREVIEW & VALIDATE`** (`04`) for a zero-write diff and `ValidationReport`. (CSV-upload dry-run preview is deferred.)
6. Click **`RUN VIA ETL` / `RUN VIA ELT`** (or **`INGEST VIA ...`**) (`05`) to execute and persist the processed DuckDB dataset.
7. Inspect execution snapshots, warnings, errors, filters, and pagination in **`06 / RUN HISTORY`**, or click **`INSPECT OUTPUT DATASET`** to jump into `01 / DATASETS`, `02 / ANALYSIS`, `03 / AI CHAT`, and `04 / DASHBOARD`.

## Testing & Verification

```powershell
uv run --project .\backend ruff check .\backend\app .\backend\migrations .\backend\tests
uv run --project .\backend pytest -q
npm.cmd --prefix .\frontend run test
npm.cmd --prefix .\frontend run typecheck
npm.cmd --prefix .\frontend run build
```

### Verified `v0.2.0` Release-Gate Results

- **Backend Ruff:** Passed (`All checks passed!`)
- **Backend `pytest -q`:** `176 passed, 1 warning` (pre-existing `StarletteDeprecationWarning` in `fastapi/testclient.py:1`)
- **Frontend Vitest:** `11/11` test files, `54/54` tests passed
- **TypeScript (`tsc --noEmit`) & Vite build:** Passed
- **Isolated E2E (HTTP + Playwright MCP browser):** Verified CSV upload, preview (zero writes), Pandas ETL & DuckDB ELT execution, `Int64` & leading-zero preservation, zero `_row_id` leakage, Analysis, local AI Chat overview (`local-profile`), CSV/PDF/single-chart XLSX/multi-chart XLSX exports on DuckDB processed datasets, failed ingest rollback, pipeline deletion preserving run history, and explicit two-step cascade delete (`CANCEL` + `CASCADE DELETE ALL`). Live `data/app.db` SHA-256 remained byte-for-byte unchanged.
- **Not tested live:** Gemini-backed natural-language planning (no external API key used; covered by mocked backend tests).

## API Reference

All routes are prefixed with `/api/v1` (full documentation in [docs/API.md](docs/API.md) and `/docs`):

| Group | Endpoints |
| --- | --- |
| System & Datasets | `GET /health`, `GET/POST /datasets`, `GET/DELETE /datasets/{id}` (`?cascade=true\|false`), `GET /datasets/{id}/preview`, `GET /datasets/{id}/profile` |
| Pipelines | `POST /pipelines/preview`, `POST /pipelines/ingest`, `POST /pipelines/run`, `GET /pipelines/runs`, `GET /pipelines/runs/{run_id}`, `GET/POST /pipelines`, `GET/PUT/DELETE /pipelines/{pipeline_id}` |
| Analysis & Saved Plans | `POST /analysis`, `GET/POST /saved-analyses`, `GET/PATCH/DELETE /saved-analyses/{id}`, `PUT /saved-analyses/{id}/plan`, `POST /saved-analyses/{id}/run` |
| AI Chat & History | `POST /chat/ask`, `GET /conversations`, `GET/PATCH/DELETE /conversations/{id}` |
| Exports | `POST /exports/analysis/csv`, `POST /exports/analysis/pdf`, `POST /exports/analysis/xlsx`, `POST /exports/analysis/xlsx/multi`, `POST /exports/analysis/xlsx/dashboard` |

## Configuration & Limits

Defined in `backend/app/core/config.py` and `backend/app/core/request_limits.py`:

- Upload: `10 MiB` max CSV (`12 MiB` multipart request body), `100,000` rows (excluding header), `100` columns
- DuckDB: `memory_limit='512MB'`, `threads=2`, `temp_directory=data/.duckdb_tmp`, `2s` RW lock timeout
- Execution: `30s` pipeline timeout, `5s` shutdown grace period, max `500` unreferenced terminal runs retained
- Preview: max `10,000` input rows, `100` output rows, `256 KiB` JSON, `500` chars per cell
- Rate limits (per 60s window): `pipeline-run: 12`, `pipeline-preview: 30`, `upload: 12`, `gemini: 12`, `analysis: 60`, `export: 30`, `saved-run: 30`

## Documentation

- [docs/API.md](docs/API.md) — REST endpoints, pipeline request/response examples, structured error envelopes, and limits
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — SQLite + DuckDB separation, ETL/ELT data flow, locking, recovery, and lineage
- [docs/DATABASE.md](docs/DATABASE.md) — Alembic migrations, `v0.1.0` fingerprint, tables, constraints, and DuckDB schemas
- [docs/PRD.md](docs/PRD.md) — Product requirements, implemented scope, and deferred capabilities
- [docs/ROADMAP.md](docs/ROADMAP.md) — Completed `v0.1.0`/`v0.2.0` milestones and proposed next work
- [docs/SECURITY.md](docs/SECURITY.md) — Local-only deployment boundary, SQL/CSV/cleanup safety, and ETL privacy guarantees
- [CHANGELOG.md](CHANGELOG.md) — Release history
- [docs/RELEASE_NOTES_v0.2.0.md](docs/RELEASE_NOTES_v0.2.0.md) — User-facing and technical summary for `v0.2.0`
