from pathlib import Path

import duckdb
import pandas as pd
import pytest

from app.etl.arrow_io import (
    duckdb_table_to_pandas,
    pandas_to_arrow_table,
    write_arrow_table_to_duckdb,
)
from app.etl.duckdb_runner import (
    execute_steps_duckdb,
    load_canonical_csv_duckdb,
)
from app.etl.pandas_runner import (
    execute_steps_pandas,
    load_canonical_csv_pandas,
)
from app.etl.quality import PipelineExecutionError
from app.etl.schemas import (
    CastTypeStep,
    DeduplicateStep,
    DropColumnsStep,
    DropNullsStep,
    FillNullsStep,
    FilterRowsStep,
    RenameColumnsStep,
    StrictFilterSpec,
    TrimStringsStep,
)
from app.etl.sql_safety import (
    UnsafeIdentifierError,
    generate_table_name,
    quote_identifier,
    validate_csv_cleanup_ref,
    validate_table_ref,
)

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "csv"


@pytest.fixture
def duck_conn():
    conn = duckdb.connect(":memory:")
    conn.execute("CREATE SCHEMA raw")
    conn.execute("CREATE SCHEMA processed")
    yield conn
    conn.close()


def _assert_frames_equal(
    df_pandas: pd.DataFrame,
    schema_pandas: dict,
    df_duck: pd.DataFrame,
    schema_duck: dict,
) -> None:
    assert schema_pandas == schema_duck
    assert list(df_pandas.columns) == list(df_duck.columns)
    assert len(df_pandas) == len(df_duck)

    for col in df_pandas.columns:
        left_vals = df_pandas[col].tolist()
        right_vals = df_duck[col].tolist()
        for row_idx, (lv, rv) in enumerate(zip(left_vals, right_vals, strict=True)):
            l_na = lv is None or (not isinstance(lv, str) and pd.isna(lv))
            r_na = rv is None or (not isinstance(rv, str) and pd.isna(rv))
            assert l_na == r_na, f"Null mismatch at col={col!r} row={row_idx}: {lv!r} vs {rv!r}"
            if l_na:
                continue
            if schema_pandas.get(col) == "float":
                assert float(lv) == pytest.approx(float(rv), rel=1e-12, abs=1e-15), (
                    f"Float mismatch col={col!r} row={row_idx}: {lv!r} vs {rv!r}"
                )
            else:
                assert lv == rv, f"Value mismatch col={col!r} row={row_idx}: {lv!r} vs {rv!r}"


def _run_both(duck_conn, csv_bytes: bytes, tmp_path: Path, steps, *, allow_empty: bool = False):
    csv_path = tmp_path / "parity.csv"
    csv_path.write_bytes(csv_bytes)

    raw_ref = "raw.ds_" + "0" * 32
    stg_ref = "processed._tmp_" + "1" * 32

    df_p_in, schema_p_in = load_canonical_csv_pandas(csv_bytes)
    _, schema_d_in = load_canonical_csv_duckdb(duck_conn, csv_path, raw_ref)
    assert schema_p_in == schema_d_in

    df_p_out, schema_p_out, rep_p = execute_steps_pandas(
        df_p_in, schema_p_in, steps, allow_empty=allow_empty
    )
    schema_d_out, rep_d = execute_steps_duckdb(
        duck_conn, raw_ref, schema_d_in, steps, stg_ref, allow_empty=allow_empty
    )
    df_d_out, arrow_schema = duckdb_table_to_pandas(
        duck_conn, stg_ref, list(schema_d_out.keys()), include_row_id=True
    )

    assert arrow_schema == schema_d_out
    assert rep_p == rep_d
    _assert_frames_equal(df_p_out, schema_p_out, df_d_out, schema_d_out)
    return df_p_out, df_d_out, schema_p_out, rep_p, stg_ref


def test_csv_load_parity_and_row_id_order_on_fixtures(duck_conn, tmp_path):
    for name in ("canonical_messy.csv", "bom_mixed_endings.csv"):
        raw = (FIXTURES_DIR / name).read_bytes()
        df_p, df_d, _, _, _ = _run_both(duck_conn, raw, tmp_path, [])
        assert df_p["_row_id"].tolist() == list(range(len(df_p)))
        assert df_d["_row_id"].tolist() == list(range(len(df_d)))
        assert str(df_p[df_p.columns[1]].dtype) == "string"
        assert str(df_d[df_d.columns[1]].dtype) == "string"

    # Specifically verify leading zeros and whitespace-only vs NULL on canonical_messy.csv
    messy = (FIXTURES_DIR / "canonical_messy.csv").read_bytes()
    df_p, df_d, _, _, _ = _run_both(duck_conn, messy, tmp_path, [])
    assert df_p["ID"].tolist() == ["001", "002", "003", "004"]
    assert df_d["CustomerName"].tolist()[1] == "   "
    assert pd.isna(df_d["CustomerName"].tolist()[2])


