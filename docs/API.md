# API Reference

> **Project:** DATA / ANALYST (`v0.2.0`)
> **Base URL:** `http://127.0.0.1:8000/api/v1`
> **Interactive documentation:** `http://127.0.0.1:8000/docs`

The backend uses FastAPI, Pydantic, Pandas, DuckDB, PyArrow, and SQLite. The Vite development server proxies `/api` to `http://127.0.0.1:8000`, so the React frontend uses the same `/api/v1/...` routes. This is a **single-user, local-only** API with no account authentication or multi-tenant authorization. Run Uvicorn with `--workers 1`.

## 1. Conventions & Error Envelopes

- Request/response bodies are JSON unless otherwise specified; uploads use `multipart/form-data` and exports return file bytes.
- Resource identifiers are UUID strings; timestamps stored in SQLite are UTC ISO-8601 strings.
- Standard errors return `{"detail": "<sanitized message>"}` (or Pydantic's validation array for request-schema errors).
- Structured conflict responses (`409`) use a **top-level** envelope via `StructuredHTTPException`:
  - **Storage/lock busy (`Retry-After: 2`):**
    `{"detail": "Another DuckDB operation is in progress. Please retry.", "code": "storage_busy"}`
  - **Non-cascade delete blocked:**
    `{"detail": "Dataset has dependent processed datasets. Pass cascade=true to delete them.", "code": "has_dependents", "dependents": [{"id": "...", "filename": "...", "layer": "processed", "depth": 1}], "dependent_counts": {"datasets": 1, "conversations": 2, "saved_analyses": 1}}`
  - **Untrusted/invalid storage state aborting delete:**
    `{"detail": "Dataset storage state requires repair before deletion.", "code": "repair_required", "dataset_ids": ["..."]}`
- Common statuses: `200`, `201`, `204`, `400`, `403`, `404`, `409`, `413`, `422`, `429` (`Retry-After`), `500`, `502`, `503`, `504`.
- Public responses never expose internal `_row_id`, DuckDB table names (`raw.ds_*` / `processed.ds_*`), filesystem paths, or raw cell values.
- `/api/` responses include `Cache-Control: no-store`.
- Use `http://127.0.0.1:8000` or `http://localhost:8000` for direct requests (see [SECURITY.md](SECURITY.md)).

## 2. Endpoints at a Glance

### System & Datasets

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Service status and version (`0.2.0`) |
| `POST` | `/datasets` | Legacy CSV upload (`storage_backend="csv"`); returns `201` |
| `GET` | `/datasets` | List datasets (includes `layer`, `storage_backend`, `storage_status`, `parent_dataset_id`, `pipeline_run_id`, `ingestion_mode`) |
| `GET` | `/datasets/{dataset_id}` | Dataset metadata |
| `GET` | `/datasets/{dataset_id}/preview` | Paginated preview (`_row_id` stripped) |
| `GET` | `/datasets/{dataset_id}/profile` | Column and quality profile (`_row_id` stripped) |
| `DELETE` | `/datasets/{dataset_id}?cascade=false\|true` | Delete dataset; returns `409 code="has_dependents"` if descendants exist and `cascade=false`, or `204` on success |

### Pipelines (`/api/v1/pipelines`)

Static routes are registered strictly before `/{pipeline_id}`:

| Order | Method | Path | Purpose |
|---|---|---|---|
| 1 | `POST` | `/pipelines/preview` | Zero-write dry-run preview & validation on an existing `dataset_id` (`200`) |
| 2 | `POST` | `/pipelines/ingest` | Multipart CSV upload (`file`, `mode`, optional `name`, `steps_json`) (`201`) |
| 3 | `POST` | `/pipelines/run` | Run `etl` or `elt` on an existing `dataset_id` (`pipeline_id` XOR `steps`) (`201`) |
| 4 | `GET` | `/pipelines/runs` | Paginated run history with filters (`pipeline_id`, `dataset_id`, `mode`, `status`, `limit` 1–100, `offset` ≥ 0) (`200`) |
| 5 | `GET` | `/pipelines/runs/{run_id}` | Full `PipelineRunDetail` including `steps` snapshot and `validation_report` (`200`) |
| 6 | `GET` | `/pipelines` | List saved `PipelineSummary[]` (`200`) |
| 7 | `POST` | `/pipelines` | Create saved pipeline; validates `steps` against `source_dataset_id` if provided (`201`) |
| 8 | `GET` | `/pipelines/{pipeline_id}` | `PipelineDetail` with latest 10 `recent_runs` (`200`) |
| 9 | `PUT` | `/pipelines/{pipeline_id}` | Full replacement update; validates `steps` against `source_dataset_id` if provided (`200`) |
| 10 | `DELETE` | `/pipelines/{pipeline_id}` | Delete pipeline template; sets `pipeline_runs.pipeline_id = NULL` and preserves audit history (`204`) |

*(There are no standalone `/pipelines/validate` or `/datasets/{id}/lineage` endpoints in `v0.2.0`.)*

### Analysis & AI

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/analysis` | Execute validated Pandas analysis (CSV or DuckDB datasets via `read_dataset_df()`) |
| `POST` | `/chat/ask` | Ask a natural-language question (Gemini or `local-profile` overview) and persist exchange |

### Persistent Conversations

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/conversations` | List recent conversations (optional `dataset_id`, max 50) |
| `GET` | `/conversations/{conversation_id}` | Get conversation and persisted `messages` |
| `PATCH` | `/conversations/{conversation_id}` | Rename conversation (`{"title": "..."}`, 1–120 chars) |
| `DELETE` | `/conversations/{conversation_id}` | Delete conversation and messages (`204`) |

### Saved Analyses

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/saved-analyses` | Save a validated analysis plan (`201`) |
| `GET` | `/saved-analyses` | List saved analyses (optional `dataset_id`, max 100) |
| `GET` | `/saved-analyses/{analysis_id}` | Get saved analysis with `plan` |
| `PATCH` | `/saved-analyses/{analysis_id}` | Rename saved analysis (`{"name": "..."}`) |
| `PUT` | `/saved-analyses/{analysis_id}/plan` | Replace saved analysis plan (same dataset only) |
| `POST` | `/saved-analyses/{analysis_id}/run` | Re-run saved plan on current data |
| `DELETE` | `/saved-analyses/{analysis_id}` | Delete saved analysis (`204`) |

### Exports

| Method | Path | Body | Returns |
|---|---|---|---|
| `POST` | `/exports/analysis/csv` | `AnalysisRequest` | UTF-8-BOM `.csv` attachment (formula-safe) |
| `POST` | `/exports/analysis/pdf` | `AnalysisRequest` | PDF report attachment |
| `POST` | `/exports/analysis/xlsx` | `ExcelChartRequest` | `.xlsx` workbook with one native chart (`Chart` + `Verified Data`) |
| `POST` | `/exports/analysis/xlsx/multi` | `MultiExcelChartRequest` | `.xlsx` workbook with 2–6 chart types for one metric |
| `POST` | `/exports/analysis/xlsx/dashboard` | `DashboardExcelRequest` | `.xlsx` workbook with 2–6 metric/chart combinations |

## 3. CSV Upload, Preview & Profile

Upload with PowerShell using `curl.exe` (rather than PowerShell's historical `curl` alias):

```powershell
curl.exe --fail-with-body -F "file=@D:\full-stack-ai-data-analyst\data\samples\sales_sample.csv" http://127.0.0.1:8000/api/v1/datasets
```

The upload response returns `id`, `filename`, `row_count`, `column_count`, `uploaded_at`, plus `v0.2.0` storage/lineage fields (`layer`, `storage_backend`, `storage_status`, `parent_dataset_id`, `pipeline_run_id`, `ingestion_mode`).

```http
GET /api/v1/datasets/{dataset_id}/preview?page=1&page_size=20
GET /api/v1/datasets/{dataset_id}/profile
```

- `page` ≥ `1`; `page_size` `1`–`100` (default `20`).
- Preview response: `dataset_id`, `page`, `page_size`, `total_rows`, `columns`, `rows` (`_row_id` always stripped).
- Profile response: `dataset_id`, `row_count`, `column_count`, `missing_cells`, `duplicate_rows`, and per-column `name`, `dtype`, `missing`, `unique`, optional `statistics` / `top_values`.
- CSV input must be valid nonempty UTF-8; enforced limits are **10 MiB**, **100,000 rows**, and **100 columns**.
- Deletion without `?cascade=true` returns `409 code="has_dependents"` if downstream processed datasets exist. Cascade deletion removes the closure leaves-first, deletes associated conversations/messages/saved analyses, nulls `pipelines.source_dataset_id`, marks `pipeline_runs` availability flags `0`, and removes valid DuckDB tables/staged CSVs.

## 4. Pipeline Endpoint Contracts

### `POST /api/v1/pipelines/preview`

Evaluates up to `10,000` input rows (first 10k by `_row_id`) with **zero persistent writes** (`ELT` uses an isolated `:memory:` DuckDB connection). Returns `200 OK` even when the sample yields `0` rows (with a warning message).

Request:
```json
{
  "dataset_id": "11111111-1111-1111-1111-111111111111",
  "mode": "elt",
  "steps": [
    { "step_type": "trim_strings", "columns": ["customer"], "case": "lower" },
    { "step_type": "cast_type", "column": "amount", "target_type": "float", "on_error": "null" }
  ]
}
```

Response (`200 OK`):
```json
{
  "dataset_id": "11111111-1111-1111-1111-111111111111",
  "mode": "elt",
  "sample_limited": false,
  "sampled_rows": 5,
  "total_rows": 5,
  "preview_truncated": false,
  "before_columns": [{ "name": "customer", "dtype": "string" }, { "name": "amount", "dtype": "string" }],
  "after_columns": [{ "name": "customer", "dtype": "string" }, { "name": "amount", "dtype": "float64" }],
  "before_rows": [{ "customer": " Alice ", "amount": "120.50" }],
  "after_rows": [{ "customer": "alice", "amount": 120.5 }],
  "validation_report": {
    "rows_in": 5,
    "rows_out": 5,
    "rows_dropped": 0,
    "nulls_before": 0,
    "nulls_after": 1,
    "duplicates_removed": 0,
    "cast_errors_total": 1,
    "steps": [
      { "index": 0, "step_type": "trim_strings", "rows_in": 5, "rows_out": 5, "nulls_filled": 0, "duplicates_removed": 0, "cast_errors": 0, "warnings": [] },
      { "index": 1, "step_type": "cast_type", "rows_in": 5, "rows_out": 5, "nulls_filled": 0, "duplicates_removed": 0, "cast_errors": 1, "warnings": ["1 invalid value(s) coerced to NULL in column 'amount'"] }
    ]
  },
  "warnings": []
}
```

### `POST /api/v1/pipelines/ingest`

`multipart/form-data` fields:
- `file`: `.csv` file (≤10 MiB, strict canonical UTF-8/RFC-4180 contract)
- `mode`: `"etl"` or `"elt"` (form field only; query parameter alone returns `422`)
- `name`: optional output dataset label (≤255 chars)
- `steps_json`: JSON array of `PipelineStep` objects (0–25 steps)

### `POST /api/v1/pipelines/run`

Requires **exactly one** of `pipeline_id` or `steps` (supplying both or neither returns `422`). Full runs returning `0` rows fail with `422`.

```json
{
  "dataset_id": "11111111-1111-1111-1111-111111111111",
  "pipeline_id": null,
  "mode": "etl",
  "output_name": "orders_clean",
  "steps": [{ "step_type": "deduplicate", "subset": null, "keep": "first" }]
}
```

Both `/ingest` and `/run` return `201 Created`:
```json
{
  "run_id": "22222222-2222-2222-2222-222222222222",
  "pipeline_id": null,
  "mode": "etl",
  "status": "succeeded",
  "source_dataset_id": "11111111-1111-1111-1111-111111111111",
  "output_dataset": {
    "id": "33333333-3333-3333-3333-333333333333",
    "filename": "orders_clean",
    "row_count": 3,
    "column_count": 5,
    "layer": "processed",
    "storage_backend": "duckdb",
    "storage_status": "ok",
    "parent_dataset_id": "11111111-1111-1111-1111-111111111111",
    "pipeline_run_id": "22222222-2222-2222-2222-222222222222",
    "ingestion_mode": "etl",
    "uploaded_at": "2026-12-20T00:00:00+00:00"
  },
  "duration_ms": 15,
  "validation_report": { "...": "same shape as /preview" }
}
```

### `GET /api/v1/pipelines/runs`

Query parameters: `pipeline_id`, `dataset_id` (matches `source_dataset_id OR output_dataset_id`), `mode` (`etl|elt`), `status` (`pending|staging|validated|promoting|succeeded|failed`), `limit` (1–100, default 20), `offset` (≥0). Returns `{items, total, limit, offset}`.

### Transformation Step Reference

Up to **25 steps**; `extra="forbid"`; strict Pydantic types (`bool` rejected for numeric values); exact case-sensitive column matching updated sequentially after `rename_columns`:

- `trim_strings`: `{step_type: "trim_strings", columns: string[], case: "none"|"lower"|"upper"}`
- `drop_nulls`: `{step_type: "drop_nulls", columns: string[], how: "any"|"all"}`
- `fill_nulls`: `{step_type: "fill_nulls", column: string, value: str|int|float|bool}`
- `deduplicate`: `{step_type: "deduplicate", subset: string[]|null, keep: "first"|"last"}`
- `cast_type`: `{step_type: "cast_type", column: string, target_type: "string"|"int"|"float"|"bool"|"date"|"timestamp", on_error: "null"|"fail"}`
- `rename_columns`: `{step_type: "rename_columns", mapping: Record<string, string>}`
- `drop_columns`: `{step_type: "drop_columns", columns: string[]}`
- `filter_rows`: `{step_type: "filter_rows", filter: {column, operator: "eq"|"ne"|"gt"|"gte"|"lt"|"lte"|"in"|"contains", value}}`

## 5. Deterministic Analysis (`POST /analysis`)

Works transparently against both legacy CSV datasets and DuckDB-backed processed datasets via `read_dataset_df()`. The API does **not** evaluate arbitrary Python or SQL from client input.

```json
{
  "dataset_id": "PUT-YOUR-DATASET-UUID-HERE",
  "filters": [
    {"column": "Region", "operator": "eq", "value": "North"}
  ],
  "group_by": ["Product"],
  "metrics": [
    {"column": "Revenue", "aggregation": "sum", "alias": "total_revenue"}
  ],
  "sort": {"column": "total_revenue", "direction": "desc"},
  "limit": 20
}
```

| Field | Requirements |
|---|---|
| `dataset_id` | Existing dataset UUID |
| `filters` | Optional; max 10 objects (`eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `in` 1–20 values, `contains`) |
| `group_by` | Optional; max 3 distinct column names |
| `metrics` | Required; 1–5 specs (`sum`, `mean`, `min`, `max`, `count`, `nunique`; unique `[A-Za-z_][A-Za-z0-9_]*` alias) |
| `sort` | Optional column and `asc` / `desc` direction |
| `limit` | Integer `1`–`100`; default `50` |

