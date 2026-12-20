from datetime import UTC, datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


class PipelineRun(Base):
    __tablename__ = "pipeline_runs"
    __table_args__ = (
        CheckConstraint(
            "source_dataset_available IN (0, 1)",
            name="ck_pipeline_runs_source_available",
        ),
        CheckConstraint(
            "output_dataset_available IN (0, 1)",
            name="ck_pipeline_runs_output_available",
        ),
        CheckConstraint(
            "is_new_source_upload IN (0, 1)",
            name="ck_pipeline_runs_is_new_source_upload",
        ),
        CheckConstraint(
            "mode IN ('elt', 'etl')",
            name="ck_pipeline_runs_mode",
        ),
        CheckConstraint(
            "status IN ('pending', 'staging', 'validated', "
            "'promoting', 'succeeded', 'failed')",
            name="ck_pipeline_runs_status",
        ),
        CheckConstraint(
            "rows_in IS NULL OR rows_in >= 0",
            name="ck_pipeline_runs_rows_in",
        ),
        CheckConstraint(
            "rows_out IS NULL OR rows_out >= 0",
            name="ck_pipeline_runs_rows_out",
        ),
        CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0",
            name="ck_pipeline_runs_duration_ms",
        ),
        Index(
            "ix_pipeline_runs_status_started_at",
            "status",
            "started_at",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    pipeline_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "pipelines.id",
            name="fk_pipeline_runs_pipeline_id",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )
    source_dataset_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
        index=True,
    )
    output_dataset_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
        index=True,
    )
    intended_raw_table: Mapped[str | None] = mapped_column(
        String(120),
        nullable=True,
    )
    intended_staging_table: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )
    intended_output_table: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )
    source_dataset_available: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    output_dataset_available: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    is_new_source_upload: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    mode: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    steps_json: Mapped[str] = mapped_column(Text, nullable=False)
    rows_in: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rows_out: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    report_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[str] = mapped_column(
        String(40),
        default=utc_now,
        nullable=False,
    )
    finished_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
