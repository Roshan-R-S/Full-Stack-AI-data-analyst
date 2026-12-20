from __future__ import annotations

import logging
import shutil
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

import duckdb

from app.core.config import (
    DUCKDB_FILE,
    DUCKDB_LOCK_TIMEOUT_SEC,
    DUCKDB_MEMORY_LIMIT,
    DUCKDB_TEMP_DIR,
    DUCKDB_THREADS,
    SHUTDOWN_GRACE_SEC,
)
from app.etl.sql_safety import quote_identifier, quote_table_ref, sql_string_literal

logger = logging.getLogger(__name__)


class StorageBusyError(RuntimeError):
    """Raised when DUCKDB_RW_LOCK cannot be acquired within the timeout."""


class StorageShuttingDownError(RuntimeError):
    """Raised when operations arrive after server shutdown begins."""


class WriterPreferringRWLock:
    """Thread-safe writer-preferring reader-writer lock with bounded timeouts.

    - Multiple readers may hold the shared lock concurrently when no writer
      is active or waiting.
    - Once a writer begins waiting, new readers block behind it so a steady
      stream of readers cannot starve deletes or pipeline writes.
    """

    def __init__(self) -> None:
        self._cond = threading.Condition(threading.Lock())
        self._readers = 0
        self._writer_active = False
        self._writers_waiting = 0

    def acquire_read(self, timeout: float = DUCKDB_LOCK_TIMEOUT_SEC) -> None:
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._writer_active or self._writers_waiting > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise StorageBusyError(
                        "Another DuckDB operation is in progress. Please retry."
                    )
                self._cond.wait(timeout=remaining)
            self._readers += 1

    def release_read(self) -> None:
        with self._cond:
            if self._readers <= 0:
                raise RuntimeError("release_read called with no active readers.")
            self._readers -= 1
            if self._readers == 0:
                self._cond.notify_all()

    def acquire_write(self, timeout: float = DUCKDB_LOCK_TIMEOUT_SEC) -> None:
        deadline = time.monotonic() + timeout
        with self._cond:
            self._writers_waiting += 1
            try:
                while self._writer_active or self._readers > 0:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise StorageBusyError(
                            "Another DuckDB operation is in progress. Please retry."
                        )
                    self._cond.wait(timeout=remaining)
                self._writer_active = True
            finally:
                self._writers_waiting -= 1

    def release_write(self) -> None:
        with self._cond:
            if not self._writer_active:
                raise RuntimeError("release_write called with no active writer.")
            self._writer_active = False
            self._cond.notify_all()

    @contextmanager
    def read_lock(self, timeout: float = DUCKDB_LOCK_TIMEOUT_SEC) -> Iterator[None]:
        self.acquire_read(timeout=timeout)
        try:
            yield
        finally:
            self.release_read()

    @contextmanager
    def write_lock(self, timeout: float = DUCKDB_LOCK_TIMEOUT_SEC) -> Iterator[None]:
        self.acquire_write(timeout=timeout)
        try:
            yield
        finally:
            self.release_write()


