# DATA / ANALYST `v0.2.0` — Release Notes

**Release date:** 2026-12-20
**Branch:** `main`

`v0.2.0` evolves DATA / ANALYST from a CSV analysis workspace into a local-first **data engineering and analytics platform** by adding a shared declarative **ETL/ELT pipeline engine**, **DuckDB** analytical storage, **Alembic** migrations, deterministic crash recovery, dataset lineage, and the new **`05 / PIPELINES`** workspace — while keeping all `v0.1.0` features intact.

## What's New for Users

- **New `05 / PIPELINES` workspace:** Create, edit, save, reuse, and delete transformation pipelines through a structured six-step workflow.
- **Choose `ETL` or `ELT` per run:**
  - **`ETL / PANDAS`** transforms data in memory before loading (no persistent raw CSV or raw table saved during new CSV ingest).
  - **`ELT / DUCKDB SQL`** retains raw source data in DuckDB and executes compiled SQL transforms post-load.
- **8 visual transformation steps (up to 25 per pipeline):** `trim_strings`, `drop_nulls`, `fill_nulls` (constant), `deduplicate`, `cast_type`, `rename_columns`, `drop_columns`, and `filter_rows`.
- **Zero-write dry-run preview & validation report:** Inspect before/after schemas, sample rows, row drops, nulls before/after, duplicates removed, cast errors, and warnings before committing a run on any stored dataset.
- **Run history & audit snapshots:** Filter by pipeline, dataset, mode, or status; paginate executions; inspect executed step JSON snapshots and validation reports; jump straight to source or output datasets.
- **Dataset lineage & safe cascade deletion:** `01 / DATASETS` displays `RAW`/`PROCESSED`, `CSV`/`DUCKDB`/`CSV+DUCKDB`, and `ETL`/`ELT` badges plus clickable parent/child links. Deleting a dataset with downstream outputs opens an explicit confirmation dialog showing affected datasets, conversations, and saved analyses before allowing `?cascade=true`.
- **Seamless downstream integration:** Processed DuckDB datasets work directly across `02 / ANALYSIS`, `03 / AI CHAT`, `04 / DASHBOARD`, and CSV/PDF/Excel exports with typed columns (`Int64`, `float64`) preserved and internal `_row_id` hidden.

## Technical Highlights

- **Strict separation of concerns:** SQLite (`data/app.db`) for OLTP metadata and queues; DuckDB (`data/analytics.duckdb`, `512MB` cap) for analytical tables; Pandas + PyArrow (`duckdb==1.5.6`, `pyarrow==24.0.0`).
- **Alembic-only schema authority:** `0001_baseline` + `0002_etl_duckdb` with WAL-safe backup helper and exact `v0.1.0` schema fingerprint verification. Runtime `Base.metadata.create_all()` has been removed.
- **Deterministic reliability:** Pre-allocated table names/IDs, single SQLite finalization transaction, `WriterPreferringRWLock` (`2s` wait → `409 code="storage_busy"`), bidirectional startup recovery, and `pending_cleanups` allowlist.
- **No arbitrary code execution:** Neither clients nor LLMs can execute raw SQL or Python. All SQL identifiers are double-quoted and validated exact-case; values are parameterized.
- **Consistent structured `409` envelope:** Shared `StructuredHTTPException` returns top-level `{"detail": "...", "code": "..."}` across `storage_busy`, `has_dependents`, and `repair_required`.

## Upgrading from `v0.1.0`

1. Stop the backend server.
2. Back up and migrate `data/app.db` using the helper (uses SQLite's online backup API and verifies the exact `v0.1.0` fingerprint before upgrading):
   ```powershell
   uv run --project .\backend python -c "from pathlib import Path; import sys; sys.path.insert(0, 'backend'); from app.db.migration_helper import backup_sqlite_db, migrate_database; db = Path('data/app.db'); print('backup:', backup_sqlite_db(db)); print('outcome:', migrate_database(db))"
   ```
3. Start the backend with `--workers 1`.

*(Existing unmigrated `v0.1.0` databases still start safely in legacy-compatible mode with a warning and remain unmodified until migrated.)*

## Verification Summary

| Check | Result |
|---|---|
| Backend Ruff (`app`, `migrations`, `tests`) | Passed (`All checks passed!`) |
| Backend `pytest -q` | `176` collected (`175 passed, 1 skipped, 1 warning` — pre-existing `StarletteDeprecationWarning` for `httpx`; `test_migration_against_copy_of_real_local_db` skips when local `data/app.db` is absent or already migrated, while the self-contained `v0.1.0` fixture migration test continues to run) |
| Frontend Vitest | `11/11` files, `54/54` tests passed |
| TypeScript (`tsc --noEmit`) & Vite build | Passed |
| Isolated E2E (HTTP + Playwright MCP browser) | Passed across upload, preview (zero writes), ETL & ELT runs, `Int64`/leading-zero checks, zero `_row_id` leakage, Analysis, local AI Chat overview, CSV/PDF/single-chart XLSX/multi-chart XLSX exports, failed ingest rollback, pipeline delete preserving history, and two-step cascade delete. Live `data/app.db` SHA-256 unchanged. |

## Known Limitations

- **Live Gemini-backed planning was not tested** during `v0.2.0` release verification (no external API key used; covered by mocked backend tests).
- **Single-user, single-worker local app** (`--workers 1`, no auth/multi-tenancy).
- **CSV-upload dry-run preview** is deferred (preview applies to stored datasets only).
- **ETL privacy boundary:** no persistent raw CSV or raw table is written in `ETL` ingest mode, though Starlette's `SpooledTemporaryFile` may spill uploads >1 MiB to OS temp files.
- **Unicode case parity** covers ASCII and simple 1-to-1 mappings (locale-sensitive expansions such as `ß`/`İ` excluded); float→string uses `%.15g` display format.
- **Cooperative Pandas timeout & best-effort RAM** (DuckDB SQL uses `conn.interrupt()` and `512MB` cap; exclusive RW lock is held during ETL runs).
- Pre-existing non-blocking `/favicon.ico` 404 in browser dev console, `StarletteDeprecationWarning` (`httpx` → `httpx2`), and jsdom `--localstorage-file` test warning remain unchanged.
- Deferred features: Excel/Parquet ingestion, external connectors, joins, statistical `fill_nulls`, `replace_values`, `derive_column`, `title` case, scheduling/queues, DuckDB pushdown inside `/api/v1/analysis`, and AI-generated pipeline steps.
