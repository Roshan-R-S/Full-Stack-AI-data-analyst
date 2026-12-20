# System Architecture

> **DATA / ANALYST (`v0.2.0`)** — local-first data engineering and analytics architecture.

## 1. Overview

`v0.2.0` adds a **shared declarative ETL/ELT pipeline engine** and **DuckDB** alongside the existing React + FastAPI + Pandas + SQLite stack.

| Responsibility | Engine / Location |
|---|---|
| OLTP metadata, chats, saved plans, pipelines, run history, cleanup queue | **SQLite** (`data/app.db`, managed exclusively via **Alembic**) |
| Analytical `raw.*` and `processed.*` tables | **DuckDB** (`data/analytics.duckdb`, `512MB` cap, 2 threads) |
| Retained raw uploads (`raw` / `ELT` modes) | Local CSV files (`data/uploads/<uuid>.csv`) |
| `ETL` in-memory transforms & existing analytics endpoints | **Pandas** + **PyArrow** |
| `ELT` post-load SQL transforms | **DuckDB SQL** (double-quoted identifiers + bound `?` params) |
| Optional NL planning & explanation | **Google Gemini** (`google-genai`, no direct SQL/Python execution) |

```mermaid
flowchart TD
    User[Local User / Browser] --> UI[React 19 + TypeScript + Vite 8]
    UI -->|/api/v1| API[FastAPI + LocalRequestGuard + StructuredHTTPException]
    API --> Datasets[Datasets / Analysis / Chat / Exports]
    API --> Pipelines[Pipelines API /api/v1/pipelines]
    Pipelines --> Engine[etl/engine.py]
    Engine --> Lock[Writer-Preferring DUCKDB_RW_LOCK]
    Lock --> ETL[Pandas Runner -> PyArrow -> processed._tmp_*]
    Lock --> ELT[DuckDB Runner -> raw.ds_* -> SQL -> processed._tmp_*]
    ETL --> Promote[Promote processed.ds_* + Single SQLite Finalization Tx]
    ELT --> Promote
    Promote --> Bridge[services/dataset_io.py read_dataset_df / read_pipeline_input_df]
    Bridge --> Datasets
    Datasets --> SQLite[(SQLite data/app.db)]
    Promote --> SQLite
    Promote --> DuckDB[(DuckDB data/analytics.duckdb)]
```

## 2. ETL vs. ELT Execution & Data Flow

Both modes share `PipelineSpec` (`etl/schemas.py`), sequential exact-case schema validation (`etl/validator.py`), canonical all-text UTF-8/RFC-4180 CSV pre-validation (`etl/csv_contract.py`), and `ValidationReport` aggregation (`etl/quality.py`):

- **Canonical `_row_id`:** Every canonical CSV load assigns monotonic `BIGINT` `_row_id` starting at `0` in logical data-record order (in DuckDB `1.5.6`, `read_csv` does not support `file_row_number`, so `_write_ordinal_csv()` writes logical ordinals during `csv.reader` pre-validation). Existing processed tables retain `_row_id` across chained `A → B → C` runs. All DuckDB→Pandas reads order by `"_row_id" ASC`.
- **Two distinct read boundaries (`services/dataset_io.py`):**
  - `read_dataset_df()` — public bridge used by Datasets, Analysis, AI Chat, Dashboard, and Exports; **always strips `_row_id`**, returns typed nullable Arrow-mapped columns (`Int64`, `boolean`, `string`, `float64`, `date`, `datetime64[us]`).
  - `read_pipeline_input_df()` — internal pipeline reader; **preserves `_row_id`**.
- **Pandas→DuckDB persistence (`etl/arrow_io.py`):** Explicitly constructs PyArrow tables with null bitmaps so Pandas `float64` `NaN` becomes true SQL `NULL` (verified via `SELECT col IS NULL`).
- **Preview isolation:** `POST /pipelines/preview` runs ETL in memory or ELT on an ephemeral `:memory:` DuckDB connection (`max 10,000` input rows, `allow_empty=True`), writing zero SQLite rows or DuckDB tables.

## 3. Locking, Concurrency & Transaction Boundaries

- **Single worker constraint:** Deploy with `--workers 1`. DuckDB fails fast if another process holds the file lock.
- **`WriterPreferringRWLock` (`etl/duckdb_store.py`):** Concurrent readers use isolated `conn.cursor()` handles; waiting writers block new readers to prevent starvation. Both readers and writers wait up to `2s` before returning `409 code="storage_busy"` (`Retry-After: 2`).
- **Strict lock order:** Always `DUCKDB_RW_LOCK` → short SQLite write transaction. Readers call `db.expire_all()` after acquiring the lock to revalidate metadata against concurrent deletes.
- **Pre-allocation & single finalization tx (`etl/engine.py`):**
  1. Acquire exclusive `DUCKDB_RW_LOCK`.
  2. Insert `pipeline_runs` (`status="pending"`, pre-allocated IDs, deterministic table names, `intended_raw_table` for all CSV-backed ELT runs, `is_new_source_upload`).
  3. Validate CSV/steps → `staging` → execute & validate output → `validated` → promote `processed._tmp_<run_hex>` → `processed.ds_<out_hex>` (`promoting`).
  4. **One SQLite transaction** inserts output `Dataset` (+ creates/upgrades source `Dataset` to `csv+duckdb` for ELT), marks `status="succeeded"`, and prunes unreferenced terminal runs beyond `500`.
  5. On failure, immediately roll back staging/output/newly-created raw tables and staged CSVs (enqueueing `pending_cleanups` on any failed cleanup).