class DuckDBStore:
    """Single-process managed DuckDB analytical store with writer-preferring RWLock."""

    def __init__(
        self,
        db_path: Path = DUCKDB_FILE,
        temp_dir: Path = DUCKDB_TEMP_DIR,
        *,
        memory_limit: str = DUCKDB_MEMORY_LIMIT,
        threads: int = DUCKDB_THREADS,
    ) -> None:
        self.db_path = db_path
        self.temp_dir = temp_dir
        self.memory_limit = memory_limit
        self.threads = threads
        self.rw_lock = WriterPreferringRWLock()
        self._conn: duckdb.DuckDBPyConnection | None = None
        self._conn_lock = threading.Lock()
        self._shutdown_event = threading.Event()
        self._active_writer_done = threading.Event()
        self._active_writer_done.set()

    @property
    def is_shutting_down(self) -> bool:
        return self._shutdown_event.is_set()

    @property
    def is_open(self) -> bool:
        with self._conn_lock:
            return self._conn is not None

    def open(self) -> duckdb.DuckDBPyConnection:
        """Open DuckDB, configure limits, and ensure raw/processed schemas exist.

        Fails fast with a clear RuntimeError if another OS process holds the lock.
        """
        with self._conn_lock:
            if self._conn is not None:
                return self._conn

            self._shutdown_event.clear()
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            if self.temp_dir.exists():
                shutil.rmtree(self.temp_dir, ignore_errors=True)
            self.temp_dir.mkdir(parents=True, exist_ok=True)

            try:
                conn = duckdb.connect(str(self.db_path))
            except duckdb.IOException as exc:
                raise RuntimeError(
                    f"Could not acquire DuckDB lock for {self.db_path}. "
                    "Ensure only a single Uvicorn worker (--workers 1) and no "
                    "external DuckDB process is accessing the file."
                ) from exc

            try:
                conn.execute(
                    f"SET memory_limit = {sql_string_literal(self.memory_limit)}"
                )
                conn.execute(f"SET threads = {int(self.threads)}")
                conn.execute(
                    f"SET temp_directory = {sql_string_literal(self.temp_dir.as_posix())}"
                )
                conn.execute("CREATE SCHEMA IF NOT EXISTS raw")
                conn.execute("CREATE SCHEMA IF NOT EXISTS processed")
            except Exception:
                conn.close()
                raise

            self._conn = conn
            return conn

    def _ensure_open(self) -> duckdb.DuckDBPyConnection:
        if self._shutdown_event.is_set():
            raise StorageShuttingDownError("DuckDB store is shutting down.")
        with self._conn_lock:
            if self._conn is not None:
                return self._conn
        return self.open()

    @contextmanager
    def read_session(
        self, timeout: float = DUCKDB_LOCK_TIMEOUT_SEC
    ) -> Iterator[duckdb.DuckDBPyConnection]:
        """Acquire shared read lock and yield an isolated cursor."""
        if self._shutdown_event.is_set():
            raise StorageShuttingDownError("DuckDB store is shutting down.")
        with self.rw_lock.read_lock(timeout=timeout):
            if self._shutdown_event.is_set():
                raise StorageShuttingDownError("DuckDB store is shutting down.")
            conn = self._ensure_open()
            cursor = conn.cursor()
            try:
                yield cursor
            finally:
                cursor.close()

    @contextmanager
    def write_session(
        self,
        timeout: float = DUCKDB_LOCK_TIMEOUT_SEC,
        *,
        allow_during_startup: bool = False,
    ) -> Iterator[duckdb.DuckDBPyConnection]:
        """Acquire exclusive write lock and yield the managed connection."""
        if not allow_during_startup and self._shutdown_event.is_set():
            raise StorageShuttingDownError("DuckDB store is shutting down.")
        with self.rw_lock.write_lock(timeout=timeout):
            if not allow_during_startup and self._shutdown_event.is_set():
                raise StorageShuttingDownError("DuckDB store is shutting down.")
            self._active_writer_done.clear()
            try:
                yield self._ensure_open()
            finally:
                self._active_writer_done.set()

    def interrupt_active_query(self) -> None:
        with self._conn_lock:
            if self._conn is not None:
                try:
                    self._conn.interrupt()
                except Exception:
                    logger.debug("DuckDB interrupt ignored.", exc_info=True)

    def shutdown(self, grace_seconds: float = SHUTDOWN_GRACE_SEC) -> bool:
        """Gracefully shut down DuckDB without closing underneath a live thread.

        Returns True if closed cleanly, False if left open because an active
        writer (e.g., cooperative Pandas op) did not exit within `grace_seconds`.
        """
        self._shutdown_event.set()
        self.interrupt_active_query()

        finished = self._active_writer_done.wait(timeout=grace_seconds)
        if not finished:
            logger.warning(
                "DuckDB shutdown grace period (%ss) elapsed while an active "
                "writer thread is still running; leaving handle open for OS "
                "process teardown.",
                grace_seconds,
            )
            return False

        with self._conn_lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None
        return True

    def open_memory_preview_conn(self) -> duckdb.DuckDBPyConnection:
        """Create an isolated in-memory DuckDB connection for zero-write previews."""
        conn = duckdb.connect(":memory:")
        conn.execute(f"SET memory_limit = {sql_string_literal(self.memory_limit)}")
        conn.execute(f"SET threads = {int(self.threads)}")
        conn.execute("CREATE SCHEMA raw")
        conn.execute("CREATE SCHEMA processed")
        return conn

    @staticmethod
    def table_exists(
        conn: duckdb.DuckDBPyConnection,
        table_ref: str,
    ) -> bool:
        schema_name, table_name = table_ref.split(".", 1)
        row = conn.execute(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema = ? AND table_name = ?",
            [schema_name, table_name],
        ).fetchone()
        return bool(row and row[0] > 0)

    @staticmethod
    def list_schema_tables(
        conn: duckdb.DuckDBPyConnection,
        schema_name: Literal["raw", "processed"],
    ) -> list[str]:
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = ? ORDER BY table_name",
            [schema_name],
        ).fetchall()
        return [f"{schema_name}.{row[0]}" for row in rows]

    @staticmethod
    def promote_table(
        conn: duckdb.DuckDBPyConnection,
        staging_ref: str,
        output_ref: str,
    ) -> None:
        """Promote staged table to permanent processed table name."""
        quoted_staging = quote_table_ref(staging_ref)
        quoted_output = quote_table_ref(output_ref)
        out_schema, out_name = output_ref.split(".", 1)
        stg_schema, _ = staging_ref.split(".", 1)
        if stg_schema != out_schema:
            raise ValueError("Cannot promote table across DuckDB schemas.")
        conn.execute(f"DROP TABLE IF EXISTS {quoted_output}")
        conn.execute(
            f"ALTER TABLE {quoted_staging} RENAME TO {quote_identifier(out_name)}"
        )

    @staticmethod
    def drop_table(
        conn: duckdb.DuckDBPyConnection,
        table_ref: str,
    ) -> None:
        quoted = quote_table_ref(table_ref)
        conn.execute(f"DROP TABLE IF EXISTS {quoted}")


_default_store: DuckDBStore | None = None
_default_store_lock = threading.Lock()


def get_duckdb_store() -> DuckDBStore:
    global _default_store
    with _default_store_lock:
        if _default_store is None:
            _default_store = DuckDBStore()
        return _default_store


def set_duckdb_store(store: DuckDBStore | None) -> None:
    global _default_store
    with _default_store_lock:
        _default_store = store
