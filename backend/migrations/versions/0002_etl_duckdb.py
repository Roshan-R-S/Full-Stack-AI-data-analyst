"""Add ETL/ELT pipeline, run history, cleanup, and dataset lineage schema

Revision ID: 0002_etl_duckdb
Revises: 0001_baseline
Create Date: 2026-12-20 00:05:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_etl_duckdb"
down_revision: str | Sequence[str] | None = "0001_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STORAGE_STATUS_VALUES = (
    "'ok', 'missing_table', 'missing_csv', "
    "'unexpected_csv', 'invalid_table_ref', 'invalid_storage_state'"
)


def upgrade() -> None:
    with op.batch_alter_table("datasets", recreate="always") as batch_op:
        batch_op.add_column(
            sa.Column(
                "layer",
                sa.String(length=20),
                nullable=False,
                server_default=sa.text("'raw'"),
            )
        )
        batch_op.add_column(
            sa.Column(
                "storage_backend",
                sa.String(length=20),
                nullable=False,
                server_default=sa.text("'csv'"),
            )
        )
        batch_op.add_column(
            sa.Column(
                "storage_status",
                sa.String(length=24),
                nullable=False,
                server_default=sa.text("'ok'"),
            )
        )
        batch_op.add_column(
            sa.Column("duckdb_table", sa.String(length=120), nullable=True)
        )
        batch_op.add_column(
            sa.Column("parent_dataset_id", sa.String(length=36), nullable=True)
        )
        batch_op.add_column(
            sa.Column("pipeline_run_id", sa.String(length=36), nullable=True)
        )
        batch_op.add_column(
            sa.Column(
                "ingestion_mode",
                sa.String(length=10),
                nullable=False,
                server_default=sa.text("'raw'"),
            )
        )
        batch_op.create_check_constraint(
            "ck_datasets_layer",
            "layer IN ('raw', 'processed')",
        )
        batch_op.create_check_constraint(
            "ck_datasets_storage_backend",
            "storage_backend IN ('csv', 'duckdb', 'csv+duckdb')",
        )
        batch_op.create_check_constraint(
            "ck_datasets_storage_status",
            f"storage_status IN ({STORAGE_STATUS_VALUES})",
        )
        batch_op.create_check_constraint(
            "ck_datasets_ingestion_mode",
            "ingestion_mode IN ('raw', 'elt', 'etl')",
        )
        batch_op.create_foreign_key(
            "fk_datasets_parent_dataset_id",
            "datasets",
            ["parent_dataset_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch_op.create_index(
            "ix_datasets_parent_dataset_id",
            ["parent_dataset_id"],
            unique=False,
        )
        batch_op.create_index(
            "ix_datasets_pipeline_run_id",
            ["pipeline_run_id"],
            unique=False,
        )

    op.create_table(
        "pipelines",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("default_mode", sa.String(length=10), nullable=False),
        sa.Column("steps_json", sa.Text(), nullable=False),
        sa.Column("source_dataset_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.String(length=40), nullable=False),
        sa.Column("updated_at", sa.String(length=40), nullable=False),
        sa.CheckConstraint(
            "default_mode IN ('elt', 'etl')",
            name="ck_pipelines_default_mode",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_pipelines_source_dataset_id",
        "pipelines",
        ["source_dataset_id"],
        unique=False,
    )

    op.create_table(
        "pipeline_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("pipeline_id", sa.String(length=36), nullable=True),
        sa.Column("source_dataset_id", sa.String(length=36), nullable=True),
        sa.Column("output_dataset_id", sa.String(length=36), nullable=True),
        sa.Column("intended_raw_table", sa.String(length=120), nullable=True),
        sa.Column(
            "intended_staging_table",
            sa.String(length=120),
            nullable=False,
        ),
        sa.Column(
            "intended_output_table",
            sa.String(length=120),
            nullable=False,
        ),
        sa.Column(
            "source_dataset_available",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "output_dataset_available",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "is_new_source_upload",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("mode", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("steps_json", sa.Text(), nullable=False),
        sa.Column("rows_in", sa.Integer(), nullable=True),
        sa.Column("rows_out", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("report_json", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.String(length=40), nullable=False),
        sa.Column("finished_at", sa.String(length=40), nullable=True),
        sa.CheckConstraint(
            "source_dataset_available IN (0, 1)",
            name="ck_pipeline_runs_source_available",
        ),
        sa.CheckConstraint(
            "output_dataset_available IN (0, 1)",
            name="ck_pipeline_runs_output_available",
        ),
        sa.CheckConstraint(
            "is_new_source_upload IN (0, 1)",
            name="ck_pipeline_runs_is_new_source_upload",
        ),
        sa.CheckConstraint(
            "mode IN ('elt', 'etl')",
            name="ck_pipeline_runs_mode",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'staging', 'validated', "
            "'promoting', 'succeeded', 'failed')",
            name="ck_pipeline_runs_status",
        ),
        sa.CheckConstraint(
            "rows_in IS NULL OR rows_in >= 0",
            name="ck_pipeline_runs_rows_in",
        ),
        sa.CheckConstraint(
            "rows_out IS NULL OR rows_out >= 0",
            name="ck_pipeline_runs_rows_out",
        ),
        sa.CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0",
            name="ck_pipeline_runs_duration_ms",
        ),
        sa.ForeignKeyConstraint(
            ["pipeline_id"],
            ["pipelines.id"],
            name="fk_pipeline_runs_pipeline_id",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_pipeline_runs_pipeline_id",
        "pipeline_runs",
        ["pipeline_id"],
        unique=False,
    )
    op.create_index(
        "ix_pipeline_runs_source_dataset_id",
        "pipeline_runs",
        ["source_dataset_id"],
        unique=False,
    )
    op.create_index(
        "ix_pipeline_runs_output_dataset_id",
        "pipeline_runs",
        ["output_dataset_id"],
        unique=False,
    )
    op.create_index(
        "ix_pipeline_runs_status_started_at",
        "pipeline_runs",
        ["status", "started_at"],
        unique=False,
    )

    op.create_table(
        "pending_cleanups",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("target_type", sa.String(length=30), nullable=False),
        sa.Column("target_ref", sa.String(length=255), nullable=False),
        sa.Column("reason", sa.String(length=120), nullable=False),
        sa.Column(
            "attempts",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.String(length=40), nullable=False),
        sa.CheckConstraint(
            "target_type IN ('duckdb_table', 'csv_file')",
            name="ck_pending_cleanups_target_type",
        ),
        sa.CheckConstraint(
            "attempts >= 0",
            name="ck_pending_cleanups_attempts",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_pending_cleanups_target_type",
        "pending_cleanups",
        ["target_type"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_pending_cleanups_target_type",
        table_name="pending_cleanups",
    )
    op.drop_table("pending_cleanups")

    op.drop_index(
        "ix_pipeline_runs_status_started_at",
        table_name="pipeline_runs",
    )
    op.drop_index(
        "ix_pipeline_runs_output_dataset_id",
        table_name="pipeline_runs",
    )
    op.drop_index(
        "ix_pipeline_runs_source_dataset_id",
        table_name="pipeline_runs",
    )
    op.drop_index(
        "ix_pipeline_runs_pipeline_id",
        table_name="pipeline_runs",
    )
    op.drop_table("pipeline_runs")

    op.drop_index(
        "ix_pipelines_source_dataset_id",
        table_name="pipelines",
    )
    op.drop_table("pipelines")

    with op.batch_alter_table("datasets", recreate="always") as batch_op:
        batch_op.drop_index("ix_datasets_pipeline_run_id")
        batch_op.drop_index("ix_datasets_parent_dataset_id")
        batch_op.drop_constraint(
            "fk_datasets_parent_dataset_id",
            type_="foreignkey",
        )
        batch_op.drop_constraint(
            "ck_datasets_ingestion_mode",
            type_="check",
        )
        batch_op.drop_constraint(
            "ck_datasets_storage_status",
            type_="check",
        )
        batch_op.drop_constraint(
            "ck_datasets_storage_backend",
            type_="check",
        )
        batch_op.drop_constraint(
            "ck_datasets_layer",
            type_="check",
        )
        batch_op.drop_column("ingestion_mode")
        batch_op.drop_column("pipeline_run_id")
        batch_op.drop_column("parent_dataset_id")
        batch_op.drop_column("duckdb_table")
        batch_op.drop_column("storage_status")
        batch_op.drop_column("storage_backend")
        batch_op.drop_column("layer")
