# Product Requirements Document (PRD)

**Product:** DATA / ANALYST
**Current Version:** `v0.2.0`
**Product type:** Local-first single-user data engineering and analytics workspace
**Owner:** Roshan RS

## 1. Product Summary

DATA / ANALYST lets a user upload CSV data, inspect quality/structure, build reusable **ETL (Pandas)** and **ELT (DuckDB SQL)** transformation pipelines from a single declarative specification, validate and preview results before writing, inspect dataset lineage, run reproducible Pandas analytics, ask supported questions using Gemini-assisted planning, save analyses and conversations, inspect visualizations, and export verified results.

> **Core principle:** The LLM proposes and explains; deterministic engines (Pandas / DuckDB SQL) calculate and transform. Numerical conclusions must be traceable to validated operations over the dataset.

## 2. Intended Users & Problem

- **Data-analysis learners** exploring data cleaning, filtering, grouping, aggregations, and evidence-backed answers.
- **Developers and technical reviewers** evaluating a full-stack AI + data engineering application.
- **Individual analysts** prototyping small-to-moderate local CSV workflows without setting up servers or cloud infrastructure.

Pure chat interfaces risk unsupported arithmetic, while ad-hoc scripts make repeatable cleaning harder to audit. This application separates declarative planning from deterministic execution and preserves audit history locally.

## 3. Goals & Measures

| ID | Goal | Evidence in `v0.2.0` |
|---|---|---|
| G-01 | Make CSV structure understandable | Preview, column types, missing values, duplicates, and storage/health badges |
| G-02 | Enable repeatable ETL and ELT cleaning | Shared 8-step `PipelineSpec` executed via Pandas (`ETL`) or DuckDB SQL (`ELT`) with parity tests |
| G-03 | Produce trustworthy numeric answers | Validated plans, deterministic Pandas/DuckDB execution, `_row_id` determinism, `ValidationReport` |
| G-04 | Reduce repetitive effort | Saved pipelines, run history, persistent chat, saved analyses, bounded legacy CSV cache |
| G-05 | Protect data integrity and lineage | Alembic migrations, crash recovery, `pending_cleanups`, explicit two-step cascade delete |
| G-06 | Enable effective comparison & sharing | Dashboard KPIs, 6 eligible chart modes, CSV, PDF, and editable native Excel chart exports |
| G-07 | Keep local development safe by default | Loopback Host/Origin checks, bounded inputs/rates, SQL identifier escaping, formula-safe exports |
| G-08 | Demonstrate maintainable engineering | `176` backend tests, `54` frontend tests, Ruff, TypeScript/Vite build, GitHub Actions CI, and docs |

## 4. Core User Journeys

1. **Explore a dataset (`01 / DATASETS`):** Upload a CSV → inspect preview, profile, column types, storage badges, and lineage → jump to Analysis, AI Chat, Dashboard, or Pipelines.
2. **Build, preview & run a pipeline (`05 / PIPELINES`):** Create/load a pipeline → choose `Existing Dataset` or `New CSV Upload` and `ETL / PANDAS` or `ELT / DUCKDB SQL` → configure up to 25 ordered steps → click `PREVIEW & VALIDATE` (stored datasets) → execute → inspect `06 / RUN HISTORY` and jump to output dataset.
3. **Run analysis & save plans (`02 / ANALYSIS`):** Choose any CSV or DuckDB processed dataset → group/filter/aggregate/sort/limit → save, reload, update, rerun, or export CSV/PDF/single-chart Excel.
4. **Ask the AI analyst (`03 / AI CHAT`):** Submit a natural-language question → receive either a local `local-profile` overview (no API key) or Gemini-planned Pandas-verified answer + evidence → persist conversation history.
5. **Explore the dashboard (`04 / DASHBOARD`):** View KPIs, grouped analytics, and 6 eligible chart types → export single or 2–6 multi-chart editable Excel workbooks.
6. **Delete safely:** Non-cascade delete on a dataset with children returns `409 code="has_dependents"` displaying affected datasets, conversations, and saved analyses; requires explicit second user confirmation (`?cascade=true`).

## 5. Functional Requirements — Implemented (`v0.2.0`)