Response fields: `dataset_id`, `source_rows`, `matched_rows`, `result_count`, `returned_rows`, `truncated`, `columns`, `rows`.

## 6. AI Analyst & Conversations

### `POST /chat/ask`

```json
{
  "dataset_id": "PUT-YOUR-DATASET-UUID-HERE",
  "question": "Which product has the highest total revenue?",
  "conversation_id": null
}
```

- `question`: **5–500 characters**; optional `conversation_id` must belong to the same dataset.
- Response: `question`, `model`, `answer`, `plan`, `analysis`, `conversation_id`.
- Quantitative branch: Gemini proposes a structured plan (1 metric, ≤1 group, ≤3 filters); backend validates it; **Pandas calculates the numbers**; Gemini explains verified evidence. Explanation failure falls back to verified evidence.
- Overview branch: recognized descriptive questions (e.g., “What is this data about?”) run locally with `model: "local-profile"`, `plan: null`, `analysis: null` and persist to SQLite.

### Conversations & Saved Analyses

```http
GET    /api/v1/conversations?dataset_id={dataset_id}   # max 50 most recently updated
GET    /api/v1/conversations/{conversation_id}
PATCH  /api/v1/conversations/{conversation_id}         # {"title": "..."} (1-120 chars)
DELETE /api/v1/conversations/{conversation_id}

POST   /api/v1/saved-analyses                          # {"name": "...", "plan": AnalysisRequest}
GET    /api/v1/saved-analyses?dataset_id={dataset_id}  # max 100
GET    /api/v1/saved-analyses/{analysis_id}
PATCH  /api/v1/saved-analyses/{analysis_id}            # {"name": "..."} (1-120 chars)
PUT    /api/v1/saved-analyses/{analysis_id}/plan       # AnalysisRequest (same dataset only)
POST   /api/v1/saved-analyses/{analysis_id}/run        # returns {saved_analysis_id, plan, analysis}
DELETE /api/v1/saved-analyses/{analysis_id}
```

