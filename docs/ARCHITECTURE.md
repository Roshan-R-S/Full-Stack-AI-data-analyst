# System Architecture

> **DATA / ANALYST (`v0.2.0`)** — implementation-oriented architecture of the local-first data engineering and analytics application.

## 1. Overview

`v0.2.0` adds a **shared declarative ETL/ELT pipeline engine**, **DuckDB** analytical storage, and **Alembic** migrations alongside the existing React + FastAPI + Pandas + SQLite stack. **AI does not compute authoritative numerical answers**: Pandas and DuckDB SQL do.

```mermaid
flowchart TD
    User[Local User / Browser] --> UI[React 19 + TypeScript 7 + Vite 8]
    UI -->|/api/v1| API[FastAPI + LocalRequestGuard + StructuredHTTPException]
    API --> Datasets[Datasets / Analysis / Chat / Saved Analyses / Exports]
    API --> Pipelines[Pipelines API /api/v1/pipelines]
    Pipelines --> Engine[etl/engine.py]
    Engine --> Lock[Writer-Preferring DUCKDB_RW_LOCK]
    Lock --> ETL[Pandas Runner -> PyArrow -> processed._tmp_*]
    Lock --> ELT[DuckDB Runner -> raw.ds_* -> SQL -> processed._tmp_*]
    ETL --> Promote[Promote processed.ds_* + Single SQLite Finalization Tx]
    ELT --> Promote
    Promote --> Bridge[services/dataset_io.py read_dataset_df / read_pipeline_input_df]
    Bridge --> Datasets
    Datasets --> Cache[Legacy CSV Cache 2 items / 64 MiB]
    Datasets -->|schema, question / verified evidence| Gemini[Google Gemini API]
    Datasets --> SQLite[(SQLite data/app.db)]
    Promote --> SQLite
    Promote --> DuckDB[(DuckDB data/analytics.duckdb)]
```

## 2. Technologies

| Responsibility | Implementation |
|---|---|
| Client UI | React 19, TypeScript 7, Vite 8 |
| Charts | Recharts 3 (lazy-loaded) |
| UI design | Tailwind CSS 4, custom CSS, Nothing-inspired monochrome design, dark/light mode |
| HTTP | Browser Fetch API; Vite `/api` proxy in development |
| Web API | FastAPI and Pydantic |
| Computation & ETL/ELT | Pandas, NumPy, DuckDB (`1.5.6`), PyArrow (`24.0.0`) |
| AI | `google-genai` SDK and Google Gemini API (optional) |
| Persistence & migrations | SQLite + SQLAlchemy ORM + Alembic (`0001_baseline`, `0002_etl_duckdb`) |
| In-process cache | Bounded, fingerprint-checked CSV DataFrame cache (`2` entries / `64 MiB`) |
| PDF / Excel | ReportLab, XlsxWriter (native editable Excel charts) |
| Tooling | Python 3.12, `uv`, pytest, Ruff, Vitest, GitHub Actions |

## 3. Runtime Topology

Local development runs two processes (single worker required for DuckDB):

```text
Browser http://localhost:5173
  |
  +-- Vite development frontend
         |
         +-- /api/* proxy --> FastAPI http://127.0.0.1:8000 (--workers 1)
                                  |
                                  +-- data/app.db           (SQLite OLTP metadata)
                                  +-- data/analytics.duckdb (DuckDB raw.* / processed.*)
                                  +-- data/.duckdb_tmp/     (DuckDB spill dir)
                                  +-- data/uploads/<id>.csv (raw & ELT CSV retention)
                                  +-- optional Gemini HTTPS requests
```

Paths derive from `backend/app/core/config.py` under the repository root's `data/` directory. Backend `.env` values (`GEMINI_API_KEY`, optional `GEMINI_MODEL`) are loaded by `backend/app/ai/client.py`.

## 4. ETL vs. ELT Execution & Data Flow

Both modes share `PipelineSpec` (`etl/schemas.py`), sequential exact-case schema validation (`etl/validator.py`), canonical all-text UTF-8/RFC-4180 CSV pre-validation (`etl/csv_contract.py`), and `ValidationReport` aggregation (`etl/quality.py`):

- **Canonical `_row_id`:** Every canonical CSV load assigns monotonic `BIGINT` `_row_id` starting at `0` in logical data-record order (in DuckDB `1.5.6`, `read_csv` does not accept `file_row_number`, so `_write_ordinal_csv()` writes logical ordinals during `csv.reader` pre-validation). Existing processed tables retain `_row_id` across chained `A → B → C` runs. All DuckDB→Pandas reads order by `"_row_id" ASC`.
- **Two distinct read boundaries (`services/dataset_io.py`):**
  - `read_dataset_df()` — public bridge used by Datasets, Analysis, AI Chat, Dashboard, and Exports; **always strips `_row_id`**, returns typed nullable Arrow-mapped columns (`Int64`, `boolean`, `string`, `float64`, `date`, `datetime64[us]`).
  - `read_pipeline_input_df()` — internal pipeline reader; **preserves `_row_id`**.
