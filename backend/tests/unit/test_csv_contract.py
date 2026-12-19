from pathlib import Path

import pytest

from app.etl.csv_contract import (
    CsvValidationError,
    validate_canonical_csv,
    validate_rfc4180_quotes,
)

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "csv"


def test_canonical_messy_fixture_validates_logical_row_count():
    data = (FIXTURES_DIR / "canonical_messy.csv").read_bytes()
    meta = validate_canonical_csv(data)
    assert meta.columns == (
        "ID",
        "CustomerName",
        "Amount",
        "RawDate",
        "AltDate",
        "Flag",
        "Note",
    )
    # Row 2 contains an embedded newline inside quotes -> still 4 logical rows.
    assert meta.row_count == 4


def test_bom_and_mixed_line_endings_fixture():
    raw = (FIXTURES_DIR / "bom_mixed_endings.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    meta = validate_canonical_csv(raw)
    assert meta.columns == ("id", "city", "note")
    assert meta.row_count == 2


def test_max_rows_excludes_header_row():
    data = b"a,b\n1,2\n3,4\n"
    meta = validate_canonical_csv(data, max_rows=2)
    assert meta.row_count == 2

    with pytest.raises(CsvValidationError):
        validate_canonical_csv(data, max_rows=1)


def test_single_column_quoted_empty_value_is_valid_row():
    meta = validate_canonical_csv(b'a\n""\n')
    assert meta.columns == ("a",)
    assert meta.row_count == 1


@pytest.mark.parametrize(
    "bad_bytes",
    [
        b"",
        b"\xef\xbb\xbf",
        b"a,b\n1,2\x00\n",
        b"a,b\n\xff\xfe,2\n",
        b"a,b\n",  # header only
        b"\na,b\n1,2\n",  # leading blank line
        b"a,b\n1,2\n\n3,4\n",  # interior blank line
        b"a,b\n1,2\n\n",  # trailing blank line
        b"a,b\n1\n",  # short row
        b"a,b\n1,2,3\n",  # long row
        b'a,b\nx"y,z\n',  # quote inside unquoted field
        b'a,b\nx,y"z\n',  # quote inside second unquoted field
        b'a,b\n"a"b,c\n',  # trailing char after closing quote
        b'a,b\n"unclosed,c\n',  # unclosed quote
        b"a, \n1,2\n",  # whitespace-only header
        b",b\n1,2\n",  # empty header
        b"ID,id\n1,2\n",  # case-insensitive duplicate header
        b"_ROW_ID,b\n1,2\n",  # reserved _row_id header
        b"a,a\n1,2\n",  # exact duplicate header
    ],
)
def test_invalid_csv_variants_rejected(bad_bytes: bytes):
    with pytest.raises(CsvValidationError):
        validate_canonical_csv(bad_bytes)


def test_header_column_limit_enforced():
    cols = ",".join(f"c{i}" for i in range(4))
    data = f"{cols}\n1,2,3,4\n".encode()
    assert validate_canonical_csv(data, max_columns=4).columns == (
        "c0",
        "c1",
        "c2",
        "c3",
    )
    with pytest.raises(CsvValidationError):
        validate_canonical_csv(data, max_columns=3)


def test_header_length_limit_enforced():
    long_name = "c" * 129
    with pytest.raises(CsvValidationError):
        validate_canonical_csv(f"{long_name}\n1\n".encode())


def test_validate_rfc4180_quotes_allows_doubled_quotes():
    validate_rfc4180_quotes('a,b\n"he said ""hi""",ok\n')
