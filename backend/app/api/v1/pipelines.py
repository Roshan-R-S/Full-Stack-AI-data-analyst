from __future__ import annotations

import logging
from pathlib import Path
from typing import NoReturn
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.datasets import serialize_dataset
from app.core.config import MAX_UPLOAD_BYTES, UPLOAD_DIR
from app.core.errors import storage_busy_error
from app.db.session import get_db
from app.etl.constants import MAX_PIPELINE_STEPS
from app.etl.csv_contract import CsvValidationError
from app.etl.duckdb_store import StorageBusyError, StorageShuttingDownError
from app.etl.engine import (
    RunOutcome,
    execute_pipeline_ingest,
    execute_pipeline_run,
    preview_pipeline,
)
from app.etl.quality import PipelineExecutionError, PipelineTimeoutError
from app.etl.schemas import (
    DatasetOutput,
    PipelineCreateRequest,
    PipelineDetail,
    PipelineMode,
    PipelinePreviewRequest,
    PipelinePreviewResponse,
    PipelineRunDetail,
    PipelineRunListResponse,
    PipelineRunRequest,
    PipelineRunResponse,
    PipelineStep,
    PipelineSummary,
    PipelineUpdateRequest,
    PreviewColumn,
    RunStatus,
)
from app.etl.service import (
    create_pipeline,
    delete_pipeline,
    deserialize_steps,
    list_pipeline_runs,
    serialize_pipeline_detail,
    serialize_pipeline_summary,
    serialize_run_detail,
    update_pipeline,
)
from app.etl.validator import PipelineValidationError, validate_pipeline_steps
from app.models.pipeline import Pipeline
from app.models.pipeline_run import PipelineRun
from app.services.dataset_io import read_pipeline_input_df

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/pipelines", tags=["Pipelines"])

_STEPS_LIST_ADAPTER = TypeAdapter(list[PipelineStep])
_HANDLED_PIPELINE_ERRORS = (
    HTTPException,
    LookupError,
    CsvValidationError,
    PipelineValidationError,
    PipelineExecutionError,
    StorageBusyError,
    PipelineTimeoutError,
    StorageShuttingDownError,
    OSError,
    RuntimeError,
)


def _get_pipeline_or_404(pipeline_id: str, db: Session) -> Pipeline:
    pipeline = db.get(Pipeline, pipeline_id)
    if pipeline is None:
        raise HTTPException(status_code=404, detail="Pipeline not found.")
    return pipeline


def _raise_for_engine_error(exc: Exception) -> NoReturn:
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, LookupError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(
        exc,
        (CsvValidationError, PipelineValidationError, PipelineExecutionError),
    ):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if isinstance(exc, StorageBusyError):
        raise storage_busy_error() from exc
    if isinstance(exc, PipelineTimeoutError):
        raise HTTPException(
            status_code=504,
            detail="Pipeline execution timed out.",
        ) from exc
    if isinstance(exc, StorageShuttingDownError):
        raise HTTPException(
            status_code=503,
            detail="Server is shutting down.",
        ) from exc
    if isinstance(exc, OSError):
        logger.exception("Pipeline storage I/O failure.")
        raise HTTPException(
            status_code=503,
            detail="Pipeline storage operation failed. Please retry.",
        ) from exc
    if isinstance(exc, RuntimeError):
        logger.warning("Pipeline unavailable: %s", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail=str(exc),
        ) from exc
    logger.exception("Unexpected pipeline error.")
    raise HTTPException(
        status_code=500,
        detail="Pipeline operation failed.",
    ) from exc


def _build_run_response(outcome: RunOutcome) -> PipelineRunResponse:
    return PipelineRunResponse(
        run_id=outcome.run.id,
        pipeline_id=outcome.run.pipeline_id,
        mode=outcome.run.mode,  # type: ignore[arg-type]
        status="succeeded",
        source_dataset_id=outcome.run.source_dataset_id,
        output_dataset=DatasetOutput.model_validate(
            serialize_dataset(outcome.output_dataset)
        ),
        duration_ms=int(outcome.run.duration_ms or 0),
        validation_report=outcome.validation_report,
    )