def test_trim_strings_unicode_whitespace_and_case_parity(duck_conn, tmp_path):
    csv_bytes = (
        "k,txt\n"
        "1,\u00a0\u3000Café\u205f\n"
        "2,\u200bNAÏVE\u200b\n"
        "3,\t\u2003ÜBER\u200a\n"
        "4,\n"
    ).encode()
    df_p, df_d, _, _, _ = _run_both(
        duck_conn,
        csv_bytes,
        tmp_path,
        [TrimStringsStep(columns=["txt"], case="lower")],
    )
    assert df_p["txt"].tolist() == ["café", "\u200bnaïve\u200b", "über", pd.NA] or (
        df_p["txt"].tolist()[:3] == ["café", "\u200bnaïve\u200b", "über"]
        and pd.isna(df_p["txt"].tolist()[3])
    )
    assert df_d["txt"].tolist()[:3] == ["café", "\u200bnaïve\u200b", "über"]

    _run_both(
        duck_conn,
        csv_bytes,
        tmp_path,
        [TrimStringsStep(columns=["txt"], case="upper")],
    )


def test_cast_type_int_float_bool_date_timestamp_string_parity(duck_conn, tmp_path):
    csv_bytes = (
        "id,i_col,f_col,b_col,d_col,t_col\n"
        "1, +12 ,1e3,TRUE,2024-02-29,2026-01-02T16:00:00+05:30\n"
        "2,-0,-2.5E-4,no,2026-02-29,2026-01-02 10:30:00.5\n"
        "3,12.5,inf,y,01/02/2026,2026-01-02T10:30:00.1234567Z\n"
        "4,12.0,1,250.50,yes,2026-01-02,2026-01-02T10:30:00+24:00\n"
        "5,1e3,-0,2,2026-06-15,2026-01-02T10:30:00.123456Z\n"
        "6,,nan,0,,\n"
    ).replace("1,250.50", '"1,250.50"').encode()

    steps = [
        CastTypeStep(column="i_col", target_type="int", on_error="null"),
        CastTypeStep(column="f_col", target_type="float", on_error="null"),
        CastTypeStep(column="b_col", target_type="bool", on_error="null"),
        CastTypeStep(column="d_col", target_type="date", on_error="null"),
        CastTypeStep(column="t_col", target_type="timestamp", on_error="null"),
    ]
    df_p, df_d, schema, rep, _stg_ref = _run_both(duck_conn, csv_bytes, tmp_path, steps)

    # Nullable BIGINT stays Int64 in Pandas (never float64!) and DATE stays datetime.date.
    assert str(df_p["i_col"].dtype) == "Int64"
    assert str(df_d["i_col"].dtype) == "Int64"
    assert str(df_p["b_col"].dtype) == "boolean"
    assert str(df_d["b_col"].dtype) == "boolean"
    assert rep.cast_errors_total == 12  # 3 int + 3 float + 2 bool + 2 date + 2 ts
    assert all(
        v is None or type(v).__name__ == "date" for v in df_d["d_col"].tolist()
    )

    # Explicit Arrow persistence check: float NaN MUST become SQL NULL (not IEEE NaN).
    arrow_tbl = pandas_to_arrow_table(df_p, schema, include_row_id=True)
    etl_ref = "processed.ds_" + "2" * 32
    write_arrow_table_to_duckdb(duck_conn, arrow_tbl, etl_ref)
    null_checks = duck_conn.execute(
        f'SELECT "f_col" IS NULL, isnan("f_col") FROM {etl_ref} ORDER BY "_row_id"'
    ).fetchall()
    assert null_checks == [
        (False, False),
        (False, False),
        (True, None),
        (True, None),
        (False, False),
        (True, None),
    ]

    # Round-trip typed columns to string (NORMALIZE_FLOAT_STR + timestamp 0us vs 6us).
    to_str_steps = [
        *steps,
        CastTypeStep(column="f_col", target_type="string"),
        CastTypeStep(column="b_col", target_type="string"),
        CastTypeStep(column="d_col", target_type="string"),
        CastTypeStep(column="t_col", target_type="string"),
    ]
    _run_both(duck_conn, csv_bytes, tmp_path, to_str_steps)


