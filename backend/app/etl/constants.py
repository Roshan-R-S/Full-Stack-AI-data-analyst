from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime, timedelta, timezone

MAX_PIPELINE_STEPS = 25
MAX_COLUMN_NAME_LENGTH = 128
MAX_IN_FILTER_ITEMS = 20
RESERVED_ROW_ID_COLUMN = "_row_id"

INT64_MIN = -(2**63)
INT64_MAX = 2**63 - 1

# Exact shared whitespace definition for trim_strings and cast parsing.
# Deliberately excludes zero-width non-space chars (\u200b, interior \ufeff).
WHITESPACE_CHARS = (
    "\u0020\t\n\r\v\f"
    "\u00a0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)
WHITESPACE_CLASS = f"[{re.escape(WHITESPACE_CHARS)}]"
WHITESPACE_ONLY_PATTERN = re.compile(f"^{WHITESPACE_CLASS}+$")
WHITESPACE_TRIM_PATTERN = re.compile(
    f"^{WHITESPACE_CLASS}+|{WHITESPACE_CLASS}+$"
)

# Explicit ASCII digit ([0-9]) and shared whitespace patterns (never \d or \s).
INT_STRING_PATTERN = re.compile(
    f"^{WHITESPACE_CLASS}*[+-]?[0-9]+{WHITESPACE_CLASS}*$"
)
FLOAT_STRING_PATTERN = re.compile(
    f"^{WHITESPACE_CLASS}*"
    r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
    f"{WHITESPACE_CLASS}*$"
)
DATE_ISO_PATTERN = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})$")
TIMESTAMP_ISO_PATTERN = re.compile(
    r"^([0-9]{4})-([0-9]{2})-([0-9]{2})"
    r"[T ]"
    r"([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(?:\.([0-9]{1,6}))?"
    r"(Z|([+-])([0-9]{2}):([0-9]{2}))?$"
)

BOOL_TRUE_LITERALS = frozenset({"true", "1", "yes"})
BOOL_FALSE_LITERALS = frozenset({"false", "0", "no"})

LOGICAL_TYPES = ("string", "int", "float", "bool", "date", "timestamp")

ALLOWED_CAST_SOURCES: dict[str, frozenset[str]] = {
    "string": frozenset(LOGICAL_TYPES),
    "int": frozenset({"string", "int", "float", "bool"}),
    "float": frozenset({"string", "int", "float", "bool"}),
    "bool": frozenset({"string", "int", "float", "bool"}),
    "date": frozenset({"string", "date", "timestamp"}),
    "timestamp": frozenset({"string", "timestamp", "date"}),
}

STORAGE_STATUS_VALUES = (
    "ok",
    "missing_table",
    "missing_csv",
    "unexpected_csv",
    "invalid_table_ref",
    "invalid_storage_state",
)

PIPELINE_RUN_STATUSES = (
    "pending",
    "staging",
    "validated",
    "promoting",
    "succeeded",
    "failed",
)

VALID_RUN_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"staging", "failed"}),
    "staging": frozenset({"validated", "failed"}),
    "validated": frozenset({"promoting", "failed"}),
    "promoting": frozenset({"succeeded", "failed"}),
    "succeeded": frozenset(),
    "failed": frozenset(),
}

_FLOAT_EXP_PATTERN = re.compile(r"^(.+)[eE]([+-]?)([0-9]+)$")


def trim_whitespace(value: str) -> str:
    """Strip exact shared WHITESPACE_CHARS from both ends of a string."""
    return WHITESPACE_TRIM_PATTERN.sub("", value)


def is_whitespace_only(value: str) -> bool:
    """Return True if value is non-empty and contains only WHITESPACE_CHARS."""
    return bool(WHITESPACE_ONLY_PATTERN.fullmatch(value))


def is_valid_column_name(name: str) -> bool:
    if not name or is_whitespace_only(name):
        return False
    if len(name) > MAX_COLUMN_NAME_LENGTH:
        return False
    return name.casefold() != RESERVED_ROW_ID_COLUMN.casefold()


def normalize_float_str(value: float) -> str:
    """Canonical %.15g display representation (not guaranteed bit-exact round-trip).

    Normalizes -0.0 to "0" and standardizes exponent notation to e[+-]NN
    (minimum two exponent digits).
    """
    if not math.isfinite(value):
        raise ValueError("Cannot format non-finite float value.")
    if value == 0.0:
        return "0"

    formatted = f"{value:.15g}"
    match = _FLOAT_EXP_PATTERN.fullmatch(formatted)
    if match:
        mantissa, sign, exp_digits = match.groups()
        sign = sign or "+"
        formatted = f"{mantissa}e{sign}{int(exp_digits):02d}"
    return formatted


def parse_iso_date_literal(raw: str) -> date:
    """Parse strict ISO-8601 YYYY-MM-DD (trimmed via WHITESPACE_CHARS)."""
    cleaned = trim_whitespace(raw)
    match = DATE_ISO_PATTERN.fullmatch(cleaned)
    if not match:
        raise ValueError("Date must match strict ISO-8601 YYYY-MM-DD.")
    year, month, day = (int(part) for part in match.groups())
    return date(year, month, day)


def parse_iso_timestamp_literal(raw: str) -> datetime:
    """Parse strict ISO-8601 timestamp into UTC-naive microsecond datetime.

    Naive timestamps are interpreted as UTC. Offsets must be Z or [+-]HH:MM
    with HH in 00..23 and MM in 00..59. Fractional seconds accept 1-6 digits.
    """
    cleaned = trim_whitespace(raw)
    match = TIMESTAMP_ISO_PATTERN.fullmatch(cleaned)
    if not match:
        raise ValueError(
            "Timestamp must match strict ISO-8601 "
            "YYYY-MM-DD[T ]HH:MM:SS[.f{1,6}][Z|±HH:MM]."
        )

    (
        year_s,
        month_s,
        day_s,
        hour_s,
        minute_s,
        second_s,
        frac_s,
        tz_full,
        tz_sign,
        tz_hour_s,
        tz_min_s,
    ) = match.groups()

    microsecond = int(frac_s.ljust(6, "0")) if frac_s else 0
    dt = datetime(
        int(year_s),
        int(month_s),
        int(day_s),
        int(hour_s),
        int(minute_s),
        int(second_s),
        microsecond,
    )

    if tz_full is None or tz_full == "Z":
        return dt

    offset_hours = int(tz_hour_s)
    offset_minutes = int(tz_min_s)
    if offset_hours > 23 or offset_minutes > 59:
        raise ValueError("Timestamp timezone offset is out of range.")

    delta = timedelta(hours=offset_hours, minutes=offset_minutes)
    if tz_sign == "-":
        delta = -delta

    aware = dt.replace(tzinfo=timezone(delta))
    return aware.astimezone(UTC).replace(tzinfo=None)
