import pytest

from app.etl.duckdb_store import DuckDBStore, set_duckdb_store


@pytest.fixture(autouse=True)
def _isolated_duckdb_store(tmp_path):
    """Ensure tests never touch the live data/analytics.duckdb file."""
    store = DuckDBStore(
        db_path=tmp_path / "test_analytics.duckdb",
        temp_dir=tmp_path / "test_duckdb_tmp",
    )
    set_duckdb_store(store)
    try:
        yield store
    finally:
        store.shutdown(grace_seconds=2.0)
        set_duckdb_store(None)
