from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


class Pipeline(Base):
    __tablename__ = "pipelines"
    __table_args__ = (
        CheckConstraint(
            "default_mode IN ('elt', 'etl')",
            name="ck_pipelines_default_mode",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    default_mode: Mapped[str] = mapped_column(String(10), nullable=False)
    steps_json: Mapped[str] = mapped_column(Text, nullable=False)
    source_dataset_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
        index=True,
    )
    created_at: Mapped[str] = mapped_column(
        String(40),
        default=utc_now,
        nullable=False,
    )
    updated_at: Mapped[str] = mapped_column(
        String(40),
        default=utc_now,
        nullable=False,
    )
