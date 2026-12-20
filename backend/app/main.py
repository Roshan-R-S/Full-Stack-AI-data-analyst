import logging
from contextlib import asynccontextmanager
from pathlib import Path

from alembic.script import ScriptDirectory
from fastapi import FastAPI
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from app.api.v1.router import api_router
from app.core.errors import register_error_handlers
from app.core.local_security import local_security_middleware
from app.core.request_limits import LocalRequestGuard
from app.db.migration_helper import (
    IncompatibleSchemaError,
    build_alembic_config,
    migrate_database,
    verify_v010_baseline_schema,
)
from app.db.session import SessionLocal, engine
from app.etl.duckdb_store import DuckDBStore, get_duckdb_store
from app.etl.recovery import reconcile_on_startup
from app.models.conversation import Conversation  # noqa: F401
from app.models.dataset import Dataset  # noqa: F401
from app.models.message import Message  # noqa: F401
from app.models.pending_cleanup import PendingCleanup  # noqa: F401
from app.models.pipeline import Pipeline  # noqa: F401
from app.models.pipeline_run import PipelineRun  # noqa: F401
from app.models.saved_analysis import SavedAnalysis  # noqa: F401

logger = logging.getLogger(__name__)


def _schema_supports_etl(target_engine: Engine = engine) -> bool:
    inspector = inspect(target_engine)
    tables = set(inspector.get_table_names())
    if not {"datasets", "pipelines", "pipeline_runs", "pending_cleanups"}.issubset(
        tables
    ):
        return False
    dataset_cols = {col["name"] for col in inspector.get_columns("datasets")}
    return "storage_status" in dataset_cols


def _get_sqlite_db_path(target_engine: Engine) -> Path:
    database = target_engine.url.database
    if not database or database == ":memory:":
        raise IncompatibleSchemaError(
            "Startup Alembic validation requires a file-backed SQLite database."
        )
    return Path(database)


def _get_current_alembic_revision(target_engine: Engine) -> str | None:
    with target_engine.connect() as conn:
        row = conn.execute(text("SELECT version_num FROM alembic_version")).fetchone()
    return str(row[0]) if row else None


def initialize_database_on_startup(
    target_engine: Engine,
    store: DuckDBStore,
    session_factory,
) -> bool:
    """Validate or initialize SQLite strictly through Alembic (never create_all).

    Returns True when ETL/ELT storage is ready (DuckDB opened and reconciled),
    or False when running read/legacy-compatible mode on an unmigrated v0.1.0 DB.
    """
    db_path = _get_sqlite_db_path(target_engine)
    existing_tables = {
        name
        for name in inspect(target_engine).get_table_names()
        if not name.startswith("sqlite_")
    }

    if not existing_tables:
        migrate_database(db_path)
        if not _schema_supports_etl(target_engine):
            raise IncompatibleSchemaError(
                "Alembic upgrade completed, but required ETL tables/columns are missing."
            )
        store.open()
        with session_factory() as db:
            reconcile_on_startup(db, store)
        return True

    if "alembic_version" in existing_tables:
        expected_head = ScriptDirectory.from_config(
            build_alembic_config(db_path)
        ).get_current_head()
        current_rev = _get_current_alembic_revision(target_engine)
        if current_rev != expected_head:
            raise IncompatibleSchemaError(
                f"Database Alembic revision '{current_rev}' does not match "
                f"expected head '{expected_head}'. Run Alembic upgrade before starting."
            )
        if not _schema_supports_etl(target_engine):
            raise IncompatibleSchemaError(
                "Database reports head Alembic revision, but required ETL "
                "tables/columns are missing."
            )
        store.open()
        with session_factory() as db:
            reconcile_on_startup(db, store)
        return True

    # Unversioned non-empty database: accept verified v0.1.0 DB in compatibility
    # mode without modifying it; refuse any incompatible schema.
    check = verify_v010_baseline_schema(db_path)
    if not check.ok:
        details = "; ".join(check.differences)
        raise IncompatibleSchemaError(
            f"Refusing to start against incompatible unversioned SQLite schema: {details}"
        )

    logger.warning(
        "SQLite database matches unmigrated v0.1.0 baseline schema; leaving it "
        "unmodified. Run Alembic migration before enabling ETL/ELT features."
    )
    return False


@asynccontextmanager
async def lifespan(app: FastAPI):
    store = get_duckdb_store()
    initialize_database_on_startup(engine, store, SessionLocal)

    try:
        yield
    finally:
        store.shutdown()


app = FastAPI(
    title="Full Stack AI Data Analyst",
    version="0.2.0",
    description="AI-powered data analytics API",
    lifespan=lifespan,
)

app.add_middleware(LocalRequestGuard)
app.middleware("http")(local_security_middleware)
register_error_handlers(app)

app.include_router(api_router, prefix="/api/v1")
