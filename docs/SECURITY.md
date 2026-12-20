# Security Model and Guidance

> **Scope:** Security characteristics of the **local-first, single-user `v0.2.0` application**.
> **Important:** This is not a claim of independent security certification or public-network readiness.

## 1. Deployment Boundary — Local Single-User Only

- **No authentication, login, RBAC, or tenant isolation.** Do not expose FastAPI to a public network or bind to `0.0.0.0`.
- Run locally on `127.0.0.1:8000` with **`--workers 1`** (required by DuckDB file locking).

## 2. Host, Origin & Response Hardening (`backend/app/core/local_security.py`)

- Validates `Host` (`localhost` / `127.0.0.1`, plus TestClient's synthetic `testserver`).
- Blocks `Sec-Fetch-Site: cross-site` and untrusted `Origin` headers on write requests (`POST`, `PUT`, `PATCH`, `DELETE`); allows requests without `Origin` for local CLI tools.
- Response headers: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`, `Cache-Control: no-store` on `/api/`.

## 3. Request Size & Rate Limits (`backend/app/core/request_limits.py`)

| Control | Limit | Status |
|---|---|---|
| Standard JSON request body | `64 KiB` | `413` |
| Multipart upload body (`/datasets`, `/pipelines/ingest`) | `12 MiB` | `413` |
| Uploaded CSV file size | `10 MiB` (`10,485,760` bytes) | `413` |
| Parsed CSV dimensions | `100,000` data rows / `100` columns | `422` |
| `pipeline-run` (`/pipelines/run`, `/pipelines/ingest`) | `12` / 60s | `429` (`Retry-After`) |
| `pipeline-preview` (`/pipelines/preview`) | `30` / 60s | `429` (`Retry-After`) |
| `upload` (`/datasets`) | `12` / 60s | `429` (`Retry-After`) |
| `gemini` (`/chat/ask`) | `12` / 60s | `429` (`Retry-After`) |
| `analysis` (`/analysis`) | `60` / 60s | `429` (`Retry-After`) |
| `export` (`/exports/analysis/*`) | `30` / 60s | `429` (`Retry-After`) |
| `saved-run` (`/saved-analyses/{id}/run`) | `30` / 60s | `429` (`Retry-After`) |

Counters are process-local in-memory sliding windows (reset on restart).

## 4. No Arbitrary SQL / Python Execution

- Neither REST clients nor Gemini can supply raw SQL or Python.
- Pipeline steps are strictly validated via Pydantic (`extra="forbid"`, `StrictStr`/`StrictInt`/`StrictFloat`/`StrictBool`, booleans rejected for numeric fields, max 25 steps).
- Analysis plans are strictly validated before Pandas execution.

## 5. SQL Identifier, Value & Cleanup Safety (`backend/app/etl/sql_safety.py`)

- **Column identifiers:** resolved exact-case against the active validated schema, always double-quoted with embedded `"` escaped as `""`.
- **Values:** bound exclusively as parameterized SQL `?` arguments.
- **Table identifiers:** generated strictly internally (`raw.ds_<32hex>`, `processed._tmp_<32hex>`, `processed.ds_<32hex>`); never accepted from clients or returned in public JSON.
- **`pending_cleanups.target_ref` allowlist:** DuckDB targets must match the generated table regex; CSV targets must be canonical UUID `<uuid>.csv` or `.<uuid>.<32hex>.deleting` residing directly in `UPLOAD_DIR` (rejects absolute paths, `..` traversal, non-canonical UUIDs, and symlinks).

## 6. Canonical CSV Safety (`backend/app/etl/csv_contract.py`)

- UTF-8 (`utf-8-sig`) only; invalid UTF-8 and embedded NUL (`\x00`) rejected (`422`).
- Strict RFC-4180 quote-placement pre-pass before `csv.reader(strict=True)` (rejects interior quotes in unquoted fields, trailing chars after closing quotes, unclosed quotes, blank lines, and row-width mismatches).
- Rejects empty/whitespace-only headers, exact/case-insensitive duplicates, names `>128` chars, and reserved `_row_id` (case-insensitive).

## 7. Accurate ETL Privacy Guarantee & Error Sanitization

- **Guaranteed in `ETL` ingest mode:** no persistent raw CSV written to `data/uploads/`; no `raw.*` table created in DuckDB; temp upload handles closed in `finally`; no raw cell values logged or returned in errors/reports.
- **Honest limitation:** FastAPI/Starlette `UploadFile` (`SpooledTemporaryFile`) can spill uploads above 1 MiB to OS temp files, and `LocalRequestGuard` buffers requests in memory. `v0.2.0` does not guarantee zero OS temp-disk touches.
- **Sanitized errors:** `PipelineExecutionError` reports column/count only (never raw cell values); `steps_json` parse errors report only Pydantic `loc` and `msg`. Internal `_row_id`, DuckDB table names, and filesystem paths are excluded from API responses.
- **Spreadsheet export defenses:** CSV export prefixes formula-trigger characters (`=`, `+`, `-`, `@`, `\t`, `\r`, `\n`); Excel writes strings literally.

## 8. Database & Storage Integrity

- Alembic-only schema lifecycle (`verify_v010_baseline_schema()` refuses incompatible databases without modifying them).
- `PRAGMA foreign_keys=ON` on every SQLite connection.
- Unrecognized/invalid storage states (`invalid_table_ref`, `invalid_storage_state`) abort deletion with `409 code="repair_required"`; `unexpected_csv` files are never auto-deleted.
