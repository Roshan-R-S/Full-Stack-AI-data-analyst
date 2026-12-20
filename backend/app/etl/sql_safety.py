from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Literal
from uuid import UUID

HEX32_PATTERN = re.compile(r"^[a-f0-9]{32}$")
DUCKDB_TABLE_REF_PATTERN = re.compile(
    r"^(?:raw\.ds_[a-f0-9]{32}|processed\.(?:ds|_tmp)_[a-f0-9]{32})$"
)
DELETING_FILE_PATTERN = re.compile(r"^\.([a-f0-9-]{36})\.([a-f0-9]{32})\.deleting$")


class UnsafeIdentifierError(ValueError):
    """Raised when a SQL identifier or cleanup target fails safety checks."""


def quote_identifier(name: str) -> str:
    """Safely double-quote a SQL identifier, escaping embedded double quotes."""
    if not name:
        raise UnsafeIdentifierError("SQL identifier cannot be empty.")
    if "\x00" in name:
        raise UnsafeIdentifierError("SQL identifier cannot contain NUL bytes.")
    return '"' + name.replace('"', '""') + '"'


def _normalize_hex32(entity_id: str) -> str:
    if HEX32_PATTERN.fullmatch(entity_id):
        return entity_id
    try:
        parsed = UUID(entity_id)
    except ValueError as exc:
        raise UnsafeIdentifierError(
            "Table entity identifier must be a valid UUID or 32-hex string."
        ) from exc
    if str(parsed) != entity_id:
        raise UnsafeIdentifierError(
            "Table entity identifier must use canonical lowercase UUID format."
        )
    return parsed.hex


def generate_table_name(
    schema: Literal["raw", "processed"],
    prefix: Literal["ds", "_tmp"],
    entity_id: str,
) -> str:
    """Generate a validated internal DuckDB table reference."""
    if schema == "raw" and prefix != "ds":
        raise UnsafeIdentifierError("Raw schema only allows 'ds' tables.")
    hex_id = _normalize_hex32(entity_id)
    table_ref = f"{schema}.{prefix}_{hex_id}"
    return validate_table_ref(table_ref)


def validate_table_ref(table_ref: str) -> str:
    """Validate that a DuckDB table ref matches strict internal naming rules."""
    if not DUCKDB_TABLE_REF_PATTERN.fullmatch(table_ref):
        raise UnsafeIdentifierError(
            f"Refusing unsafe DuckDB table reference: {table_ref!r}"
        )
    return table_ref


def quote_table_ref(table_ref: str) -> str:
    """Validate and return a quoted schema.table SQL identifier."""
    validated = validate_table_ref(table_ref)
    schema, table = validated.split(".", 1)
    return f"{quote_identifier(schema)}.{quote_identifier(table)}"


def is_canonical_uuid_str(value: str) -> bool:
    try:
        parsed = UUID(value)
    except ValueError:
        return False
    return str(parsed) == value


def validate_csv_cleanup_ref(target_ref: str, upload_dir: Path) -> Path:
    """Validate a pending_cleanups CSV target_ref against UPLOAD_DIR."""
    if (
        not target_ref
        or "\x00" in target_ref
        or "/" in target_ref
        or "\\" in target_ref
        or ".." in target_ref
    ):
        raise UnsafeIdentifierError("Unsafe CSV cleanup target reference.")

    if target_ref.endswith(".csv"):
        stem = target_ref[:-4]
        if not is_canonical_uuid_str(stem):
            raise UnsafeIdentifierError(
                "CSV cleanup target must be a canonical lowercase UUID.csv."
            )
    else:
        match = DELETING_FILE_PATTERN.fullmatch(target_ref)
        if not match or not is_canonical_uuid_str(match.group(1)):
            raise UnsafeIdentifierError(
                "Staged CSV cleanup target must match canonical .<uuid>.<hex32>.deleting."
            )

    root = upload_dir.resolve()
    candidate = root / target_ref
    if candidate.is_symlink():
        raise UnsafeIdentifierError("Refusing to follow symlink during cleanup.")

    resolved = candidate.resolve(strict=False)
    if resolved.parent != root:
        raise UnsafeIdentifierError("CSV cleanup path escapes upload directory.")

    return resolved


def sql_string_literal(value: str) -> str:
    """Escape a trusted constant string literal for DuckDB DDL options."""
    if "\x00" in value:
        raise UnsafeIdentifierError("SQL literal cannot contain NUL bytes.")
    return "'" + value.replace("'", "''") + "'"


def build_duckdb_columns_literal(headers: Sequence[str]) -> str:
    """Build explicit DuckDB read_csv columns={'col': 'VARCHAR', ...} literal."""
    entries = [f"{sql_string_literal(col)}: 'VARCHAR'" for col in headers]
    return "{" + ", ".join(entries) + "}"