## 7. File Exports

- `POST /api/v1/exports/analysis/csv` — UTF-8-BOM CSV (formula-safe), `Content-Disposition`, `X-Export-Truncated: true|false`.
- `POST /api/v1/exports/analysis/pdf` — ReportLab PDF report, `Content-Disposition`, `X-Export-Truncated: true|false`.
- `POST /api/v1/exports/analysis/xlsx` — accepts `{plan, chart_type, metric_alias}`; workbook contains `Chart` and `Verified Data` worksheets (native editable Excel chart).
- `POST /api/v1/exports/analysis/xlsx/multi` — accepts `{plan, chart_types, metric_alias}` (`2`–`6` chart types for one metric); workbook contains `Charts`, `Chart Data`, and `Verified Data`.
- `POST /api/v1/exports/analysis/xlsx/dashboard` — accepts `{plan, charts}` (`2`–`6` `{chart_type, metric_alias}` pairs); workbook contains `Charts`, `Chart Data`, and `Verified Data`.
- Supported chart types: `bar`, `horizontal`, `line`, `area`, `pie`, `donut`. Pie/donut require complete nonnegative `sum` or `count` results with ≥2 categories and positive total (grouping beyond 12 categories into `Other`). Line/area require an ordered numeric or date axis. Invalid requests return `422`.

