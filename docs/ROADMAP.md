# Product Roadmap

> **Project:** DATA / ANALYST
> **Current release:** `v0.2.0` (branch `feat/etl-v020`)
> **Note:** Future items below are proposals, not shipped commitments or scheduled dates.

## 1. Completed Milestones

### `v0.1.0` — Verified Analytics MVP
- FastAPI, React 19 / TypeScript / Vite 8, SQLite, local security middleware & request limits.
- CSV dataset upload, preview, profile, and validation.
- Deterministic Pandas analysis, saved analyses, persistent AI Chat conversations.
- Dashboard with KPIs, 6 chart modes, CSV/PDF/single-chart Excel/multi-chart Excel exports.
- Earlier shipped feature commits on `main`:
  - [`d5f8690`](https://github.com/Roshan-R-S/Full-Stack-AI-data-analyst/commit/d5f8690) — Bounded CSV caching (`2` entries / `64 MiB`) and unit tests
  - [`d5dd4a9`](https://github.com/Roshan-R-S/Full-Stack-AI-data-analyst/commit/d5dd4a9) — Local dataset-overview AI Chat prompts and regression tests
  - [`5f59d44`](https://github.com/Roshan-R-S/Full-Stack-AI-data-analyst/commit/5f59d44) — Additional chart modes, editable native Excel chart export, smooth navigation
- GitHub Actions CI (`ruff`, `pytest`, `vitest`, `vite build`).

### `v0.2.0` — Shared ETL/ELT Engine + DuckDB (`feat/etl-v020`)
- **Phases 0–1 (`ce027b8`):** WAL-safe backup, Alembic `0001_baseline` + `0002_etl_duckdb`, strict `v0.1.0` baseline fingerprint verification, canonical CSV contract, strict Pydantic schemas for 8 core steps, validator & fixtures.
- **Phase 2 (`d36b29a`):** Pinned `duckdb==1.5.6` and `pyarrow==24.0.0`, SQL identifier escaping, Arrow null-bitmap I/O, quality reporting, Pandas `ETL` and DuckDB `ELT` runners, full parity test matrix.
- **Phase 3 (`7054c9a`):** ORM models (`Pipeline`, `PipelineRun`, `PendingCleanup`, lineage columns on `Dataset`), `WriterPreferringRWLock` + `DuckDBStore`, transactional engine, bidirectional startup recovery, `read_dataset_df()` / `read_pipeline_input_df()`, leaves-first cascade deletion, Alembic-only startup lifecycle.
- **Phase 4 (`b5fc05a`):** Exact 10 `/api/v1/pipelines` REST endpoints, rate/upload limits, shared `StructuredHTTPException` top-level `409` envelope, lock-first revalidation.
- **Phase 5 (`319426b`):** `05 / PIPELINES` workspace, 8-step visual editor (`CsvListInput`), ETL/ELT mode toggle, preview diff & validation report, run history & details, `DatasetsPage` lineage badges & two-step cascade-delete dialog.
- **Phase 6 (`6783373` + doc enrichment):** Version bumps to `0.2.0` (incl. lockfiles & `/health`), `RunHistoryPanel` `.action-row` spacing polish, isolated HTTP + Playwright MCP E2E verification (`176` backend / `54` frontend tests passing), complete documentation refresh, `CHANGELOG.md`, and `docs/RELEASE_NOTES_v0.2.0.md`.

## 2. Proposed Post-`v0.2.0` Work

### Performance & Scalability
- [ ] Benchmark worst-case `10 MiB / 100k rows / 100 cols` memory & latency across Pandas ETL, DuckDB ELT, PDF, and Excel exports before raising caps.
- [ ] Push `/api/v1/analysis` aggregations directly into DuckDB SQL for DuckDB-backed datasets.
- [ ] Narrow the `ETL` exclusive `DUCKDB_RW_LOCK` window so concurrent reads aren't blocked during in-memory Pandas work.

### Additional ETL/ELT Capabilities
- [ ] Excel (`.xlsx`) and Parquet ingestion connectors with independent validation.
- [ ] External database / API connectors.
- [ ] Additional deterministic steps: statistical `fill_nulls` (`mean`/`median`/`mode`), `replace_values`, `derive_column`, `title` case, multi-dataset `JOIN`s.
- [ ] CSV-upload dry-run preview before committing ingest.
- [ ] Scheduled/recurring pipelines and background execution queue.
- [ ] AI-assisted structured pipeline step suggestions (validated strictly before execution).

### UX, Accessibility & Quality
- [ ] Capture versioned real UI screenshots and a short walkthrough/demo.
- [ ] Multi-level interactive DAG visualization for deep dataset lineage trees.
- [ ] Sequential column-name tracking inside `StepEditor` dropdown suggestions after `rename_columns`.
- [ ] Audit contrast, keyboard focus order, and narrow-screen overflow across all 5 workspaces.
- [ ] Add `RunHistoryPanel` filter/pagination React component tests and live Gemini smoke check (when API key is provided).
- [ ] Resolve `StarletteDeprecationWarning` (`httpx` → `httpx2`) and pre-existing `/favicon.ico` 404.

### Multi-User or Hosted Deployment (Requires Separate Design)
- [ ] Authentication, accounts, session handling, RBAC, and per-user dataset isolation.
- [ ] TLS, secure object storage, per-client quotas, audit logging, secret management, and incident procedures.

*Localhost restrictions do not substitute for any of the hosting requirements above.*

## 3. Release Checklist

- [ ] `git status --short` clean on target branch.
- [ ] Backend: `uv run --project .\backend ruff check .\backend\app .\backend\migrations .\backend\tests` and `pytest -q`.
- [ ] Frontend: `npm.cmd --prefix .\frontend run test`, `typecheck`, and `build`.
- [ ] Isolated E2E verified; no committed credentials, real datasets, `data/app.db`, `*.bak`, or `*.duckdb`.
- [ ] Version metadata consistent across `pyproject.toml`, `uv.lock`, `main.py`, `health.py`, `package.json`, `package-lock.json`, and footer.
- [ ] Docs, links, `CHANGELOG.md`, and release notes verified before tagging/publishing.

## 4. References

[Root README](../README.md) · [PRD](PRD.md) · [Architecture](ARCHITECTURE.md) · [API](API.md) · [Database](DATABASE.md) · [Security](SECURITY.md) · [Release Notes v0.2.0](RELEASE_NOTES_v0.2.0.md)
