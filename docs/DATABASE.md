# Database and Persistence Design

> **Project:** DATA / ANALYST (`v0.2.0`)
> **Engines:** SQLite (`data/app.db`, Alembic-managed) + DuckDB (`data/analytics.duckdb`) + local raw CSV retention (`data/uploads/`)

## 1. Storage Separation & Default Paths

The application uses **three complementary local stores**:
1. **SQLite** stores OLTP metadata, conversations/messages, saved analyses, pipeline definitions, execution history, and cleanup queues.
2. **DuckDB** stores analytical `raw.*` and `processed.*` tables.
3. **CSV files** retain original uploaded data for legacy `v0.1.0` datasets and `ELT` sources (never persisted for `ETL` ingest).

```text
Full-Stack-AI-data-analyst/
  data/
    app.db                SQLite OLTP metadata (Alembic head: 0002_etl_duckdb)
    analytics.duckdb      DuckDB analytical tables (raw.*, processed.*)
    .duckdb_tmp/          DuckDB spill directory (cleared on open)
    uploads/<uuid>.csv    Raw CSV retention (legacy v0.1.0 & ELT sources only)
    samples/              Versioned example datasets
  backend/
    alembic.ini
    migrations/versions/
      0001_baseline.py    Exact v0.1.0 schema baseline
      0002_etl_duckdb.py  v0.2.0 lineage, pipelines, runs, pending_cleanups
    app/db/
      session.py          Engine, SessionLocal, Base, PRAGMA foreign_keys=ON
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
      string created_at
      string updated_at
    }
    CONVERSATION_MESSAGES {
      int id PK
      string conversation_id FK
      string role
      text content
      string model
      text plan_json
      text analysis_json
      string created_at
    }
    SAVED_ANALYSES {
      string id PK
      string dataset_id
      string name
      text plan_json
      string created_at
      string updated_at
    }
    DATASETS ||--o{ DATASETS : "parent_dataset_id (ON DELETE RESTRICT)"
    PIPELINES ||--o{ PIPELINE_RUNS : "pipeline_id (ON DELETE SET NULL)"
    CONVERSATIONS ||--o{ CONVERSATION_MESSAGES : "FK + cascade"
    DATASETS ||--o{ CONVERSATIONS : "logical dataset_id"
    DATASETS ||--o{ SAVED_ANALYSES : "logical dataset_id"
```

SQLite enforces foreign keys on every connection via `PRAGMA foreign_keys=ON` (`backend/app/db/session.py`). `conversations.dataset_id` and `saved_analyses.dataset_id` remain indexed logical references cleaned up inside the cascade-delete transaction.

## 3. Table Reference

### 3.1 `datasets` (`backend/app/models/dataset.py`)
- `id VARCHAR(36) PK`, `filename VARCHAR(255)`, `row_count INTEGER`, `column_count INTEGER`, `uploaded_at VARCHAR(40)`.
- `v0.2.0` columns: `layer` (`'raw'|'processed'`), `storage_backend` (`'csv'|'duckdb'|'csv+duckdb'`), `storage_status VARCHAR(24)` (`ok | missing_table | missing_csv | unexpected_csv | invalid_table_ref | invalid_storage_state`), `duckdb_table VARCHAR(120) NULL`, `parent_dataset_id VARCHAR(36) NULL` (self-FK `ON DELETE RESTRICT`), `pipeline_run_id VARCHAR(36) NULL`, `ingestion_mode` (`'raw'|'etl'|'elt'`).

### 3.2 `conversations` & `conversation_messages` (`conversation.py`, `message.py`)
- `conversations`: `id`, `dataset_id` (indexed logical ref), `title VARCHAR(120)`, `created_at`, `updated_at`. ORM relationship `messages` uses `cascade="all, delete-orphan"` ordered by ascending `id`.
- `conversation_messages`: `id INTEGER PK`, `conversation_id` (FK → `conversations.id`), `role VARCHAR(20)`, `content TEXT`, `model VARCHAR(120) NULL` (model name or `local-profile`), `plan_json TEXT NULL`, `analysis_json TEXT NULL`, `created_at`.
- **Privacy note:** Conversations may hold user questions, assistant text, and computed evidence; treat `app.db` as potentially sensitive.

### 3.3 `saved_analyses` (`saved_analysis.py`)
- `id`, `dataset_id` (indexed logical ref), `name VARCHAR(120)`, `plan_json TEXT` (`AnalysisRequest`), `created_at`, `updated_at`. Results are not cached here; reruns recompute against current data.

### 3.4 `pipelines` (`pipeline.py`)
- `id`, `name VARCHAR(120)`, `description VARCHAR(500) NULL`, `default_mode` (`'etl'|'elt'`), `steps_json TEXT`, `source_dataset_id VARCHAR(36) NULL` (set to `NULL` when source dataset is deleted), `created_at`, `updated_at`.

