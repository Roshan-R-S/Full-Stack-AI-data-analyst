# Security Model and Guidance

> **Scope:** Security characteristics of the **local-first, single-user `v0.2.0` application**.
> **Important:** This document is not a claim of independent security certification or public-network readiness.

## 1. Deployment Boundary — Local Single-User Only

- **No authentication, login, RBAC, session handling, or tenant isolation.** Do not expose FastAPI to a public network or bind to `0.0.0.0`.
- Run locally on `127.0.0.1:8000` with **`--workers 1`** (required by DuckDB file locking).

## 2. Threat Assumptions & Trust Boundaries

| Boundary | Current Posture | Residual Risk |
|---|---|---|
| Local browser → FastAPI | Loopback HTTP `Host` / write-`Origin` checks | Untrusted local processes can omit `Origin` |
| Client input → Pandas / DuckDB | Strict Pydantic plans/steps, exact-case schema checks, quoted SQL identifiers, bound `?` params | Resource pressure near configured caps |
| CSV file → application | Extension, encoding, RFC-4180 quote/row-width validation, size/shape caps, UUID storage | Malformed or sensitive data still untrusted |
| Question / schema → Gemini | Schema-constrained planner; revalidation before execution | External API data transfer, hallucinations, prompt injection |
| Local disk → SQLite / DuckDB / uploads | Stored under local `data/` directory | OS-level users/processes may read; no encryption-at-rest |
| Verified results → spreadsheet | CSV formula prefixing; XlsxWriter literal string writes | Viewer-specific import differences |
| Public deployment | **Not supported** | Missing auth, isolation, TLS, and operational controls |

## 3. Host, Origin & Response Hardening (`backend/app/core/local_security.py`)

- Accepts one HTTP `Host` matching `localhost` or `127.0.0.1` (optional port), plus TestClient's synthetic `testserver`.
- Blocks `Sec-Fetch-Site: cross-site` and untrusted `Origin` values on `POST`, `PUT`, `PATCH`, `DELETE`. Allowed local origins: `http://localhost:5173`, `http://127.0.0.1:5173`, `http://localhost:8000`, `http://127.0.0.1:8000`. Requests without `Origin` are permitted for local CLI tools.
- Response headers: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`, `Cache-Control: no-store` on `/api/`.

## 4. Request Size & Rate Limits (`backend/app/core/request_limits.py`)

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

## 5. Input Validation, SQL Escaping & Cleanup Safety

- **No arbitrary SQL or Python:** neither clients nor Gemini can submit executable code. Pipeline steps and analysis plans use `ConfigDict(extra="forbid")`, strict scalar types (`bool` rejected for numbers), and bounded step/filter/group/metric counts.
- **SQL identifiers (`etl/sql_safety.py`):** resolved exact-case against the validated schema, double-quoted with embedded `"` doubled. Values use bound `?` parameters only. Table names are generated internally (`raw.ds_<32hex>`, `processed._tmp_<32hex>`, `processed.ds_<32hex>`) and never returned in public JSON.
- **`pending_cleanups.target_ref` allowlist:** DuckDB targets must match the generated table regex; CSV targets must be canonical UUID `<uuid>.csv` or `.<uuid>.<32hex>.deleting` residing directly in `UPLOAD_DIR` (rejects absolute paths, `..` traversal, non-canonical UUIDs, and symlinks).
- **CSV validation:** Legacy `/datasets` (`csv_loader.py`) enforces UTF-8, `.csv`, no NUL bytes, `on_bad_lines="error"`, and row/col caps. Pipeline operations (`etl/csv_contract.py`) additionally enforce a strict RFC-4180 quote-placement scanner before `csv.reader(strict=True)`, exact row-width equality, blank-line rejection, case-insensitive header uniqueness, `≤128` chars, and reserved `_row_id`.

## 6. Gemini Integration & Privacy

