# Product Roadmap

> **Project:** DATA / ANALYST
> **Current release:** `v0.2.0` (branch `feat/etl-v020`)
> **Note:** Future items below are proposals, not shipped commitments.

## 1. Completed Milestones

### `v0.1.0` — Verified Analytics MVP
- FastAPI, React 19 / TypeScript / Vite 8, SQLite, local security middleware & request limits.
- CSV dataset upload, preview, profile, bounded in-memory CSV cache.
- Deterministic Pandas analysis, saved analyses, persistent AI Chat conversations, local overview prompts.
- Dashboard with KPIs, 6 chart modes, CSV/PDF/single-chart Excel/multi-chart Excel exports.
- GitHub Actions CI.

### `v0.2.0` — Shared ETL/ELT Engine + DuckDB
- **Phases 0–1 (`ce027b8`):** WAL-safe backup, Alembic `0001_baseline` + `0002_etl_duckdb`, strict `v0.1.0` baseline fingerprint verification, canonical CSV contract, strict Pydantic schemas for 8 core steps, validator & fixtures.
- **Phase 2 (`d36b29a`):** Pinned `duckdb==1.5.6` and `pyarrow==24.0.0`, SQL identifier escaping, Arrow null-bitmap I/O, quality reporting, Pandas `ETL` and DuckDB `ELT` runners, full parity test matrix.
- **Phase 3 (`7054c9a`):** ORM models (`Pipeline`, `PipelineRun`, `PendingCleanup`, lineage columns on `Dataset`), `WriterPreferringRWLock` + `DuckDBStore`, transactional engine, bidirectional startup recovery, `read_dataset_df()` / `read_pipeline_input_df()`, leaves-first cascade deletion, Alembic-only startup lifecycle.
- **Phase 4 (`b5fc05a`):** Exact 10 `/api/v1/pipelines` REST endpoints, rate/upload limits, shared `StructuredHTTPException` top-level `409` envelope, lock-first revalidation.
- **Phase 5 (`319426b`):** `05 / PIPELINES` workspace, 8-step visual editor (`CsvListInput`), ETL/ELT mode toggle, preview diff & validation report, run history & details, `DatasetsPage` lineage badges & two-step cascade-delete dialog.
- **Phase 6 (Gate 6):** Version bumps to `0.2.0`, `RunHistoryPanel` action-row spacing polish, isolated HTTP + Playwright E2E verification, full documentation refresh, `CHANGELOG.md`, and `docs/RELEASE_NOTES_v0.2.0.md`.

## 2. Proposed Post-`v0.2.0` Work

### Performance & Scalability
- Benchmark worst-case `10 MiB / 100k rows / 100 cols` memory & latency across Pandas ETL and DuckDB ELT before raising caps.
- Push `/api/v1/analysis` aggregations directly into DuckDB SQL for DuckDB-backed datasets.
- Narrow the `ETL` exclusive `DUCKDB_RW_LOCK` window so concurrent reads aren't blocked during in-memory Pandas work.

### Additional ETL/ELT Capabilities
- Excel (`.xlsx`) and Parquet ingestion connectors.
- External database / API connectors.
- Additional steps: statistical `fill_nulls` (`mean`/`median`/`mode`), `replace_values`, `derive_column`, `title` case, multi-dataset `JOIN`s.
- CSV-upload dry-run preview before committing ingest.
- Scheduled/recurring pipelines and background execution queue.
- AI-assisted structured pipeline step suggestions (validated strictly before execution).

### UX, Accessibility & Quality
- Multi-level interactive DAG visualization for deep dataset lineage trees.
- Sequential column-name tracking inside `StepEditor` dropdown suggestions after `rename_columns`.
- Resolve `StarletteDeprecationWarning` (`httpx` → `httpx2`) and `/favicon.ico` 404.
- Add `RunHistoryPanel` filter/pagination React component tests and live Gemini smoke check (when API key is provided).
