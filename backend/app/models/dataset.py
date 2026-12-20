from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base

STORAGE_STATUS_CHECK_SQL = (
    "storage_status IN ('ok', 'missing_table', 'missing_csv', "
    "'unexpected_csv', 'invalid_table_ref', 'invalid_storage_state')"
)


class Dataset(Base):
    __tablename__ = "datasets"
    __table_args__ = (
        CheckConstraint("layer IN ('raw', 'processed')", name="ck_datasets_layer"),
        CheckConstraint(
            "storage_backend IN ('csv', 'duckdb', 'csv+duckdb')",
            name="ck_datasets_storage_backend",
        ),
        CheckConstraint(
            STORAGE_STATUS_CHECK_SQL,
            name="ck_datasets_storage_status",
        ),
        CheckConstraint(
            "ingestion_mode IN ('raw', 'elt', 'etl')",
            name="ck_datasets_ingestion_mode",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    column_count: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_at: Mapped[str] = mapped_column(
        String(40),
        default=lambda: datetime.now(UTC).isoformat(),
        nullable=False,
    )
    layer: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="raw",
        server_default=text("'raw'"),
    )
    storage_backend: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="csv",
        server_default=text("'csv'"),
    )
    storage_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="ok",
        server_default=text("'ok'"),
    )
    duckdb_table: Mapped[str | None] = mapped_column(String(120), nullable=True)
    parent_dataset_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "datasets.id",
            name="fk_datasets_parent_dataset_id",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )
    pipeline_run_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
        index=True,
    )
    ingestion_mode: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="raw",
        server_default=text("'raw'"),
    )