def _validate_steps_for_source_dataset(
    source_dataset_id: UUID | None,
    steps: list[PipelineStep],
    db: Session,
) -> None:
    if source_dataset_id is None:
        return
    try:
        _df, schema = read_pipeline_input_df(
            str(source_dataset_id),
            db,
            upload_dir=UPLOAD_DIR,
        )
        validate_pipeline_steps(schema, steps)
    except _HANDLED_PIPELINE_ERRORS as exc:
        _raise_for_engine_error(exc)


def _parse_steps_json(steps_json: str) -> list[PipelineStep]:
    try:
        steps = _STEPS_LIST_ADAPTER.validate_json(steps_json)
    except ValidationError as exc:
        messages = []
        for err in exc.errors()[:5]:
            loc = ".".join(str(part) for part in err.get("loc", ()))
            msg = str(err.get("msg", "Invalid value."))
            messages.append(f"{loc}: {msg}" if loc else msg)
        raise HTTPException(
            status_code=422,
            detail="Invalid steps_json: " + "; ".join(messages),
        ) from exc
    if len(steps) > MAX_PIPELINE_STEPS:
        raise HTTPException(
            status_code=422,
            detail=f"Pipeline cannot exceed {MAX_PIPELINE_STEPS} steps.",
        )
    return steps


# ---------------------------------------------------------------------------
# Static routes MUST be registered strictly BEFORE /{pipeline_id}
# ---------------------------------------------------------------------------


@router.post("/preview", response_model=PipelinePreviewResponse)
def preview_pipeline_endpoint(
    request: PipelinePreviewRequest,
    db: Session = Depends(get_db),
) -> PipelinePreviewResponse:
    try:
        result = preview_pipeline(
            str(request.dataset_id),
            request.mode,
            request.steps,
            db,
            upload_dir=UPLOAD_DIR,
        )
    except _HANDLED_PIPELINE_ERRORS as exc:
        _raise_for_engine_error(exc)

    return PipelinePreviewResponse(
        dataset_id=result.dataset_id,
        mode=result.mode,
        sample_limited=result.sample_limited,
        sampled_rows=result.sampled_rows,
        total_rows=result.total_rows,
        preview_truncated=result.preview_truncated,
        before_columns=[PreviewColumn(**c) for c in result.before_columns],
        after_columns=[PreviewColumn(**c) for c in result.after_columns],
        before_rows=result.before_rows,
        after_rows=result.after_rows,
        validation_report=result.validation_report,
        warnings=result.warnings,
    )


@router.post("/ingest", response_model=PipelineRunResponse, status_code=201)
async def ingest_pipeline_endpoint(
    file: UploadFile = File(...),
    mode: str = Form(...),
    name: str | None = Form(default=None),
    steps_json: str = Form(...),
    db: Session = Depends(get_db),
) -> PipelineRunResponse:
    try:
        if mode not in {"etl", "elt"}:
            raise HTTPException(
                status_code=422,
                detail="Mode must be 'etl' or 'elt'.",
            )

        filename = Path(file.filename or "").name
        if Path(filename).suffix.lower() != ".csv":
            raise HTTPException(
                status_code=422,
                detail="Only CSV files are supported.",
            )
        if len(filename) > 255:
            raise HTTPException(
                status_code=422,
                detail="Filename is too long.",
            )

        clean_name: str | None = None
        if name is not None:
            stripped = name.strip()
            if len(stripped) > 255:
                raise HTTPException(
                    status_code=422,
                    detail="Output dataset name is too long.",
                )
            clean_name = stripped or None

        steps = _parse_steps_json(steps_json)

        content = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail="CSV exceeds the 10 MB upload limit.",
            )

        try:
            outcome = execute_pipeline_ingest(
                content,
                filename,
                mode,  # type: ignore[arg-type]
                steps,
                db,
                output_name=clean_name,
                upload_dir=UPLOAD_DIR,
            )
        except _HANDLED_PIPELINE_ERRORS as exc:
            _raise_for_engine_error(exc)

        return _build_run_response(outcome)
    finally:
        await file.close()