- **FR-01 Dataset management:** `.csv` upload (≤10 MiB, 100k rows, 100 cols), UUID storage, preview/profile/quality stats, `RAW`/`PROCESSED` & `CSV`/`DUCKDB`/`CSV+DUCKDB` & `ETL`/`ELT` badges, storage health classification, parent/child lineage links, explicit cascade delete.
- **FR-02 ETL/ELT pipeline engine:** Shared 8 core steps (`trim_strings`, `drop_nulls`, `fill_nulls` constant-only, `deduplicate`, `cast_type`, `rename_columns`, `drop_columns`, `filter_rows`), max 25 steps, strict Pydantic validation, exact case-sensitive sequential schema evolution, canonical all-text CSV contract, deterministic `_row_id` (hidden from user reads/exports), `ETL` Pandas & `ELT` DuckDB SQL parity, PyArrow null-bitmap persistence (`NaN` → SQL `NULL`).
- **FR-03 Pipeline API & workspace:** 10 `/api/v1/pipelines` endpoints (CRUD, zero-write preview, ingest, run with XOR `pipeline_id`/`steps`, paginated/filterable run history & detail snapshots), `05 / PIPELINES` numbered workflow UI, `CsvListInput`, `ValidationReport` diff.
- **FR-04 Storage, recovery & migrations:** Alembic-only schema lifecycle (`0001_baseline`, `0002_etl_duckdb`), strict `v0.1.0` fingerprint verification, WAL-safe backups, `WriterPreferringRWLock` (`2s` wait → `409 storage_busy`), single SQLite finalization tx, bidirectional startup recovery, `pending_cleanups` allowlist, bounded 500-run history retention.
- **FR-05 Analysis & persistence:** 6 aggregations, 8 filter operators, ≤3 groups, ≤5 metrics, ≤10 filters, limit 1–100, saved analyses CRUD/rerun across both CSV and DuckDB datasets.
- **FR-06 AI analyst:** Questions 5–500 chars, schema-constrained Gemini planning, Pandas execution, evidence-grounded explanation with fallback, `local-profile` overview without Gemini, persistent conversations (list/view/rename/delete).
- **FR-07 Visualizations & exports:** 6 Recharts modes (lazy-loaded), eligibility guards (Pie/Donut nonnegative additive; Line/Area ordered axis), `Other` grouping beyond 12 slices, formula-safe CSV, ReportLab PDF, native single/multi/dashboard Excel exports (Analysis & Dashboard only; not AI Chat).
- **FR-08 Safety & local security:** Loopback Host/Origin checks, size caps, rate limits, server-only Gemini key, SQL identifier escaping, sanitized errors.

## 6. Non-Functional Requirements

| Attribute | Status in `v0.2.0` |
|---|---|
| Correctness | Verified by `176` backend tests (incl. Pandas/DuckDB parity suite) and `54` frontend tests |
| Reliability | Atomic SQLite finalization, rollback on failure, bidirectional startup recovery verified |
| Responsiveness | Lazy-loaded Recharts bundle, bounded legacy CSV cache (`2` items / `64 MiB`), DuckDB `512MB` cap; formal near-limit benchmarks pending |
| Accessibility | Keyboard-navigable tabs, labeled controls, `aria-live` status, `alertdialog` confirmation, reduced-motion transitions |
| Privacy | Local storage, bounded Gemini payload, ETL no-persistent-raw guarantee (OS temp-file caveat documented) |
| Security | Local-only guardrails; **not** hardened for public/multi-user hosting |

## 7. UI/UX Direction

Nothing-inspired monochrome dark/light visual language using `Doto`, `Space Mono`, and `Space Grotesk`, compact metadata labels, restrained red/green/amber accents, horizontal-scroll table wrappers, responsive breakpoints (`960px`, `700px`), smooth transitions, and `prefers-reduced-motion` support.

## 8. Explicitly Out of Scope / Deferred

- Multi-user authentication, accounts, RBAC, tenancy, cloud/public SaaS deployment.
- Excel (`.xlsx`) / Parquet ingestion, external DB/API connectors, multi-dataset `JOIN`s.
- Scheduled/recurring pipelines, background job queues, streaming/distributed ingestion.
- Statistical `fill_nulls` (`mean`/`median`/`mode`), `date`/`timestamp` fill, `replace_values`, `derive_column`, `title` case.
- CSV-upload dry-run preview (stored datasets only).
- DuckDB SQL pushdown inside `/api/v1/analysis`, AI-generated pipeline steps.
- Zero-OS-temp-disk streaming uploads; locale-sensitive / 1-to-many Unicode case parity (`ß`, `İ`/`ı`).

## 9. Documentation Index

[Root README](../README.md) · [API](API.md) · [Architecture](ARCHITECTURE.md) · [Database](DATABASE.md) · [Roadmap](ROADMAP.md) · [Security](SECURITY.md) · [Release Notes v0.2.0](RELEASE_NOTES_v0.2.0.md)