- **Pandas→DuckDB persistence (`etl/arrow_io.py`):** Explicitly constructs PyArrow tables with null bitmaps so Pandas `float64` `NaN` becomes true SQL `NULL` (verified via `SELECT col IS NULL`).
- **Preview isolation:** `POST /pipelines/preview` runs ETL in memory or ELT on an ephemeral `:memory:` DuckDB connection (`max 10,000` input rows, `allow_empty=True`), writing zero SQLite rows or DuckDB tables.

## 5. Existing Analytical, AI Chat, Cache & Export Flows

### 5.1 Legacy CSV Upload & Bounded Cache (`services/csv_cache.py`)

Legacy `POST /api/v1/datasets` validates UTF-8 CSV (`10 MiB / 100k rows / 100 cols`), persists `data/uploads/<uuid>.csv`, and writes metadata to SQLite (`storage_backend="csv"`). Repeat reads of legacy CSV-only datasets go through `csv_cache.py`:
- In-process `OrderedDict` protected by `RLock` with per-file fingerprints (`st_dev`, `st_ino`, `st_size`, `st_mtime_ns`, `st_ctime_ns`).
- Maximum **2 cached dataset entries** and **64 MiB** combined approximate DataFrame size.
- Returns deep copies to callers so mutations cannot corrupt cached data; invalidates on dataset deletion; parses outside the central lock.
- Does not persist across restarts or share across worker processes.

### 5.2 Deterministic Analysis & Saved Analyses

`POST /api/v1/analysis` reads either legacy CSV or DuckDB-backed datasets through `read_dataset_df()`, validates column/filter/aggregation compatibility via `validate_analysis_plan()`, and executes via Pandas (`execute_analysis()`). Up to 3 grouping columns, 5 metrics, and 10 filters are supported. Saved analyses store `AnalysisRequest` JSON in SQLite and re-compute against current data on rerun.

### 5.3 AI Chat & Local Overview

1. Backend retrieves dataset through `read_dataset_df()` and checks for recognized overview prompts.
2. **Overview branch:** local profiling returns `model: "local-profile"` without calling Gemini.
3. **Quantitative branch:** Gemini receives question + schema context and returns a structured plan; backend validates it; Pandas computes verified evidence; Gemini explains up to 10 result rows (falling back to verified evidence if explanation fails).
4. User and assistant messages (with optional plan/evidence JSON) are persisted in SQLite.

### 5.4 Exports

All exporters re-execute a validated plan via Pandas (`read_dataset_df()` strips `_row_id`):
- **CSV:** formula-safe UTF-8-BOM output.
- **PDF:** ReportLab formatted report.
- **Excel:** XlsxWriter with `strings_to_formulas=False` and `strings_to_urls=False` (`Chart` + `Verified Data` for single chart; `Charts` + `Chart Data` + `Verified Data` for multi-chart/dashboard exports). Truncation metadata is propagated via `X-Export-Truncated` and worksheet labels.

## 6. Locking, Concurrency & Transaction Boundaries

- **Single worker constraint:** Deploy with `--workers 1`; DuckDB fails fast if another process holds the file lock.
- **`WriterPreferringRWLock` (`etl/duckdb_store.py`):** Concurrent readers use isolated `conn.cursor()` handles; waiting writers block new readers to prevent starvation. Both readers and writers wait up to `2s` before returning `409 code="storage_busy"` (`Retry-After: 2`).
- **Strict lock order:** Always `DUCKDB_RW_LOCK` → short SQLite write transaction. Readers call `db.expire_all()` after acquiring the lock to revalidate metadata against concurrent deletes.
- **Pre-allocation & single finalization tx (`etl/engine.py`):**
  1. Acquire exclusive `DUCKDB_RW_LOCK`.
  2. Insert `pipeline_runs` (`status="pending"`, pre-allocated IDs, deterministic table names, `intended_raw_table` for all CSV-backed ELT runs, `is_new_source_upload`).
  3. Validate CSV/steps → `staging` → execute & validate output → `validated` → promote `processed._tmp_<run_hex>` → `processed.ds_<out_hex>` (`promoting`).
  4. **One SQLite transaction** inserts output `Dataset` (+ creates/upgrades source `Dataset` to `csv+duckdb` for ELT), marks `status="succeeded"`, and prunes unreferenced terminal runs beyond `500`.
  5. On failure, immediately roll back staging/output/newly-created raw tables and staged CSVs (enqueueing `pending_cleanups` on any failed cleanup).

