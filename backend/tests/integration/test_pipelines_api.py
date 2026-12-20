from __future__ import annotations

import json
import threading
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.api.v1 import datasets as datasets_api
from app.api.v1 import pipelines as pipelines_api
from app.api.v1.router import api_router
from app.core.errors import register_error_handlers
from app.core.request_limits import (
    REQUEST_LIMITS,
    LocalRequestGuard,
    SlidingWindowLimiter,
)
from app.db.migration_helper import migrate_database
from app.db.session import get_db
from app.etl import engine as etl_engine
from app.etl.duckdb_store import DuckDBStore, set_duckdb_store
from app.etl.quality import PipelineTimeoutError
from app.main import app as real_app
from app.models.conversation import Conversation
from app.models.dataset import Dataset
from app.models.pipeline import Pipeline
from app.models.pipeline_run import PipelineRun
from app.models.saved_analysis import SavedAnalysis

MESSY_CSV = (
    b"ID,CustomerName,Amount,Note\n"
    b"001, Alice ,10,first\n"
    b"002,alice,bad,second\n"
    b"003,Bob,20,third\n"
)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "app.db"
    migrate_database(db_path)

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()

    sqla_engine = create_engine(
        f"sqlite+pysqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(sqla_engine, "connect")
    def _fk(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    factory = sessionmaker(bind=sqla_engine, autoflush=False, expire_on_commit=False)
    store = DuckDBStore(db_path=tmp_path / "analytics.duckdb", temp_dir=tmp_path / "duck_tmp")
    store.open()
    set_duckdb_store(store)

    monkeypatch.setattr(pipelines_api, "UPLOAD_DIR", upload_dir)
    monkeypatch.setattr(datasets_api, "UPLOAD_DIR", upload_dir)

    test_app = FastAPI()
    register_error_handlers(test_app)
    test_app.add_middleware(
        LocalRequestGuard,
        limiter=SlidingWindowLimiter({k: 200 for k in REQUEST_LIMITS}),
    )
    test_app.include_router(api_router, prefix="/api/v1")

    def override_db():
        with factory() as session:
            yield session

    test_app.dependency_overrides[get_db] = override_db

    try:
        with TestClient(test_app, base_url="http://localhost") as client:
            yield client, factory, store, upload_dir
    finally:
        test_app.dependency_overrides.clear()
        store.shutdown(grace_seconds=2.0)
        set_duckdb_store(None)
        sqla_engine.dispose()


def _assert_no_internal_leaks(payload_text: str) -> None:
    assert "_row_id" not in payload_text
    assert "processed.ds_" not in payload_text
    assert "raw.ds_" not in payload_text
    assert "processed._tmp_" not in payload_text
    assert "uploads\\" not in payload_text
    assert "uploads/" not in payload_text


def _ingest_csv(
    client: TestClient,
    *,
    mode: str,
    steps: list[dict],
    content: bytes = MESSY_CSV,
    filename: str = "customers.csv",
    name: str | None = None,
):
    data: dict[str, str] = {
        "mode": mode,
        "steps_json": json.dumps(steps),
    }
    if name is not None:
        data["name"] = name
    return client.post(
        "/api/v1/pipelines/ingest",
        data=data,
        files={"file": (filename, content, "text/csv")},
    )


def test_real_app_registers_all_pipeline_routes():
    openapi_paths = real_app.openapi()["paths"]
    paths = {
        (method.upper(), path)
        for path, ops in openapi_paths.items()
        if path.startswith("/api/v1/pipelines")
        for method in ops
        if method.upper() in {"GET", "POST", "PUT", "DELETE", "PATCH"}
    }
    expected = {
        ("POST", "/api/v1/pipelines/preview"),
        ("POST", "/api/v1/pipelines/ingest"),
        ("POST", "/api/v1/pipelines/run"),
        ("GET", "/api/v1/pipelines/runs"),
        ("GET", "/api/v1/pipelines/runs/{run_id}"),
        ("GET", "/api/v1/pipelines"),
        ("POST", "/api/v1/pipelines"),
        ("GET", "/api/v1/pipelines/{pipeline_id}"),
        ("PUT", "/api/v1/pipelines/{pipeline_id}"),
        ("DELETE", "/api/v1/pipelines/{pipeline_id}"),
    }
    assert paths == expected


def test_route_precedence_runs_does_not_hit_pipeline_id(env):
    client, _, _, _ = env
    res = client.get("/api/v1/pipelines/runs")
    assert res.status_code == 200
    assert res.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}

    missing = client.get(f"/api/v1/pipelines/runs/{uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Pipeline run not found."


def test_pipeline_crud_and_source_schema_validation(env):
    client, factory, _, _ = env

    # Upload a legacy CSV dataset via v0.1.0 endpoint.
    upload = client.post(
        "/api/v1/datasets",
        files={"file": ("legacy.csv", MESSY_CSV, "text/csv")},
    )
    assert upload.status_code == 201
    src_id = upload.json()["id"]

    # Reject unknown/wrong-case column against source_dataset_id schema.
    bad_col = client.post(
        "/api/v1/pipelines",
        json={
            "name": "Bad case",
            "default_mode": "elt",
            "source_dataset_id": src_id,
            "steps": [{"step_type": "trim_strings", "columns": ["customername"]}],
        },
    )
    assert bad_col.status_code == 422

    # Reject invalid transformation sequence (rename then reference old name).
    bad_seq = client.post(
        "/api/v1/pipelines",
        json={
            "name": "Bad seq",
            "default_mode": "elt",
            "source_dataset_id": src_id,
            "steps": [
                {"step_type": "rename_columns", "mapping": {"CustomerName": "customer"}},
                {"step_type": "trim_strings", "columns": ["CustomerName"]},
            ],
        },
    )
    assert bad_seq.status_code == 422

    # Reject non-existent source_dataset_id.
    missing_src = client.post(
        "/api/v1/pipelines",
        json={
            "name": "Ghost",
            "default_mode": "elt",
            "source_dataset_id": str(uuid4()),
            "steps": [],
        },
    )
    assert missing_src.status_code == 404

    # Create valid pipeline (sequential rename -> trim succeeds).
    created = client.post(
        "/api/v1/pipelines",
        json={
            "name": "Clean Customers",
            "description": "Normalize customer name and amount",
            "default_mode": "elt",
            "source_dataset_id": src_id,
            "steps": [
                {"step_type": "rename_columns", "mapping": {"CustomerName": "customer"}},
                {"step_type": "trim_strings", "columns": ["customer"], "case": "lower"},
                {
                    "step_type": "cast_type",
                    "column": "Amount",
                    "target_type": "int",
                    "on_error": "null",
                },
            ],
        },
    )
    assert created.status_code == 201
    _assert_no_internal_leaks(created.text)
    pipe = created.json()
    pipe_id = pipe["id"]
    assert pipe["step_count"] == 3
    assert pipe["recent_runs"] == []

    # List & get detail.
    listed = client.get("/api/v1/pipelines")
    assert listed.status_code == 200
    assert [p["id"] for p in listed.json()] == [pipe_id]

    detail = client.get(f"/api/v1/pipelines/{pipe_id}")
    assert detail.status_code == 200
    assert detail.json()["id"] == pipe_id

    # PUT full replacement validates against source_dataset_id.
    bad_put = client.put(
        f"/api/v1/pipelines/{pipe_id}",
        json={
            "name": "Updated",
            "description": None,
            "default_mode": "etl",
            "source_dataset_id": src_id,
            "steps": [{"step_type": "drop_columns", "columns": ["Missing"]}],
        },
    )
    assert bad_put.status_code == 422

    ok_put = client.put(
        f"/api/v1/pipelines/{pipe_id}",
        json={
            "name": "Clean Customers v2",
            "description": "Updated",
            "default_mode": "etl",
            "source_dataset_id": src_id,
            "steps": [{"step_type": "trim_strings", "columns": ["CustomerName"]}],
        },
    )
    assert ok_put.status_code == 200
    assert ok_put.json()["name"] == "Clean Customers v2"
    assert ok_put.json()["default_mode"] == "etl"
    assert ok_put.json()["step_count"] == 1

    # Run saved pipeline so history exists before DELETE.
    run_res = client.post(
        "/api/v1/pipelines/run",
        json={
            "dataset_id": src_id,
            "pipeline_id": pipe_id,
            "mode": "etl",
            "output_name": "cleaned_v2",
        },
    )
    assert run_res.status_code == 201
    run_id = run_res.json()["run_id"]

    # DELETE pipeline preserves run history with pipeline_id=None.
    deleted = client.delete(f"/api/v1/pipelines/{pipe_id}")
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/pipelines/{pipe_id}").status_code == 404

    with factory() as db:
        run = db.get(PipelineRun, run_id)
        assert run is not None
        assert run.pipeline_id is None


def test_ingest_etl_and_elt_privacy_and_validation(env):
    client, factory, store, upload_dir = env

    # ETL ingest: no persistent raw CSV or raw.* table; source_dataset_id=None.
    etl_res = _ingest_csv(
        client,
        mode="etl",
        name="etl_output",
        steps=[
            {"step_type": "trim_strings", "columns": ["CustomerName"], "case": "lower"},
            {
                "step_type": "cast_type",
                "column": "Amount",
                "target_type": "float",
                "on_error": "null",
            },
        ],
    )
    assert etl_res.status_code == 201
    _assert_no_internal_leaks(etl_res.text)
    etl_body = etl_res.json()
    assert etl_body["source_dataset_id"] is None
    assert etl_body["output_dataset"]["parent_dataset_id"] is None
    assert etl_body["output_dataset"]["ingestion_mode"] == "etl"
    assert etl_body["output_dataset"]["storage_backend"] == "duckdb"
    assert etl_body["validation_report"]["cast_errors_total"] == 1
    assert list(upload_dir.iterdir()) == []
    with store.read_session() as conn:
        assert store.list_schema_tables(conn, "raw") == []

    # ELT ingest: raw CSV + raw.* + processed.* created.
    elt_res = _ingest_csv(
        client,
        mode="elt",
        name="elt_output",
        steps=[
            {"step_type": "trim_strings", "columns": ["CustomerName"], "case": "lower"},
            {
                "step_type": "cast_type",
                "column": "Amount",
                "target_type": "int",
                "on_error": "null",
            },
        ],
    )
    assert elt_res.status_code == 201
    _assert_no_internal_leaks(elt_res.text)
    elt_body = elt_res.json()
    src_id = elt_body["source_dataset_id"]
    out_id = elt_body["output_dataset"]["id"]
    assert src_id is not None
    assert elt_body["output_dataset"]["parent_dataset_id"] == src_id
    assert (upload_dir / f"{src_id}.csv").exists()

    # Existing v0.1.0 endpoints work seamlessly on DuckDB processed dataset.
    prof = client.get(f"/api/v1/datasets/{out_id}/profile")
    assert prof.status_code == 200
    assert prof.json()["row_count"] == 3
    _assert_no_internal_leaks(prof.text)

    prev_ds = client.get(f"/api/v1/datasets/{out_id}/preview")
    assert prev_ds.status_code == 200
    assert "_row_id" not in prev_ds.json()["columns"]

    # Query-param mode without form mode must be rejected (422).
    bad_query_mode = client.post(
        "/api/v1/pipelines/ingest?mode=elt",
        data={"steps_json": "[]"},
        files={"file": ("x.csv", MESSY_CSV, "text/csv")},
    )
    assert bad_query_mode.status_code == 422

    # Invalid extension, bad mode, malformed steps_json, on_error=fail, 0-row output.
    assert (
        _ingest_csv(client, mode="etl", steps=[], filename="notes.txt").status_code
        == 422
    )
    assert _ingest_csv(client, mode="bad", steps=[]).status_code == 422
    assert (
        client.post(
            "/api/v1/pipelines/ingest",
            data={"mode": "etl", "steps_json": "{not json"},
            files={"file": ("a.csv", MESSY_CSV, "text/csv")},
        ).status_code
        == 422
    )

    fail_cast = _ingest_csv(
        client,
        mode="elt",
        steps=[
            {
                "step_type": "cast_type",
                "column": "Amount",
                "target_type": "int",
                "on_error": "fail",
            }
        ],
    )
    assert fail_cast.status_code == 422
    assert "bad" not in fail_cast.text.lower()  # no raw cell value leaked

    # Oversized upload (>10 MiB) -> 413.
    too_big = b"a\n" + b"1\n" * (5 * 1024 * 1024 + 10)
    big_res = _ingest_csv(client, mode="etl", steps=[], content=too_big)
    assert big_res.status_code == 413

    # Verify failed ELT ingest rolled back raw CSV & table.
    with factory() as db:
        datasets = db.scalars(select(Dataset)).all()
        assert {d.id for d in datasets} == {etl_body["output_dataset"]["id"], src_id, out_id}


def test_run_xor_and_error_mappings(env, monkeypatch: pytest.MonkeyPatch):
    client, factory, _, _ = env

    upload = client.post(
        "/api/v1/datasets",
        files={"file": ("src.csv", MESSY_CSV, "text/csv")},
    )
    src_id = upload.json()["id"]

    pipe = client.post(
        "/api/v1/pipelines",
        json={"name": "Saved", "default_mode": "elt", "steps": []},
    ).json()

    # Neither pipeline_id nor steps -> 422.
    neither = client.post(
        "/api/v1/pipelines/run",
        json={"dataset_id": src_id, "mode": "elt"},
    )
    assert neither.status_code == 422

    # Both pipeline_id and steps -> 422.
    both = client.post(
        "/api/v1/pipelines/run",
        json={
            "dataset_id": src_id,
            "pipeline_id": pipe["id"],
            "mode": "elt",
            "steps": [],
        },
    )
    assert both.status_code == 422

    # Missing dataset -> 404.
    missing = client.post(
        "/api/v1/pipelines/run",
        json={"dataset_id": str(uuid4()), "mode": "etl", "steps": []},
    )
    assert missing.status_code == 404

    # Invalid storage state -> 500 without leaking table names or paths.
    with factory() as db:
        ds = db.get(Dataset, src_id)
        ds.storage_status = "missing_csv"
        db.commit()

    unhealthy = client.post(
        "/api/v1/pipelines/run",
        json={"dataset_id": src_id, "mode": "etl", "steps": []},
    )
    assert unhealthy.status_code == 500
    assert "missing_csv" in unhealthy.json()["detail"]
    _assert_no_internal_leaks(unhealthy.text)

    # Restore healthy state and verify timeout maps to 504.
    with factory() as db:
        ds = db.get(Dataset, src_id)
        ds.storage_status = "ok"
        db.commit()

    def _raise_timeout(*_args, **_kwargs):
        raise PipelineTimeoutError("Pipeline execution timed out.")

    monkeypatch.setattr(pipelines_api, "preview_pipeline", _raise_timeout)
    t_res = client.post(
        "/api/v1/pipelines/preview",
        json={"dataset_id": src_id, "mode": "elt", "steps": []},
    )
    assert t_res.status_code == 504
    assert t_res.json()["detail"] == "Pipeline execution timed out."


def test_preview_isolation_warnings_and_truncation(env, monkeypatch: pytest.MonkeyPatch):
    client, factory, store, _ = env
    monkeypatch.setattr(etl_engine, "PREVIEW_MAX_INPUT_ROWS", 2)
    monkeypatch.setattr(etl_engine, "PREVIEW_MAX_OUTPUT_ROWS", 1)

    upload = client.post(
        "/api/v1/datasets",
        files={"file": ("prev.csv", MESSY_CSV, "text/csv")},
    )
    src_id = upload.json()["id"]

    # Both ETL and ELT previews must write zero datasets, runs, or DuckDB tables.
    for mode in ("etl", "elt"):
        res = client.post(
            "/api/v1/pipelines/preview",
            json={
                "dataset_id": src_id,
                "mode": mode,
                "steps": [
                    {
                        "step_type": "filter_rows",
                        "filter": {
                            "column": "CustomerName",
                            "operator": "eq",
                            "value": "NO_MATCH",
                        },
                    }
                ],
            },
        )
        assert res.status_code == 200
        _assert_no_internal_leaks(res.text)
        body = res.json()
        assert body["sample_limited"] is True
        assert body["sampled_rows"] == 2
        assert body["total_rows"] == 3
        assert body["preview_truncated"] is True
        assert body["after_rows"] == []
        assert len(body["warnings"]) == 1

    with factory() as db:
        assert len(db.scalars(select(Dataset)).all()) == 1
        assert db.scalars(select(PipelineRun)).all() == []
    with store.read_session() as conn:
        assert store.list_schema_tables(conn, "raw") == []
        assert store.list_schema_tables(conn, "processed") == []


def test_runs_history_filtering_pagination_and_detail(env):
    client, _, _, _ = env

    p1 = client.post(
        "/api/v1/pipelines",
        json={"name": "P1", "default_mode": "elt", "steps": []},
    ).json()

    elt_in = _ingest_csv(client, mode="elt", steps=[]).json()
    raw_id = elt_in["source_dataset_id"]
    b_id = elt_in["output_dataset"]["id"]

    run2 = client.post(
        "/api/v1/pipelines/run",
        json={"dataset_id": raw_id, "pipeline_id": p1["id"], "mode": "etl"},
    ).json()
    c_id = run2["output_dataset"]["id"]

    # dataset_id filter matches source_dataset_id OR output_dataset_id.
    by_raw = client.get("/api/v1/pipelines/runs", params={"dataset_id": raw_id})
    assert by_raw.status_code == 200
    assert by_raw.json()["total"] == 2

    by_b = client.get("/api/v1/pipelines/runs", params={"dataset_id": b_id})
    assert by_b.json()["total"] == 1

    by_c = client.get("/api/v1/pipelines/runs", params={"dataset_id": c_id})
    assert by_c.json()["total"] == 1

    by_mode = client.get("/api/v1/pipelines/runs", params={"mode": "etl"})
    assert by_mode.json()["total"] == 1

    by_pipe = client.get("/api/v1/pipelines/runs", params={"pipeline_id": p1["id"]})
    assert by_pipe.json()["total"] == 1

    paged = client.get("/api/v1/pipelines/runs", params={"limit": 1, "offset": 1})
    assert paged.status_code == 200
    assert len(paged.json()["items"]) == 1
    assert paged.json()["total"] == 2

    detail = client.get(f"/api/v1/pipelines/runs/{run2['run_id']}")
    assert detail.status_code == 200
    _assert_no_internal_leaks(detail.text)
    assert detail.json()["validation_report"]["rows_out"] == 3


def test_lineage_cascade_delete_and_top_level_409_envelope(env):
    client, factory, store, _ = env

    # A -> B -> C lineage.
    out_b = _ingest_csv(client, mode="elt", steps=[], name="stage_b").json()
    root_id = out_b["source_dataset_id"]
    b_id = out_b["output_dataset"]["id"]
    out_c = client.post(
        "/api/v1/pipelines/run",
        json={"dataset_id": b_id, "mode": "elt", "steps": [], "output_name": "stage_c"},
    ).json()
    c_id = out_c["output_dataset"]["id"]

    with factory() as db:
        db.add(Conversation(id=str(uuid4()), dataset_id=b_id, title="Chat B"))
        db.add(SavedAnalysis(id=str(uuid4()), dataset_id=c_id, name="Saved C", plan_json="{}"))
        db.commit()

    # Non-cascade DELETE A returns top-level 409 JSON structure.
    blocked = client.delete(f"/api/v1/datasets/{root_id}")
    assert blocked.status_code == 409
    body = blocked.json()
    assert body["code"] == "has_dependents"
    assert isinstance(body["detail"], str)
    assert {d["id"] for d in body["dependents"]} == {b_id, c_id}
    assert body["dependent_counts"] == {
        "datasets": 2,
        "conversations": 1,
        "saved_analyses": 1,
    }
    _assert_no_internal_leaks(blocked.text)

    # Storage-busy 409 envelope also uses top-level {"detail", "code"}.
    entered = threading.Event()
    release = threading.Event()

    def hold_write():
        with store.write_session(timeout=5.0):
            entered.set()
            release.wait(timeout=5.0)

    t = threading.Thread(target=hold_write)
    t.start()
    assert entered.wait(timeout=2.0)
    try:
        busy = client.post(
            "/api/v1/pipelines/preview",
            json={"dataset_id": root_id, "mode": "etl", "steps": []},
        )
        assert busy.status_code == 409
        assert busy.headers["retry-after"] == "2"
        assert busy.json()["code"] == "storage_busy"
        assert isinstance(busy.json()["detail"], str)
    finally:
        release.set()
        t.join(timeout=5.0)

    # Cascade delete succeeds.
    cascaded = client.delete(f"/api/v1/datasets/{root_id}?cascade=true")
    assert cascaded.status_code == 204
    assert client.get(f"/api/v1/datasets/{root_id}").status_code == 404
    assert client.get(f"/api/v1/datasets/{b_id}").status_code == 404
    assert client.get(f"/api/v1/datasets/{c_id}").status_code == 404

    # repair_required 409 envelope uses top-level {"detail", "code"}.
    up = client.post(
        "/api/v1/datasets",
        files={"file": ("broken.csv", MESSY_CSV, "text/csv")},
    ).json()
    broken_id = up["id"]
    with factory() as db:
        ds = db.get(Dataset, broken_id)
        ds.storage_status = "invalid_table_ref"
        db.commit()

    repair = client.delete(f"/api/v1/datasets/{broken_id}?cascade=true")
    assert repair.status_code == 409
    assert repair.json()["code"] == "repair_required"
    assert repair.json()["dataset_ids"] == [broken_id]

    # Pipeline template preserved cleanly (sanity).
    with factory() as db:
        assert db.scalars(select(Pipeline)).all() == []
