# Changelog

All notable changes to DATA / ANALYST are documented in this file.

## [0.2.0] - 2026-12-20

### Added
- **Shared ETL/ELT Pipeline Engine (`backend/app/etl/`):**
  - Declarative `PipelineSpec` with 8 core transformations (`trim_strings`, `drop_nulls`, `fill_nulls` constant-only, `deduplicate`, `cast_type`, `rename_columns`, `drop_columns`, `filter_rows`), max 25 steps, strict Pydantic validation (`extra="forbid"`, exact case-sensitive columns, booleans rejected for numeric fields).
  - Dual execution runners sharing identical contracts: **Pandas (`ETL`)** and **DuckDB SQL (`ELT`)**.
  - Pinned dependencies: `duckdb==1.5.6` and `pyarrow==24.0.0`.
  - Canonical all-text UTF-8/RFC-4180 CSV pre-validation (`etl/csv_contract.py`) with strict quote-placement scanner, row-width enforcement, blank-line rejection, reserved `_row_id` check, and preserved leading zeros.
  - Logical `_row_id` ordering assigned on ingestion and retained across chained runs (`A → B → C`), hidden from user-facing reads and exports via `read_dataset_df()`.
  - Explicit PyArrow null-bitmap conversion (`NaN` → SQL `NULL`) and typed Arrow→Pandas reads (`Int64`, `boolean`, `string`, `float64`, `date`, `datetime64[us]`).
  - SQL identifier quoting/validation and `pending_cleanups.target_ref` allowlist (`etl/sql_safety.py`).
  - `WriterPreferringRWLock` (`2s` bounded wait → `409 code="storage_busy"`), single-process DuckDB store (`512MB`, 2 threads), and graceful shutdown.
  - Pre-allocated deterministic IDs, single SQLite finalization transaction, immediate rollback on failure, bidirectional startup recovery (`etl/recovery.py`), and bounded run history (500 unreferenced terminal runs).
- **Database Migrations & Lineage (`backend/migrations/`):**
  - Alembic setup (`0001_baseline`, `0002_etl_duckdb`) with `PRAGMA foreign_keys=ON`, WAL-safe `backup_sqlite_db()`, and strict `verify_v010_baseline_schema()`.
  - New tables: `pipelines`, `pipeline_runs`, `pending_cleanups`.
  - Additive `datasets` columns: `layer`, `storage_backend`, `storage_status` (`VARCHAR(24)`), `duckdb_table`, `parent_dataset_id` (`ON DELETE RESTRICT`), `pipeline_run_id`, `ingestion_mode`.
  - Recursive leaves-first cascade deletion (`DELETE /api/v1/datasets/{id}?cascade=true`) committing SQLite metadata + `pending_cleanups` before dropping DuckDB tables or unlinking staged CSVs.
- **Pipeline REST API (`backend/app/api/v1/pipelines.py`):**
  - 10 endpoints registered with static routes strictly before `/{pipeline_id}`: `POST /pipelines/preview`, `POST /pipelines/ingest`, `POST /pipelines/run`, `GET /pipelines/runs`, `GET /pipelines/runs/{run_id}`, `GET /pipelines`, `POST /pipelines`, `GET /pipelines/{pipeline_id}`, `PUT /pipelines/{pipeline_id}`, `DELETE /pipelines/{pipeline_id}`.
  - Shared `StructuredHTTPException` (`backend/app/core/errors.py`) emitting top-level `{"detail": "...", "code": "..."}` for `409` responses (`storage_busy`, `has_dependents`, `repair_required`).
  - Rate limits (`pipeline-run: 12/min`, `pipeline-preview: 30/min`) and `UPLOAD_BODY_LIMIT` (`12 MiB`) extended to `POST /api/v1/pipelines/ingest`.
- **Frontend `05 / PIPELINES` Workspace (`frontend/src/`):**
  - New `PipelinesPage` with numbered workflow (`01 Definition`, `02 Source & Mode`, `03 Transformations`, `04 Preview & Validate`, `05 Execute`, `06 Run History`).
  - Reusable components: `PipelineList`, `ModeSelector`, `StepEditor` (all 8 steps with controlled `CsvListInput`), `PreviewDiffPanel`, `RunHistoryPanel`, `LineageBadge`.
  - `DatasetsPage` lineage badges, parent/child navigation links, explicit two-step cascade-delete `alertdialog`, and `repair_required` alert.
  - Backward-compatible `ApiError` extension preserving optional `code` and structured `payload`.
- **Documentation & Tests:**
  - Updated `README.md` and `docs/{API,ARCHITECTURE,DATABASE,PRD,ROADMAP,SECURITY}.md`; added `docs/RELEASE_NOTES_v0.2.0.md`.
  - Expanded suite to `176` collected backend tests (`175 passed, 1 skipped, 1 warning` — pre-existing Starlette/`httpx` deprecation warning; `test_migration_against_copy_of_real_local_db` skips when local `data/app.db` is absent or already migrated, while the self-contained `v0.1.0` fixture migration test continues to run) and `54` frontend tests. *(Known verification caveat: live Gemini-backed pipeline planning was not exercised during deterministic ETL/ELT verification.)*

### Changed
- `backend/app/main.py` now uses Alembic exclusively for schema initialization (removed runtime `Base.metadata.create_all()`).
- Bumped version strings to `0.2.0` (`backend/pyproject.toml`, `backend/app/main.py`, `backend/app/api/v1/health.py`, `frontend/package.json`, `frontend/package-lock.json`) and updated app footer to `DATA / ANALYST — v0.2.0`.
- Added `.action-row` flex spacing around inspect buttons in `RunHistoryPanel.tsx`.
- All existing `v0.1.0` dataset, analysis, chat, saved-analysis, and export endpoints read seamlessly through `read_dataset_df()` across both CSV and DuckDB datasets.

### Fixed
- Deadlock in `DuckDBStore._ensure_open()` calling `open()` while holding non-reentrant `_conn_lock`.
- `CsvListInput` in `StepEditor.tsx` preventing trailing commas from being stripped during typing.
- `db.expire_all()` lock-first metadata revalidation in `preview_pipeline()` and `execute_pipeline_run()`.
- Dynamic runtime resolution of `PREVIEW_MAX_OUTPUT_ROWS` and `PREVIEW_MAX_RESPONSE_BYTES` in `_truncate_preview_rows()`.
- Pipeline workspace control-height and spacing normalization, consistent step-editor alignment, and responsive layout/mobile overflow fixes (`frontend/src/index.css`).

## [0.1.0] - 2026-10-18

- Initial verified analytics MVP: CSV upload/preview/profile, deterministic Pandas analysis, Gemini AI Chat with local dataset-overview fallback, persistent conversations, saved analyses, Dashboard with 6 chart modes, CSV/PDF/single-chart Excel/multi-chart Excel exports, local security middleware, request limits, and GitHub Actions CI.