### 3.5 `pipeline_runs` (`pipeline_run.py`)
- Pre-allocated IDs & tables: `id`, `pipeline_id` (FK `ON DELETE SET NULL`), `source_dataset_id`, `output_dataset_id`, `intended_raw_table`, `intended_staging_table`, `intended_output_table`, `is_new_source_upload` (`0|1`), `source_dataset_available` (`0|1`), `output_dataset_available` (`0|1`).
- Execution metadata: `mode`, `status` (`pending → staging → validated → promoting → succeeded`, or `failed`), `steps_json`, `rows_in`, `rows_out`, `duration_ms`, `report_json`, `error_message`, `started_at`, `finished_at`.
- Bounded retention: keeps all runs referenced by active datasets plus up to `500` most recent unreferenced terminal runs.

### 3.6 `pending_cleanups` (`pending_cleanup.py`)
- `id`, `target_type` (`'duckdb_table'|'csv_file'`), `target_ref VARCHAR(255)` (strictly allowlisted), `reason VARCHAR(120)`, `attempts INTEGER`, `last_error TEXT NULL`, `created_at`.

## 4. Storage State Invariants (`datasets`)

| Dataset State | `layer` | `storage_backend` | `duckdb_table` | `ingestion_mode` | Raw CSV Expected? |
|---|---|---|---|---|---|
| Legacy CSV source | `raw` | `csv` | `NULL` | `raw` | Yes |
| ELT-ingested or materialized source | `raw` | `csv+duckdb` | `raw.ds_<uuid_hex>` | `raw` or `elt` | Yes |
| Processed ETL output | `processed` | `duckdb` | `processed.ds_<uuid_hex>` | `etl` | No |
| Processed ELT output | `processed` | `duckdb` | `processed.ds_<uuid_hex>` | `elt` | No |

Inconsistent states preserve metadata and artifacts; `invalid_table_ref` and `invalid_storage_state` abort deletion with `409 code="repair_required"`.

## 5. Migrations, WAL-Safe Backup & Startup Authority

Runtime `Base.metadata.create_all()` has been removed from `backend/app/main.py`; **Alembic is the sole authoritative schema mechanism**:
1. **Fresh DB (0 tables):** `migrate_database()` runs `0001_baseline` → `0002_etl_duckdb`.
2. **Existing `v0.1.0` DB:** `verify_v010_baseline_schema()` checks the exact 4 tables, columns/types/nullability/PKs, 3 indexes, and 1 FK before stamping `0001_baseline` and upgrading to `0002_etl_duckdb`. Startup leaves verified unmigrated `v0.1.0` DBs unmodified with a warning.
3. **Incompatible / stale-revision DB:** Raises `IncompatibleSchemaError` without stamping or modifying.
4. **Backup:** `backup_sqlite_db()` uses `sqlite3.Connection.backup()` (safe under WAL mode) and refuses to overwrite existing backup files. Never commit `data/app.db`, `*.bak`, or `*.duckdb`.

## 6. Arrow Type Mapping (ETL Output ↔ DuckDB ↔ Pandas)

| Pandas Type | Arrow Type | DuckDB Column | Missing Value |
|---|---|---|---|
| `Int64` | `int64` | `BIGINT` | `pd.NA` ↔ Arrow null ↔ SQL `NULL` |
| `BooleanDtype` | `bool_` | `BOOLEAN` | `pd.NA` ↔ Arrow null ↔ SQL `NULL` |
| `StringDtype` | `string` | `VARCHAR` | `pd.NA` / `None` ↔ Arrow null ↔ SQL `NULL` |
| `float64` | `float64` (explicit mask) | `DOUBLE` | `NaN` ↔ Arrow null ↔ SQL `NULL` |
| `datetime.date` (`object`) | `date32[day]` | `DATE` | `None` ↔ Arrow null ↔ SQL `NULL` |
| `datetime64[us]` (UTC-naive) | `timestamp[us]` | `TIMESTAMP` | `NaT` ↔ Arrow null ↔ SQL `NULL` |

## 7. Inspecting Local Databases (Read-Only)

```powershell
Set-Location D:\full-stack-ai-data-analyst
@'
import sqlite3, duckdb
from pathlib import Path

db_path = Path("data/app.db")
if db_path.exists():
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as db:
        print("SQLite tables:", [r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )])

duck_path = Path("data/analytics.duckdb")
if duck_path.exists():
    with duckdb.connect(str(duck_path), read_only=True) as ddb:
        print("DuckDB tables:", ddb.execute(
            "SELECT table_schema, table_name FROM information_schema.tables "
            "WHERE table_schema IN ('raw', 'processed') ORDER BY 1, 2"
        ).fetchall())
'@ | uv run --project .\backend python -
```

## 8. Related Reading

[API Reference](API.md) · [Architecture](ARCHITECTURE.md) · [Security](SECURITY.md) · [Roadmap](ROADMAP.md) · [PRD](PRD.md) · [Root README](../README.md)