@router.post("/run", response_model=PipelineRunResponse, status_code=201)
def run_pipeline_endpoint(
    request: PipelineRunRequest,
    db: Session = Depends(get_db),
) -> PipelineRunResponse:
    resolved_pipeline_id: str | None = None
    if request.pipeline_id is not None:
        pipeline = _get_pipeline_or_404(str(request.pipeline_id), db)
        resolved_pipeline_id = pipeline.id
        steps = deserialize_steps(pipeline.steps_json)
    else:
        assert request.steps is not None
        steps = request.steps

    clean_output_name: str | None = None
    if request.output_name is not None:
        stripped = request.output_name.strip()
        clean_output_name = stripped or None

    try:
        outcome = execute_pipeline_run(
            str(request.dataset_id),
            request.mode,
            steps,
            db,
            output_name=clean_output_name,
            pipeline_id=resolved_pipeline_id,
            upload_dir=UPLOAD_DIR,
        )
    except _HANDLED_PIPELINE_ERRORS as exc:
        _raise_for_engine_error(exc)

    return _build_run_response(outcome)


@router.get("/runs", response_model=PipelineRunListResponse)
def list_pipeline_runs_endpoint(
    pipeline_id: UUID | None = Query(default=None),
    dataset_id: UUID | None = Query(default=None),
    mode: PipelineMode | None = Query(default=None),
    status: RunStatus | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> PipelineRunListResponse:
    return list_pipeline_runs(
        db,
        pipeline_id=pipeline_id,
        dataset_id=dataset_id,
        mode=mode,
        status=status,
        limit=limit,
        offset=offset,
    )


@router.get("/runs/{run_id}", response_model=PipelineRunDetail)
def get_pipeline_run_endpoint(
    run_id: str,
    db: Session = Depends(get_db),
) -> PipelineRunDetail:
    run = db.get(PipelineRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Pipeline run not found.")
    return serialize_run_detail(run)


@router.get("", response_model=list[PipelineSummary])
def list_pipelines_endpoint(
    db: Session = Depends(get_db),
) -> list[PipelineSummary]:
    rows = db.scalars(
        select(Pipeline).order_by(Pipeline.updated_at.desc(), Pipeline.id.desc())
    ).all()
    return [serialize_pipeline_summary(p) for p in rows]


@router.post("", response_model=PipelineDetail, status_code=201)
def create_pipeline_endpoint(
    request: PipelineCreateRequest,
    db: Session = Depends(get_db),
) -> PipelineDetail:
    _validate_steps_for_source_dataset(request.source_dataset_id, request.steps, db)
    pipeline = create_pipeline(db, request)
    return serialize_pipeline_detail(db, pipeline)


@router.get("/{pipeline_id}", response_model=PipelineDetail)
def get_pipeline_endpoint(
    pipeline_id: str,
    db: Session = Depends(get_db),
) -> PipelineDetail:
    pipeline = _get_pipeline_or_404(pipeline_id, db)
    return serialize_pipeline_detail(db, pipeline)


@router.put("/{pipeline_id}", response_model=PipelineDetail)
def update_pipeline_endpoint(
    pipeline_id: str,
    request: PipelineUpdateRequest,
    db: Session = Depends(get_db),
) -> PipelineDetail:
    pipeline = _get_pipeline_or_404(pipeline_id, db)
    _validate_steps_for_source_dataset(request.source_dataset_id, request.steps, db)
    updated = update_pipeline(db, pipeline, request)
    return serialize_pipeline_detail(db, updated)


@router.delete("/{pipeline_id}", status_code=204)
def delete_pipeline_endpoint(
    pipeline_id: str,
    db: Session = Depends(get_db),
) -> Response:
    pipeline = _get_pipeline_or_404(pipeline_id, db)
    delete_pipeline(db, pipeline)
    return Response(status_code=204)
