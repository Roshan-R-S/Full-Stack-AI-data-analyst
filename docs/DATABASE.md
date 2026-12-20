# Database and Persistence Design

> **Project:** DATA / ANALYST (`v0.2.0`)
> **Engines:** SQLite (`data/app.db`, Alembic-managed) + DuckDB (`data/analytics.duckdb`) + local raw CSV retention (`data/uploads/`)

## 1. Storage Separation & Default Paths

```text
Full-Stack-AI-data-analyst/
  data/
    app.db                SQLite OLTP metadata (Alembic head: 0002_etl_duckdb)
    analytics.duckdb      DuckDB analytical tables (raw.*, processed.*)
    .duckdb_tmp/          DuckDB spill directory (cleared on open)
    uploads/<uuid>.csv    Raw CSV retention (legacy v0.1.0 & ELT sources only)
    samples/              Versioned sample datasets
  backend/
    alembic.ini
    migrations/versions/
      0001_baseline.py    Exact v0.1.0 schema baseline
      0002_etl_duckdb.py  v0.2.0 lineage, pipelines, runs, pending_cleanups
    app/db/
      session.py          PRAGMA foreign_keys=ON on every SQLite connect
      migration_helper.py WAL-safe backup, strict v0.1.0 fingerprint check, migrate_database()
```

DuckDB schemas:
- `raw.ds_<uuid_hex>` — ELT-ingested or ELT-materialized source tables (all `VARCHAR` + hidden `BIGINT _row_id`).
- `processed._tmp_<run_hex>` — transient staging tables (cleaned immediately or at startup).
- `processed.ds_<uuid_hex>` — permanent ETL/ELT outputs (typed columns + hidden `BIGINT _row_id`).

## 2. Entity Relationships (SQLite)

```mermaid
erDiagram
    DATASETS {
      string id PK
      string filename
      int row_count
      int column_count
      string uploaded_at
      string layer
      string storage_backend
      string storage_status
      string duckdb_table
      string parent_dataset_id FK
      string pipeline_run_id
      string ingestion_mode
    }
    PIPELINES {
      string id PK
      string name
      string description
      string default_mode
      text steps_json
      string source_dataset_id
      string created_at
      string updated_at
    }
    PIPELINE_RUNS {
      string id PK
      string pipeline_id FK
      string source_dataset_id
      string output_dataset_id
      string intended_raw_table
      string intended_staging_table
      string intended_output_table
      int source_dataset_available
      int output_dataset_available
      int is_new_source_upload
      string mode
      string status
      text steps_json
      int rows_in
      int rows_out
      int duration_ms
      text report_json
      text error_message
      string started_at
      string finished_at
    }
    PENDING_CLEANUPS {
      string id PK
      string target_type
      string target_ref
      string reason
      int attempts
      text last_error
      string created_at
    }
    CONVERSATIONS {
      string id PK
      string dataset_id
      string title
    }
    CONVERSATION_MESSAGES {
      int id PK
      string conversation_id FK
      string role
      text content
    }
    SAVED_ANALYSES {
      string id PK
      string dataset_id
      string name
      text plan_json
    }
    DATASETS ||--o{ DATASETS : "parent_dataset_id (ON DELETE RESTRICT)"
    PIPELINES ||--o{ PIPELINE_RUNS : "pipeline_id (ON DELETE SET NULL)"
    CONVERSATIONS ||--o{ CONVERSATION_MESSAGES : "FK + cascade"
```

SQLite enforces foreign keys on every connection via `PRAGMA foreign_keys=ON` (`backend/app/db/session.py`). `conversations.dataset_id` and `saved_analyses.dataset_id` remain indexed logical references cleaned up inside the cascade-delete transaction.

## 3. Storage State Invariants (`datasets`)

| Dataset State | `layer` | `storage_backend` | `duckdb_table` | `ingestion_mode` | Raw CSV Expected? |
|---|---|---|---|---|---|
| Legacy CSV source | `raw` | `csv` | `NULL` | `raw` | Yes |
| ELT-ingested or materialized source | `raw` | `csv+duckdb` | `raw.ds_<uuid_hex>` | `raw` or `elt` | Yes |
| Processed ETL output | `processed` | `duckdb` | `processed.ds_<uuid_hex>` | `etl` | No |
| Processed ELT output | `processed` | `duckdb` | `processed.ds_<uuid_hex>` | `elt` | No |

`storage_status VARCHAR(24)` CHECK enum: `ok`, `missing_table`, `missing_csv`, `unexpected_csv`, `invalid_table_ref`, `invalid_storage_state`. Inconsistent states preserve metadata and artifacts; `invalid_table_ref` and `invalid_storage_state` abort deletion with `409 code="repair_required"`.

## 4. Migrations & WAL-Safe Backup

1. **Fresh DB:** `migrate_database()` runs `0001_baseline` → `0002_etl_duckdb`.
2. **Existing `v0.1.0` DB:** `verify_v010_baseline_schema()` validates the exact 4 tables, columns/types/nullability/PKs, 3 indexes, and 1 FK before calling `alembic stamp 0001_baseline` and `alembic upgrade head`.
3. **Incompatible / partial DB:** Raises `IncompatibleSchemaError` without stamping or mutating.
4. **Backup:** `backup_sqlite_db()` uses `sqlite3.Connection.backup()` (safe under WAL mode) and refuses to overwrite existing backup files. Never commit live `data/app.db`, `*.bak`, or `*.duckdb`.

## 5. Run Statuses & Cleanup Safety

- `pipeline_runs.status`: `pending → staging → validated → promoting → succeeded` (any non-terminal state may transition to `failed`).
- Bounded retention: keeps all runs referenced by active datasets plus up to `500` most recent unreferenced terminal runs.
- `pending_cleanups.target_ref` strictly allowlists generated DuckDB table refs (`raw.ds_<32hex>`, `processed.(ds|_tmp)_<32hex>`) and canonical UUID-derived CSV filenames inside `data/uploads/` (rejecting traversal and symlinks).

## 6. Arrow Type Mapping (ETL Output ↔ DuckDB ↔ Pandas)

| Pandas Type | Arrow Type | DuckDB Column | Missing Value |
|---|---|---|---|
| `Int64` | `int64` | `BIGINT` | `pd.NA` ↔ Arrow null ↔ SQL `NULL` |
| `BooleanDtype` | `bool_` | `BOOLEAN` | `pd.NA` ↔ Arrow null ↔ SQL `NULL` |
| `StringDtype` | `string` | `VARCHAR` | `pd.NA` / `None` ↔ Arrow null ↔ SQL `NULL` |
| `float64` | `float64` (explicit mask) | `DOUBLE` | `NaN` ↔ Arrow null ↔ SQL `NULL` |
| `datetime.date` (`object`) | `date32[day]` | `DATE` | `None` ↔ Arrow null ↔ SQL `NULL` |
| `datetime64[us]` (UTC-naive) | `timestamp[us]` | `TIMESTAMP` | `NaT` ↔ Arrow null ↔ SQL `NULL` |
