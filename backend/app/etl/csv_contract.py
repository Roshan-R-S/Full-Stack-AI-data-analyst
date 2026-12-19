from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.config import MAX_COLUMNS, MAX_ROWS
from app.etl.constants import (
    MAX_COLUMN_NAME_LENGTH,
    RESERVED_ROW_ID_COLUMN,
    is_valid_column_name,
)


class CsvValidationError(ValueError):
    """Raised when CSV bytes violate the canonical pipeline CSV contract."""


@dataclass(frozen=True)
class ValidatedCsvMeta:
    columns: tuple[str, ...]
    row_count: int


def validate_rfc4180_quotes(text: str) -> None:
    """Strict character-state quote scanner run before csv.reader.

    Python's csv.reader(strict=True) permits quotes inside unquoted fields
    (e.g., x"y,z). This pre-pass enforces strict RFC-4180 quote placement.
    """
    in_quotes = False
    at_field_start = True
    after_closing_quote = False
    length = len(text)
    idx = 0

    while idx < length:
        ch = text[idx]

        if in_quotes:
            if ch == '"':
                if idx + 1 < length and text[idx + 1] == '"':
                    idx += 2
                    continue
                in_quotes = False
                after_closing_quote = True
            idx += 1
            continue

        if after_closing_quote:
            if ch == ",":
                after_closing_quote = False
                at_field_start = True
            elif ch == "\r":
                after_closing_quote = False
                at_field_start = True
                if idx + 1 < length and text[idx + 1] == "\n":
                    idx += 1
            elif ch == "\n":
                after_closing_quote = False
                at_field_start = True
            else:
                raise CsvValidationError(
                    "Invalid character after closing quote in CSV field."
                )
            idx += 1
            continue

        if ch == '"':
            if not at_field_start:
                raise CsvValidationError(
                    "Unexpected quote inside unquoted CSV field."
                )
            in_quotes = True
            at_field_start = False
        elif ch == ",":
            at_field_start = True
        elif ch == "\r":
            at_field_start = True
            if idx + 1 < length and text[idx + 1] == "\n":
                idx += 1
        elif ch == "\n":
            at_field_start = True
        else:
            at_field_start = False

        idx += 1

    if in_quotes:
        raise CsvValidationError("Unclosed quoted field in CSV.")


def validate_header_names(
    headers: Sequence[str],
    *,
    max_columns: int = MAX_COLUMNS,
) -> tuple[str, ...]:
    if not headers:
        raise CsvValidationError("CSV header row is empty.")

    if len(headers) > max_columns:
        raise CsvValidationError(
            f"CSV exceeds the {max_columns} column limit."
        )

    seen_lower: set[str] = set()
    validated: list[str] = []

    for name in headers:
        if not is_valid_column_name(name):
            if name.casefold() == RESERVED_ROW_ID_COLUMN.casefold():
                raise CsvValidationError(
                    "CSV column name '_row_id' is reserved."
                )
            raise CsvValidationError(
                "CSV header names must be non-empty, non-whitespace-only, "
                f"and at most {MAX_COLUMN_NAME_LENGTH} characters."
            )

        lowered = name.casefold()
        if lowered in seen_lower:
            raise CsvValidationError(
                "CSV contains duplicate column names "
                "(case-insensitive check)."
            )
        seen_lower.add(lowered)
        validated.append(name)

    return tuple(validated)


def validate_canonical_csv(
    file_bytes: bytes,
    *,
    max_rows: int = MAX_ROWS,
    max_columns: int = MAX_COLUMNS,
) -> ValidatedCsvMeta:
    """Validate raw CSV bytes against the canonical v0.2.0 pipeline contract.

    Does not construct a DataFrame or touch DuckDB/SQLite.
    """
    if not file_bytes:
        raise CsvValidationError("CSV file is empty.")

    if b"\x00" in file_bytes:
        raise CsvValidationError("Binary or NUL-byte CSV content is not allowed.")

    try:
        with io.TextIOWrapper(
            io.BytesIO(file_bytes),
            encoding="utf-8-sig",
            newline="",
        ) as stream:
            text = stream.read()
    except UnicodeDecodeError as exc:
        raise CsvValidationError(
            "CSV must be valid UTF-8 (optional BOM allowed)."
        ) from exc

    if not text:
        raise CsvValidationError("CSV file is empty.")

    validate_rfc4180_quotes(text)

    reader = csv.reader(
        io.StringIO(text, newline=""),
        delimiter=",",
        quotechar='"',
        doublequote=True,
        escapechar=None,
        strict=True,
    )

    try:
        header = next(reader, None)
    except csv.Error as exc:
        raise CsvValidationError(
            "Unable to parse CSV header."
        ) from exc

    if header is None or len(header) == 0:
        raise CsvValidationError("CSV must contain a header row.")

    columns = validate_header_names(header, max_columns=max_columns)
    expected_width = len(columns)
    data_rows = 0

    try:
        for row in reader:
            if not row:
                raise CsvValidationError(
                    "CSV contains a blank physical line."
                )
            if len(row) != expected_width:
                raise CsvValidationError(
                    "CSV row has inconsistent field count."
                )
            data_rows += 1
            if data_rows > max_rows:
                raise CsvValidationError(
                    f"CSV exceeds the {max_rows:,} data-row limit."
                )
    except csv.Error as exc:
        raise CsvValidationError(
            "Malformed CSV quoting or record syntax."
        ) from exc

    if data_rows == 0:
        raise CsvValidationError("CSV must contain at least one data row.")

    return ValidatedCsvMeta(columns=columns, row_count=data_rows)
