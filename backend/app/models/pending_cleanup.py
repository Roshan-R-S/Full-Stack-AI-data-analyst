from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


class PendingCleanup(Base):
    __tablename__ = "pending_cleanups"
    __table_args__ = (
        CheckConstraint(
            "target_type IN ('duckdb_table', 'csv_file')",
            name="ck_pending_cleanups_target_type",
        ),
        CheckConstraint(
            "attempts >= 0",
            name="ck_pending_cleanups_attempts",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    target_type: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        index=True,
    )
    target_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    reason: Mapped[str] = mapped_column(String(120), nullable=False)
    attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(
        String(40),
        default=utc_now,
        nullable=False,
    )
