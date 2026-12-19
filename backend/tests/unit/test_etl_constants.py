from datetime import date, datetime

import pytest

from app.etl.constants import (
    INT64_MAX,
    INT64_MIN,
    VALID_RUN_TRANSITIONS,
    is_valid_column_name,
    is_whitespace_only,
    normalize_float_str,
    parse_iso_date_literal,
    parse_iso_timestamp_literal,
    trim_whitespace,
)


def test_trim_whitespace_exact_unicode_set():
    raw = "\u0020\t\n\r\v\f\u00a0\u1680\u2003\u202f\u3000hello\u200a\u205f"
    assert trim_whitespace(raw) == "hello"
    # Zero-width non-space chars must NOT be trimmed.
    assert trim_whitespace("\u200bhello\u200b") == "\u200bhello\u200b"
    assert trim_whitespace("\ufeffhello\ufeff") == "\ufeffhello\ufeff"


def test_is_whitespace_only():
    assert is_whitespace_only("   \t\u00a0\u3000") is True
    assert is_whitespace_only("") is False
    assert is_whitespace_only("\u200b") is False
    assert is_whitespace_only(" a ") is False


def test_is_valid_column_name():
    assert is_valid_column_name("CustomerID") is True
    assert is_valid_column_name("  padded  ") is True
    assert is_valid_column_name("") is False
    assert is_valid_column_name("   \u00a0") is False
    assert is_valid_column_name("_row_id") is False
    assert is_valid_column_name("_ROW_ID") is False
    assert is_valid_column_name("a" * 128) is True
    assert is_valid_column_name("a" * 129) is False


def test_normalize_float_str():
    assert normalize_float_str(-0.0) == "0"
    assert normalize_float_str(0.0) == "0"
    assert normalize_float_str(42.0) == "42"
    assert normalize_float_str(12.5) == "12.5"
    assert normalize_float_str(1e-5) == "1e-05"
    assert normalize_float_str(1e-4) == "0.0001"
    assert normalize_float_str(1e10) == "10000000000"
    assert normalize_float_str(1e16) == "1e+16"
    with pytest.raises(ValueError):
        normalize_float_str(float("nan"))
    with pytest.raises(ValueError):
        normalize_float_str(float("inf"))


def test_parse_iso_date_literal():
    assert parse_iso_date_literal("2024-02-29") == date(2024, 2, 29)
    assert parse_iso_date_literal("  \u00a02026-01-02\t") == date(2026, 1, 2)

    for bad in ("2026-02-29", "01/02/2026", "2026-1-2", "2026-01-02T00:00:00"):
        with pytest.raises(ValueError):
            parse_iso_date_literal(bad)


def test_parse_iso_timestamp_literal():
    assert parse_iso_timestamp_literal("2026-01-02T10:30:00") == datetime(
        2026, 1, 2, 10, 30, 0
    )
    assert parse_iso_timestamp_literal("2026-01-02 10:30:00.5") == datetime(
        2026, 1, 2, 10, 30, 0, 500000
    )
    assert parse_iso_timestamp_literal("2026-01-02T10:30:00.123456Z") == datetime(
        2026, 1, 2, 10, 30, 0, 123456
    )
    assert parse_iso_timestamp_literal("2026-01-02T16:00:00+05:30") == datetime(
        2026, 1, 2, 10, 30, 0
    )
    assert parse_iso_timestamp_literal("2026-01-02T05:30:00-05:00") == datetime(
        2026, 1, 2, 10, 30, 0
    )

    for bad in (
        "2026-02-29T10:00:00Z",
        "01/02/2026 10:00",
        "2026-01-02T10:00:00+24:00",
        "2026-01-02T10:00:00+25:00",
        "2026-01-02T10:00:00+05:60",
        "2026-01-02T10:00:00.1234567Z",
    ):
        with pytest.raises(ValueError):
            parse_iso_timestamp_literal(bad)


def test_run_transitions_and_int64_bounds():
    assert INT64_MIN == -9223372036854775808
    assert INT64_MAX == 9223372036854775807
    assert VALID_RUN_TRANSITIONS["succeeded"] == frozenset()
    assert VALID_RUN_TRANSITIONS["failed"] == frozenset()
    assert "failed" in VALID_RUN_TRANSITIONS["pending"]
    assert "staging" in VALID_RUN_TRANSITIONS["pending"]
    assert "validated" in VALID_RUN_TRANSITIONS["staging"]
    assert "promoting" in VALID_RUN_TRANSITIONS["validated"]
    assert "succeeded" in VALID_RUN_TRANSITIONS["promoting"]