## 4. Startup Initialization & Crash Recovery

- **Alembic-only schema authority (`backend/app/main.py`):** Runtime `Base.metadata.create_all()` has been removed.
  - Empty DB → `migrate_database()` (`0001_baseline` → `0002_etl_duckdb`) → open DuckDB → `reconcile_on_startup()`.
  - DB at Alembic head with valid ETL schema → open DuckDB → `reconcile_on_startup()`.
  - Verified unmigrated `v0.1.0` DB → logs warning and remains unmodified in legacy-compatible mode (DuckDB not opened).
  - Incompatible unversioned DB or stale Alembic revision → raises `IncompatibleSchemaError` and refuses startup safely.
- **Bidirectional recovery (`etl/recovery.py`)** runs under exclusive startup lock before HTTP traffic:
  1. Reconciles `.deleting` CSV files against `datasets` and `pending_cleanups` (restores surviving CSVs, finishes committed deletes, quarantines ambiguous files).
  2. Reconciles stale non-terminal `pipeline_runs` (cleans abandoned new-ELT uploads, drops newly materialized raw tables for still-`csv` sources, preserves pre-existing `csv+duckdb` raw tables, drops orphaned outputs, logs `CRITICAL` on inconsistent states).
  3. Drops leftover `processed._tmp_*` tables.
  4. Processes `pending_cleanups` idempotently.
  5. Performs bidirectional scan (DuckDB→SQLite orphan drop; SQLite→DuckDB/CSV invariant classification into `ok`, `missing_table`, `missing_csv`, `unexpected_csv`, `invalid_table_ref`, `invalid_storage_state`).
- **Graceful shutdown:** Sets shutdown flag, calls `conn.interrupt()`, waits up to `5s`; if an uninterruptible Pandas thread is still active, leaves the DuckDB handle open for OS teardown instead of closing underneath it.

## 5. Recursive Lineage & Safe Deletion

`DELETE /api/v1/datasets/{id}` enforces leaves-first DAG deletion (matching `parent_dataset_id ON DELETE RESTRICT` with `PRAGMA foreign_keys=ON`):
1. Acquire exclusive `DUCKDB_RW_LOCK`.
2. Compute recursive descendant closure; reject with `409 code="has_dependents"` when descendants exist and `cascade=false`, or `409 code="repair_required"` for `invalid_table_ref`/`invalid_storage_state`.
3. Rename canonical CSVs (`csv`/`csv+duckdb`) to `.deleting` (reverse-renaming on partial failure; treating `missing_csv` as already absent; leaving `unexpected_csv` untouched with a `CRITICAL` log).
4. **One SQLite transaction:** deletes dependent conversations/messages/saved analyses, nulls `pipelines.source_dataset_id`, marks `pipeline_runs` availability flags `0`, inserts `pending_cleanups`, deletes datasets leaves-first.
5. **Only after commit:** drops DuckDB tables and unlinks staged CSVs via `process_pending_cleanups()`.

## 6. Backend & Frontend Structure

```text
backend/
  alembic.ini, migrations/        Alembic 0001_baseline & 0002_etl_duckdb
  app/
    main.py                       FastAPI app, Alembic startup gate, recovery, error handlers
    core/                         config.py, errors.py, local_security.py, request_limits.py
    api/v1/                       datasets, pipelines, analysis, chat, conversations, saved_analyses, exports, health
    etl/                          constants, schemas, validator, csv_contract, sql_safety, arrow_io, quality,
                                  pandas_runner, duckdb_runner, duckdb_store, recovery, service, engine
    services/dataset_io.py        read_dataset_df, read_pipeline_input_df, delete_dataset_artifacts
    models/                       dataset, conversation, message, saved_analysis, pipeline, pipeline_run, pending_cleanup
frontend/src/
  App.tsx                         5-tab shell (01 Datasets .. 05 Pipelines)
  types/                          dataset.ts, pipeline.ts, ...
  services/                       api.ts, datasetApi.ts, pipelineApi.ts, activeDataset.ts, ...
  pages/                          DatasetsPage, AnalystPage, ChatPage, DashboardPage, PipelinesPage
  components/pipelines/           PipelineList, ModeSelector, StepEditor, PreviewDiffPanel, RunHistoryPanel, LineageBadge
```

## 7. Known Architectural Trade-Offs

- Exclusive `DUCKDB_RW_LOCK` is held across in-memory Pandas `ETL` runs (`v0.2.0` race-freedom choice; concurrent requests wait `2s` then receive `409 storage_busy`).
- Pandas memory usage is best-effort and timeout checks are cooperative between steps.
- Existing `/api/v1/analysis` reads via `read_dataset_df()` rather than pushing SQL directly into DuckDB.
