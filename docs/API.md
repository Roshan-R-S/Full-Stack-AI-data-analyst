# API Reference

> **Project:** DATA / ANALYST (`v0.2.0`)
> **Base URL:** `http://127.0.0.1:8000/api/v1`
> **Interactive documentation:** `http://127.0.0.1:8000/docs`

This is a **single-user, local-only** FastAPI service. It does not implement account authentication or multi-tenant authorization. Run Uvicorn with `--workers 1`.

## 1. Conventions & Error Envelopes

- Request/response bodies are JSON except CSV uploads (`multipart/form-data`) and export downloads (binary/CSV bytes).
- Identifiers are UUID strings; timestamps are UTC ISO-8601 strings.
- Standard errors return `{"detail": "<sanitized message>"}` (or FastAPI's validation array for Pydantic errors).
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

## 2. Endpoints at a Glance

### System & Datasets

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Service status and version (`0.2.0`) |
| `POST` | `/datasets` | Legacy CSV upload (`storage_backend="csv"`); returns `201` |
| `GET` | `/datasets` | List datasets (includes `layer`, `storage_backend`, `storage_status`, `parent_dataset_id`, `pipeline_run_id`, `ingestion_mode`) |
| `GET` | `/datasets/{dataset_id}` | Dataset metadata |
| `GET` | `/datasets/{dataset_id}/preview` | Paginated preview (`_row_id` stripped) |
| `GET` | `/datasets/{dataset_id}/profile` | Column & quality profile (`_row_id` stripped) |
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

### Analysis, AI Chat, Saved Analyses & Exports

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/analysis` | Execute validated Pandas analysis (CSV or DuckDB datasets via `read_dataset_df()`) |
| `POST` | `/chat/ask` | Natural-language query via Gemini or local dataset overview (`model="local-profile"`) |
| `GET`, `PATCH`, `DELETE` | `/conversations`, `/conversations/{conversation_id}` | Manage persisted conversations |
| `GET`, `POST`, `PUT`, `DELETE` | `/saved-analyses`, `/saved-analyses/{id}`, `/saved-analyses/{id}/plan`, `/saved-analyses/{id}/run` | Manage and rerun saved analyses |
| `POST` | `/exports/analysis/csv` | UTF-8-BOM CSV export (formula-safe) |
| `POST` | `/exports/analysis/pdf` | Formatted PDF report |
| `POST` | `/exports/analysis/xlsx` | Single native Excel chart (`plan`, `chart_type`, `metric_alias`) |
| `POST` | `/exports/analysis/xlsx/multi` | 2–6 chart types for one metric (`plan`, `chart_types`, `metric_alias`) |
| `POST` | `/exports/analysis/xlsx/dashboard` | 2–6 metric/chart combinations (`plan`, `charts`) |

## 3. Pipeline Endpoint Contracts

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

## 4. Transformation Step Reference

Up to **25 steps**; `extra="forbid"`; strict Pydantic types (`bool` rejected for numeric values); exact case-sensitive column matching updated sequentially after `rename_columns`:

- `trim_strings`: `{step_type: "trim_strings", columns: string[], case: "none"|"lower"|"upper"}`
- `drop_nulls`: `{step_type: "drop_nulls", columns: string[], how: "any"|"all"}`
- `fill_nulls`: `{step_type: "fill_nulls", column: string, value: str|int|float|bool}`
- `deduplicate`: `{step_type: "deduplicate", subset: string[]|null, keep: "first"|"last"}`
- `cast_type`: `{step_type: "cast_type", column: string, target_type: "string"|"int"|"float"|"bool"|"date"|"timestamp", on_error: "null"|"fail"}`
- `rename_columns`: `{step_type: "rename_columns", mapping: Record<string, string>}`
- `drop_columns`: `{step_type: "drop_columns", columns: string[]}`
- `filter_rows`: `{step_type: "filter_rows", filter: {column, operator: "eq"|"ne"|"gt"|"gte"|"lt"|"lte"|"in"|"contains", value}}`

## 5. Limits & Rate Budgets

| Control | Limit | Status |
|---|---|---|
| JSON body / Multipart upload body / CSV file | `64 KiB` / `12 MiB` / `10 MiB` | `413` |
| Parsed CSV dimensions | `100,000` data rows, `100` columns | `422` |
| Preview sample / output / response / cell | `10,000` in / `100` out / `256 KiB` / `500` chars | Truncated flags |
| `DUCKDB_RW_LOCK` wait (readers & writers) | `2s` | `409` (`storage_busy`, `Retry-After: 2`) |
| Pipeline timeout | `30s` (DuckDB `interrupt()`, cooperative Pandas) | `504` |
| Rate limits (60s sliding window) | `pipeline-run: 12`, `pipeline-preview: 30`, `upload: 12`, `gemini: 12`, `analysis: 60`, `export: 30`, `saved-run: 30` | `429` (`Retry-After`) |
