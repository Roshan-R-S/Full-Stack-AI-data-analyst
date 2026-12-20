from __future__ import annotations

import json
from collections import deque
from uuid import UUID, uuid4

from pydantic import TypeAdapter
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.etl.schemas import (
    PipelineCreateRequest,
    PipelineDetail,
    PipelineRunDetail,
    PipelineRunListResponse,
    PipelineRunSummary,
    PipelineStep,
    PipelineSummary,
    PipelineUpdateRequest,
    ValidationReport,
)
from app.models.conversation import Conversation
from app.models.dataset import Dataset
from app.models.pipeline import Pipeline, utc_now
from app.models.pipeline_run import PipelineRun
from app.models.saved_analysis import SavedAnalysis

_STEPS_ADAPTER = TypeAdapter(list[PipelineStep])


def serialize_steps(steps: list[PipelineStep]) -> str:
    return json.dumps([step.model_dump(mode="json") for step in steps])


def deserialize_steps(steps_json: str) -> list[PipelineStep]:
    return _STEPS_ADAPTER.validate_json(steps_json)


def serialize_pipeline_summary(pipeline: Pipeline) -> PipelineSummary:
    raw_steps = json.loads(pipeline.steps_json)
    return PipelineSummary(
        id=pipeline.id,
        name=pipeline.name,
        description=pipeline.description,
        default_mode=pipeline.default_mode,  # type: ignore[arg-type]
        source_dataset_id=pipeline.source_dataset_id,
        step_count=len(raw_steps),
        created_at=pipeline.created_at,
        updated_at=pipeline.updated_at,
    )


def serialize_run_summary(run: PipelineRun) -> PipelineRunSummary:
    return PipelineRunSummary(
        id=run.id,
        pipeline_id=run.pipeline_id,
        source_dataset_id=run.source_dataset_id,
        output_dataset_id=run.output_dataset_id,
        source_dataset_available=bool(run.source_dataset_available),
        output_dataset_available=bool(run.output_dataset_available),
        mode=run.mode,  # type: ignore[arg-type]
        status=run.status,  # type: ignore[arg-type]
        rows_in=run.rows_in,
        rows_out=run.rows_out,
        duration_ms=run.duration_ms,
        error_message=run.error_message,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )


def serialize_run_detail(run: PipelineRun) -> PipelineRunDetail:
    summary = serialize_run_summary(run)
    report = (
        ValidationReport.model_validate_json(run.report_json)
        if run.report_json
        else None
    )
    return PipelineRunDetail(
        **summary.model_dump(),
        steps=deserialize_steps(run.steps_json),
        validation_report=report,
    )


def serialize_pipeline_detail(
    db: Session,
    pipeline: Pipeline,
    *,
    recent_limit: int = 10,
) -> PipelineDetail:
    summary = serialize_pipeline_summary(pipeline)
    runs = db.scalars(
        select(PipelineRun)
        .where(PipelineRun.pipeline_id == pipeline.id)
        .order_by(PipelineRun.started_at.desc(), PipelineRun.id.desc())
        .limit(recent_limit)
    ).all()
    return PipelineDetail(
        **summary.model_dump(),
        steps=deserialize_steps(pipeline.steps_json),
        recent_runs=[serialize_run_summary(r) for r in runs],
    )


def create_pipeline(
    db: Session,
    request: PipelineCreateRequest,
) -> Pipeline:
    now = utc_now()
    pipeline = Pipeline(
        id=str(uuid4()),
        name=request.name,
        description=request.description,
        default_mode=request.default_mode,
        steps_json=serialize_steps(request.steps),
        source_dataset_id=(
            str(request.source_dataset_id)
            if request.source_dataset_id is not None
            else None
        ),
        created_at=now,
        updated_at=now,
    )
    db.add(pipeline)
    db.commit()
    db.refresh(pipeline)
    return pipeline


def update_pipeline(
    db: Session,
    pipeline: Pipeline,
    request: PipelineUpdateRequest,
) -> Pipeline:
    pipeline.name = request.name
    pipeline.description = request.description
    pipeline.default_mode = request.default_mode
    pipeline.source_dataset_id = (
        str(request.source_dataset_id)
        if request.source_dataset_id is not None
        else None
    )
    pipeline.steps_json = serialize_steps(request.steps)
    pipeline.updated_at = utc_now()
    db.commit()
    db.refresh(pipeline)
    return pipeline


def delete_pipeline(db: Session, pipeline: Pipeline) -> None:
    """Delete pipeline definition while preserving run history (SET NULL)."""
    db.execute(
        update(PipelineRun)
        .where(PipelineRun.pipeline_id == pipeline.id)
        .values(pipeline_id=None)
    )
    db.delete(pipeline)
    db.commit()


def list_pipeline_runs(
    db: Session,
    *,
    pipeline_id: UUID | None = None,
    dataset_id: UUID | None = None,
    mode: str | None = None,
    status: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> PipelineRunListResponse:
    stmt = select(PipelineRun)
    count_stmt = select(func.count()).select_from(PipelineRun)

    if pipeline_id is not None:
        cond = PipelineRun.pipeline_id == str(pipeline_id)
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)
    if dataset_id is not None:
        ds_str = str(dataset_id)
        cond = or_(
            PipelineRun.source_dataset_id == ds_str,
            PipelineRun.output_dataset_id == ds_str,
        )
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)
    if mode is not None:
        cond = PipelineRun.mode == mode
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)
    if status is not None:
        cond = PipelineRun.status == status
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.scalars(
        stmt.order_by(PipelineRun.started_at.desc(), PipelineRun.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return PipelineRunListResponse(
        items=[serialize_run_summary(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


def get_descendant_closure(
    db: Session,
    root_dataset_id: str,
) -> list[tuple[Dataset, int]]:
    """Compute recursive descendant closure (root excluded) with BFS depth.

    Returns list of (Dataset, depth) ordered deepest-first (leaves first)
    so deletion satisfies `parent_dataset_id ON DELETE RESTRICT`.
    """
    children_map: dict[str, list[Dataset]] = {}
    all_rows = db.scalars(select(Dataset)).all()
    for row in all_rows:
        if row.parent_dataset_id is not None:
            children_map.setdefault(row.parent_dataset_id, []).append(row)

    visited: set[str] = {root_dataset_id}
    queue: deque[tuple[str, int]] = deque([(root_dataset_id, 0)])
    descendants: list[tuple[Dataset, int]] = []

    while queue:
        current_id, depth = queue.popleft()
        for child in children_map.get(current_id, ()):
            if child.id in visited:
                continue
            visited.add(child.id)
            child_depth = depth + 1
            descendants.append((child, child_depth))
            queue.append((child.id, child_depth))

    # Reverse depth order so leaves are deleted before parents.
    descendants.sort(key=lambda pair: (-pair[1], pair[0].id))
    return descendants


def get_dependent_counts(
    db: Session,
    dataset_ids: list[str],
) -> dict[str, int]:
    if not dataset_ids:
        return {"datasets": 0, "conversations": 0, "saved_analyses": 0}
    conv_count = int(
        db.scalar(
            select(func.count())
            .select_from(Conversation)
            .where(Conversation.dataset_id.in_(dataset_ids))
        )
        or 0
    )
    saved_count = int(
        db.scalar(
            select(func.count())
            .select_from(SavedAnalysis)
            .where(SavedAnalysis.dataset_id.in_(dataset_ids))
        )
        or 0
    )
    return {
        "datasets": len(dataset_ids),
        "conversations": conv_count,
        "saved_analyses": saved_count,
    }