Source: `backend/app/ai/client.py`, `planner.py`, `explainer.py`.
- `GEMINI_API_KEY` and optional `GEMINI_MODEL` stay exclusively in `backend/.env` (never exposed in frontend code or committed).
- **What Gemini receives:** user question + schema context (row count, column names, dtypes) during planning; question + up to **10 verified result rows** during explanation. The entire CSV is not sent as the standard payload.
- **Caution:** column names, questions, and result rows may still be sensitive. Recognized overview prompts use `local-profile` with no Gemini call.
- **Prompt injection / hallucination:** plans are revalidated server-side against the real dataset before execution; numbers always come from Pandas. Still verify results for consequential decisions.

## 7. Accurate ETL Privacy Guarantee & Error Sanitization

- **Guaranteed in `ETL` ingest mode:** no persistent raw CSV written to `data/uploads/`; no `raw.*` table created in DuckDB; temp upload handles closed in `finally`; no raw cell values logged or returned in errors/reports.
- **Honest limitation:** Starlette's `UploadFile` (`SpooledTemporaryFile`) can spill uploads >1 MiB to OS temp files, and `LocalRequestGuard` buffers requests in memory. `v0.2.0` does not guarantee zero OS temp-disk touches.
- **Sanitized errors:** `PipelineExecutionError` reports column/count only (never raw cell values); `steps_json` errors report only Pydantic `loc` and `msg`. Internal `_row_id`, DuckDB table names, and filesystem paths are excluded from API responses.

## 8. CSV & Excel Formula-Injection Defenses

- **CSV exports (`api/v1/exports.py`):** prefix an apostrophe when a string cell starts with `\t`, `\r`, `\n`, or (ignoring leading whitespace) `=`, `+`, `-`, `@`.
- **Excel exports (`chart_excel.py`, `multi_chart_excel.py`):** XlsxWriter runs with `strings_to_formulas=False` and `strings_to_urls=False`, using explicit `write_string` for text.
- Viewer-specific import behavior can vary; verify downstream spreadsheet tools when sharing sensitive exports.

## 9. Local Data Lifecycle, Integrity & Hygiene

- `data/app.db`, `data/analytics.duckdb`, `data/uploads/`, and `.bak` files all stay on local disk and are ignored by `.gitignore`.
- Alembic-only schema lifecycle (`verify_v010_baseline_schema()` refuses incompatible databases without modifying them). `PRAGMA foreign_keys=ON` on every SQLite connection.
- Unrecognized/invalid storage states (`invalid_table_ref`, `invalid_storage_state`) abort deletion with `409 code="repair_required"`; `unexpected_csv` files are never auto-deleted.
- Keep `backend/.env`, live databases, uploads, and exports out of Git; restrict OS folder permissions and use disk encryption for sensitive data.

## 10. Risks Before Any Public Deployment

Do not simply remove the localhost restriction. A separate security design is required, including: authentication/authorization on every endpoint, per-user storage ownership and tenant isolation, TLS and proxy/host policy, per-client quotas and resource isolation, secret management/rotation, audit logging, backups/retention, CSRF/CORS redesign, and dependency security auditing.

## 11. Responsible Reporting

If you discover a potential security issue, **do not post exploit details, live keys, or private dataset contents in a public issue**. Contact the repository maintainer through a private channel (such as GitHub private vulnerability reporting, if enabled) with a minimal non-sensitive reproduction. No dedicated security email address is defined in this repository.

## 12. Maintainer Checklist

- [ ] Backend bound to `127.0.0.1` with `--workers 1`.
- [ ] No credentials, real datasets, or live databases tracked by Git.
- [ ] Upload constraints, SQL escaping, cleanup allowlists, and formula-injection tests passing.
- [ ] Rate limits and allowed `Origin` values reviewed after endpoint changes.
- [ ] Sensitive error details withheld from public responses.
- [ ] Public deployment remains disabled until authentication and isolation exist.

## 13. References

[Architecture](ARCHITECTURE.md) · [API Reference](API.md) · [Database](DATABASE.md) · [PRD](PRD.md) · [Roadmap](ROADMAP.md) · [Root README](../README.md)