## 7. Startup Initialization & Crash Recovery

- **Alembic-only schema authority (`backend/app/main.py`):** Runtime `Base.metadata.create_all()` has been removed.
  - Empty DB → `migrate_database()` (`0001_baseline` → `0002_etl_duckdb`) → open DuckDB → `reconcile_on_startup()`.
  - DB at Alembic head with valid ETL schema → open DuckDB → `reconcile_on_startup()`.
  - Verified unmigrated `v0.1.0` DB → logs warning and stays unmodified in legacy-compatible mode (DuckDB not opened).
  - Incompatible unversioned DB or stale Alembic revision → raises `IncompatibleSchemaError` and refuses startup safely.
- **Bidirectional recovery (`etl/recovery.py`)** runs under exclusive startup lock before HTTP traffic: reconciles `.deleting` CSVs → non-terminal `pipeline_runs` (abandoned new-ELT uploads, newly materialized raw tables for still-`csv` sources, orphaned outputs, inconsistent runs) → drops `_tmp_*` → processes `pending_cleanups` → scans both DuckDB→SQLite orphans and SQLite→DuckDB/CSV invariants.
- **Graceful shutdown:** Sets shutdown flag, calls `conn.interrupt()`, waits up to `5s`; if an uninterruptible Pandas thread is still active, leaves the DuckDB handle open for OS teardown.

## 8. Recursive Lineage & Safe Deletion

`DELETE /api/v1/datasets/{id}` enforces leaves-first DAG deletion (`parent_dataset_id ON DELETE RESTRICT` with `PRAGMA foreign_keys=ON`):
1. Acquire exclusive `DUCKDB_RW_LOCK`.
2. Compute recursive descendant closure; reject with `409 code="has_dependents"` when descendants exist and `cascade=false`, or `409 code="repair_required"` for `invalid_table_ref`/`invalid_storage_state`.
3. Rename canonical CSVs (`csv`/`csv+duckdb`) to `.deleting` (reverse-renaming on partial failure; treating `missing_csv` as absent; preserving `unexpected_csv` with a `CRITICAL` log).
4. **One SQLite transaction:** deletes dependent conversations/messages/saved analyses, nulls `pipelines.source_dataset_id`, marks `pipeline_runs` availability flags `0`, inserts `pending_cleanups`, deletes datasets leaves-first.
5. **Only after commit:** drops DuckDB tables and unlinks staged CSVs via `process_pending_cleanups()`.

## 9. Backend & Frontend Structure

```text
backend/
  alembic.ini, migrations/        Alembic 0001_baseline & 0002_etl_duckdb
  app/
    main.py                       FastAPI app, Alembic startup gate, recovery, error handlers
    core/                         config.py, errors.py, local_security.py, request_limits.py
    api/v1/                       datasets, pipelines, analysis, chat, conversations, saved_analyses, exports, health
    etl/                          constants, schemas, validator, csv_contract, sql_safety, arrow_io, quality,
                                  pandas_runner, duckdb_runner, duckdb_store, recovery, service, engine
    services/                     dataset_io, csv_cache, profiling_service, dataset_overview, pdf_report,
                                  chart_excel, multi_chart_excel, ...
    models/                       dataset, conversation, message, saved_analysis, pipeline, pipeline_run, pending_cleanup
frontend/src/
  App.tsx                         5-tab shell (01 Datasets .. 05 Pipelines), theme & view transitions
  pages/                          DatasetsPage, AnalystPage, ChatPage, DashboardPage, PipelinesPage
  components/
    charts/                       VerifiedChart, LazyVerifiedChart (6 chart modes)
    chat/                         Chat UI & conversation history
    pipelines/                    PipelineList, ModeSelector, StepEditor, PreviewDiffPanel, RunHistoryPanel, LineageBadge
  services/                       api.ts, datasetApi.ts, pipelineApi.ts, activeDataset.ts, ...
  types/                          dataset.ts, pipeline.ts, ...
```

## 10. Known Architectural Trade-Offs

- Exclusive `DUCKDB_RW_LOCK` is held across in-memory Pandas `ETL` runs (`v0.2.0` race-freedom choice; concurrent requests wait `2s` then receive `409 storage_busy`).
- Pandas memory usage is best-effort and timeout checks are cooperative between steps.
- Existing `/api/v1/analysis` reads via `read_dataset_df()` rather than pushing SQL directly into DuckDB.
- No account system, tenant isolation, job queue, or public deployment architecture is implemented. See [SECURITY.md](SECURITY.md), [DATABASE.md](DATABASE.md), [API.md](API.md), and [ROADMAP.md](ROADMAP.md).