## 8. Limits & Rate Budgets

| Control | Limit | Status |
|---|---|---|
| JSON body / Multipart upload body / CSV file | `64 KiB` / `12 MiB` / `10 MiB` | `413` |
| Parsed CSV dimensions | `100,000` data rows, `100` columns | `422` |
| Preview sample / output / response / cell | `10,000` in / `100` out / `256 KiB` / `500` chars | Truncated flags |
| `DUCKDB_RW_LOCK` wait (readers & writers) | `2s` | `409` (`storage_busy`, `Retry-After: 2`) |
| Pipeline timeout | `30s` (DuckDB `interrupt()`, cooperative Pandas) | `504` |
| Gemini unconfigured / planner failure | `503` / `502` | — |
| Rate limits (60s sliding window, per process) | `pipeline-run: 12`, `pipeline-preview: 30`, `upload: 12`, `gemini: 12`, `analysis: 60`, `export: 30`, `saved-run: 30` | `429` (`Retry-After`) |

## 9. Related Documentation

[Architecture](ARCHITECTURE.md) · [Database](DATABASE.md) · [PRD](PRD.md) · [Roadmap](ROADMAP.md) · [Security](SECURITY.md) · [Release Notes v0.2.0](RELEASE_NOTES_v0.2.0.md) · [Root README](../README.md)