def test_float_and_timestamp_string_formatting_parity(duck_conn, tmp_path):
    csv_bytes = (
        b"f,t\n"
        b"42.0,2026-01-02T10:30:00Z\n"
        b"12.5,2026-01-02T10:30:00.5Z\n"
        b"1e-5,2026-01-02T10:30:00.123456Z\n"
        b"1e-4,2026-01-02T16:00:00+05:30\n"
        b"1e10,\n"
        b"1e16,\n"
        b"-0.0,\n"
    )
    steps = [
        CastTypeStep(column="f", target_type="float", on_error="fail"),
        CastTypeStep(column="t", target_type="timestamp", on_error="fail"),
        CastTypeStep(column="f", target_type="string"),
        CastTypeStep(column="t", target_type="string"),
    ]
    df_p, df_d, _, _, _ = _run_both(duck_conn, csv_bytes, tmp_path, steps)
    assert df_p["f"].tolist() == ["42", "12.5", "1e-05", "0.0001", "10000000000", "1e+16", "0"]
    assert df_d["f"].tolist() == ["42", "12.5", "1e-05", "0.0001", "10000000000", "1e+16", "0"]
    assert df_p["t"].tolist()[:4] == [
        "2026-01-02T10:30:00",
        "2026-01-02T10:30:00.500000",
        "2026-01-02T10:30:00.123456",
        "2026-01-02T10:30:00",
    ]


def test_cast_float_to_int_rejects_fractional_and_nan(duck_conn, tmp_path):
    csv_bytes = b"id,v\n1,12.0\n2,12.5\n3,nan\n4,1e16\n"
    steps = [
        CastTypeStep(column="v", target_type="float", on_error="null"),
        CastTypeStep(column="v", target_type="int", on_error="null"),
    ]
    df_p, _df_d, _, rep, _ = _run_both(duck_conn, csv_bytes, tmp_path, steps)
    assert df_p["v"].tolist()[0] == 12
    assert pd.isna(df_p["v"].tolist()[1])
    assert pd.isna(df_p["v"].tolist()[2])
    assert df_p["v"].tolist()[3] == 10**16
    assert rep.steps[1].cast_errors == 1  # only 12.5 (row 3 was already NULL)


def test_deduplicate_drop_fill_rename_filter_and_chained_row_id_parity(duck_conn, tmp_path):
    csv_bytes = (
        b"id,name,amt\n"
        b"1, Alpha ,10\n"
        b"2,alpha,20\n"
        b"3,,30\n"
        b"4,,40\n"
        b"5,Beta,\n"
        b"6,Gamma,15\n"
    )
    steps = [
        TrimStringsStep(columns=["name"], case="lower"),
        CastTypeStep(column="amt", target_type="int", on_error="null"),
        FillNullsStep(column="amt", value=0),
        DeduplicateStep(subset=["name"], keep="last"),
        RenameColumnsStep(mapping={"id": "amt", "amt": "id"}),
        FilterRowsStep(
            filter=StrictFilterSpec(column="id", operator="gte", value=15.0)
        ),
        DropColumnsStep(columns=["amt"]),
        DropNullsStep(columns=["name"], how="any"),
    ]
    df_p, df_d, _, _, stg_ref = _run_both(duck_conn, csv_bytes, tmp_path, steps)
    # Row ids preserved from original logical order: row 1 (alpha->20), row 5 (gamma->15).
    assert df_p["_row_id"].tolist() == [1, 5]
    assert df_d["_row_id"].tolist() == [1, 5]
    assert df_p["name"].tolist() == ["alpha", "gamma"]

    # Chained run B -> C directly on the persisted DuckDB staging table!
    stg2_ref = "processed._tmp_" + "3" * 32
    schema_after_b = {"name": "string", "id": "int"}
    chain_steps = [
        FilterRowsStep(filter=StrictFilterSpec(column="name", operator="contains", value="A")),
        DeduplicateStep(subset=None, keep="first"),
    ]
    df_c_in, _ = duckdb_table_to_pandas(duck_conn, stg_ref, include_row_id=True)
    df_c_p, _, rep_cp = execute_steps_pandas(df_c_in, schema_after_b, chain_steps)
    _, rep_cd = execute_steps_duckdb(duck_conn, stg_ref, schema_after_b, chain_steps, stg2_ref)
    df_c_d, _ = duckdb_table_to_pandas(duck_conn, stg2_ref, include_row_id=True)
    assert rep_cp == rep_cd
    _assert_frames_equal(df_c_p, schema_after_b, df_c_d, schema_after_b)


