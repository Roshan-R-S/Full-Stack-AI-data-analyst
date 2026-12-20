# Product Requirements Document (PRD)

**Product:** DATA / ANALYST
**Current Version:** `v0.2.0`
**Product type:** Local-first single-user data engineering and analytics workspace
**Owner:** Roshan RS

## 1. Product Summary

DATA / ANALYST lets a local user ingest CSV data, build reusable **ETL (Pandas)** and **ELT (DuckDB SQL)** transformation pipelines from a single declarative specification, validate and preview results before writing, inspect dataset lineage, run reproducible Pandas analytics, ask questions in natural language, visualize results, and export CSV/PDF/Excel reports.

> **Core principle:** The LLM proposes and explains; deterministic engines (Pandas / DuckDB SQL) calculate and transform. Neither clients nor Gemini may execute arbitrary SQL or Python.

## 2. Implemented Scope (`v0.2.0`)

- **01 / Datasets:** Legacy CSV upload, preview, profile, `RAW`/`PROCESSED` & `CSV`/`DUCKDB`/`CSV+DUCKDB` & `ETL`/`ELT` badges, storage health indicators, parent/child lineage links, and explicit two-step cascade deletion.
- **02 / Analysis:** Validated grouping, filtering, sorting, 6 aggregations, saved plans, CSV/PDF/single-chart Excel exports across both CSV-backed and DuckDB-backed processed datasets.
- **03 / AI Chat:** Local dataset-overview responses (`local-profile`) without an API key, Gemini-assisted structured planning when configured, persisted SQLite conversations.
- **04 / Dashboard:** KPI cards, grouped analytics, 6 chart modes, single & multi-chart Excel exports.
- **05 / Pipelines (`v0.2.0`):**
  - Reusable pipeline CRUD (`GET/POST/PUT/DELETE /api/v1/pipelines`).
  - Dual execution modes (`ETL` via Pandas, `ELT` via DuckDB SQL) sharing one declarative `PipelineSpec` (8 core steps, max 25 steps).
  - Existing dataset execution and new CSV upload ingestion (`POST /api/v1/pipelines/ingest`).
  - Zero-write dry-run preview & `ValidationReport` diff for stored datasets (`POST /api/v1/pipelines/preview`).
  - Paginated & filterable run history and full run detail snapshots (`GET /api/v1/pipelines/runs*`).
  - Deterministic hidden `_row_id` preservation across chained runs (`A → B → C`), stripped from user-visible reads and exports.
  - Alembic-only database initialization/upgrades (`0001_baseline` → `0002_etl_duckdb`), crash recovery, and safe lineage deletion (`409 has_dependents` / `repair_required` / `storage_busy`).

## 3. Core User Journeys

1. **Upload & Explore:** Upload a CSV → inspect preview/profile/quality metrics → manage storage & lineage.
2. **Build, Preview & Run a Pipeline:** Create/select pipeline → choose source (`Existing Dataset` or `New CSV Upload`) and mode (`ETL` or `ELT`) → configure up to 25 steps from the 8 supported types → preview & validate (for stored datasets) → execute → inspect run history & output dataset.
3. **Downstream Reuse:** Open any processed DuckDB dataset directly inside `02 / ANALYSIS`, `03 / AI CHAT`, `04 / DASHBOARD`, and CSV/PDF/Excel exports.
4. **Safe Deletion:** Attempting to delete a dataset with downstream children returns `409 code="has_dependents"` displaying affected datasets, conversations, and saved analyses; deletion requires an explicit second confirmation (`?cascade=true`).

## 4. Transformation Requirements (`v0.2.0` — 8 Core Steps)

`trim_strings`, `drop_nulls`, `fill_nulls` (constants only), `deduplicate`, `cast_type`, `rename_columns`, `drop_columns`, `filter_rows`.

## 5. Explicitly Out of Scope / Deferred

- Multi-user authentication, accounts, RBAC, tenancy, public/Internet deployment.
- Excel (`.xlsx`) / Parquet ingestion, external DB/API connectors.
- Multi-dataset `JOIN`s, scheduled pipelines, background job queues.
- Statistical `fill_nulls` (`mean`/`median`/`mode`), `date`/`timestamp` fill, `replace_values`, `derive_column`, `title` case.
- CSV-upload dry-run preview (only stored datasets support `/pipelines/preview`).
- DuckDB SQL pushdown inside `/api/v1/analysis`.
- AI-generated pipeline steps.
- Zero-OS-temp-disk streaming uploads (Starlette `SpooledTemporaryFile` caveat documented).
- Locale-sensitive / 1-to-many Unicode case parity (e.g., German `ß`, Turkish `İ`/`ı`).