def test_allow_empty_and_zero_row_failure_cleans_staging(duck_conn, tmp_path):
    csv_bytes = b"a\nhello\n"
    steps = [FilterRowsStep(filter=StrictFilterSpec(column="a", operator="eq", value="nope"))]

    df_p, df_d, _, rep, _ = _run_both(duck_conn, csv_bytes, tmp_path, steps, allow_empty=True)
    assert len(df_p) == 0
    assert len(df_d) == 0
    assert rep.rows_out == 0

    raw_ref = "raw.ds_" + "4" * 32
    stg_ref = "processed._tmp_" + "5" * 32
    csv_path = tmp_path / "empty_out.csv"
    csv_path.write_bytes(csv_bytes)
    _, schema = load_canonical_csv_duckdb(duck_conn, csv_path, raw_ref)

    with pytest.raises(PipelineExecutionError, match="0 rows"):
        execute_steps_duckdb(duck_conn, raw_ref, schema, steps, stg_ref, allow_empty=False)

    # Staging table must NOT exist after failed run.
    exists = duck_conn.execute(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = 'processed' AND table_name = ?",
        ["_tmp_" + "5" * 32],
    ).fetchone()[0]
    assert exists == 0


def test_cast_on_error_fail_does_not_leak_raw_cell_value(duck_conn, tmp_path):
    secret = "SECRET-SSN-999-88"
    csv_bytes = f"num\n1\n{secret}\n".encode()
    steps = [CastTypeStep(column="num", target_type="int", on_error="fail")]

    df_p, schema = load_canonical_csv_pandas(csv_bytes)
    with pytest.raises(PipelineExecutionError) as exc_p:
        execute_steps_pandas(df_p, schema, steps)
    assert secret not in str(exc_p.value)

    raw_ref = "raw.ds_" + "6" * 32
    stg_ref = "processed._tmp_" + "7" * 32
    csv_path = tmp_path / "secret.csv"
    csv_path.write_bytes(csv_bytes)
    load_canonical_csv_duckdb(duck_conn, csv_path, raw_ref)
    with pytest.raises(PipelineExecutionError) as exc_d:
        execute_steps_duckdb(duck_conn, raw_ref, schema, steps, stg_ref)
    assert secret not in str(exc_d.value)


def test_sql_injection_safety_in_identifiers_and_values(duck_conn, tmp_path):
    evil_col = 'col"; DROP TABLE raw.ds_' + "8" * 32 + '; --'
    evil_val = "' OR 1=1 --"
    csv_header = '"' + evil_col.replace('"', '""') + '",note'
    csv_bytes = f'{csv_header}\n"{evil_val}",keep\n"other",skip\n'.encode()

    df_p, df_d, _, _, _ = _run_both(
        duck_conn,
        csv_bytes,
        tmp_path,
        [FilterRowsStep(filter=StrictFilterSpec(column=evil_col, operator="eq", value=evil_val))],
    )
    assert len(df_p) == 1
    assert len(df_d) == 1
    assert df_d["note"].tolist() == ["keep"]


def test_sql_safety_helpers_and_cleanup_allowlist(tmp_path):
    assert quote_identifier('a"b') == '"a""b"'
    valid_uuid = "1b4ef957-9f25-410e-9e9b-b5ff1a07d9c3"
    assert generate_table_name("raw", "ds", valid_uuid) == f"raw.ds_{valid_uuid.replace('-', '')}"
    assert validate_table_ref("processed._tmp_" + "a" * 32)

    for bad_ref in ("raw._tmp_" + "a" * 32, "main.users", "processed.ds_123; DROP TABLE x"):
        with pytest.raises(UnsafeIdentifierError):
            validate_table_ref(bad_ref)

    good_csv = validate_csv_cleanup_ref(f"{valid_uuid}.csv", tmp_path)
    assert good_csv == tmp_path.resolve() / f"{valid_uuid}.csv"
    good_del = validate_csv_cleanup_ref(f".{valid_uuid}.{'b' * 32}.deleting", tmp_path)
    assert good_del.parent == tmp_path.resolve()

    for bad_csv in (
        f"../{valid_uuid}.csv",
        str(tmp_path / f"{valid_uuid}.csv"),
        "not-a-uuid.csv",
        "1b4ef9579f25410e9e9bb5ff1a07d9c3----.csv",
        "1B4EF957-9F25-410E-9E9B-B5FF1A07D9C3.csv",
    ):
        with pytest.raises(UnsafeIdentifierError):
            validate_csv_cleanup_ref(bad_csv, tmp_path)
