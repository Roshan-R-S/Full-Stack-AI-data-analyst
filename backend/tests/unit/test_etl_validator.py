import pytest

from app.etl.schemas import (
    CastTypeStep,
    DeduplicateStep,
    DropColumnsStep,
    DropNullsStep,
    FillNullsStep,
    FilterRowsStep,
    LogicalType,
    RenameColumnsStep,
    StrictFilterSpec,
    TrimStringsStep,
)
from app.etl.validator import PipelineValidationError, validate_pipeline_steps

BASE_SCHEMA: dict[str, LogicalType] = {
    "CustomerID": "string",
    "Amount": "int",
    "Ratio": "float",
    "Active": "bool",
    "OrderDate": "date",
    "CreatedAt": "timestamp",
}


def test_empty_pipeline_returns_identical_schema():
    assert validate_pipeline_steps(BASE_SCHEMA, []) == BASE_SCHEMA


def test_sequential_schema_evolution_after_rename():
    steps = [
        RenameColumnsStep(mapping={"CustomerID": "customer"}),
        TrimStringsStep(columns=["customer"], case="lower"),
        CastTypeStep(column="Amount", target_type="float"),
        FillNullsStep(column="Amount", value=0),  # int -> float widening allowed
    ]
    result = validate_pipeline_steps(BASE_SCHEMA, steps)
    assert "customer" in result
    assert "CustomerID" not in result
    assert result["Amount"] == "float"

    # Referencing old column name after rename fails.
    with pytest.raises(PipelineValidationError):
        validate_pipeline_steps(
            BASE_SCHEMA,
            [
                RenameColumnsStep(mapping={"CustomerID": "customer"}),
                TrimStringsStep(columns=["CustomerID"]),
            ],
        )


def test_simultaneous_rename_swap_and_collision():
    swapped = validate_pipeline_steps(
        {"a": "string", "b": "int"},
        [
            RenameColumnsStep(mapping={"a": "b", "b": "a"}),
            TrimStringsStep(columns=["b"]),
        ],
    )
    assert swapped == {"b": "string", "a": "int"}

    # Collision with unrenamed column (case-insensitive) fails.
    with pytest.raises(PipelineValidationError):
        validate_pipeline_steps(
            {"a": "string", "Target": "int"},
            [RenameColumnsStep(mapping={"a": "target"})],
        )


def test_case_sensitive_column_matching_enforced():
    for step in (
        TrimStringsStep(columns=["customerid"]),
        DropNullsStep(columns=["customerid"]),
        FillNullsStep(column="customerid", value="x"),
        DeduplicateStep(subset=["customerid"]),
        CastTypeStep(column="customerid", target_type="int"),
        RenameColumnsStep(mapping={"customerid": "cid"}),
        DropColumnsStep(columns=["customerid"]),
        FilterRowsStep(
            filter=StrictFilterSpec(column="customerid", operator="eq", value="1")
        ),
    ):
        with pytest.raises(PipelineValidationError):
            validate_pipeline_steps(BASE_SCHEMA, [step])


def test_trim_strings_requires_string_column():
    with pytest.raises(PipelineValidationError):
        validate_pipeline_steps(BASE_SCHEMA, [TrimStringsStep(columns=["Amount"])])


def test_fill_nulls_complete_type_matrix():
    validate_pipeline_steps(BASE_SCHEMA, [FillNullsStep(column="CustomerID", value="NA")])
    validate_pipeline_steps(BASE_SCHEMA, [FillNullsStep(column="Amount", value=0)])
    validate_pipeline_steps(BASE_SCHEMA, [FillNullsStep(column="Ratio", value=1)])
    validate_pipeline_steps(BASE_SCHEMA, [FillNullsStep(column="Ratio", value=1.5)])
    validate_pipeline_steps(BASE_SCHEMA, [FillNullsStep(column="Active", value=False)])

    invalid_cases = [
        ("CustomerID", 1),
        ("CustomerID", True),
        ("Amount", 1.5),
        ("Amount", True),
        ("Amount", "0"),
        ("Ratio", True),
        ("Ratio", "1.0"),
        ("Active", 1),
        ("Active", "true"),
        ("OrderDate", "2026-01-01"),
        ("CreatedAt", "2026-01-01T00:00:00Z"),
    ]
    for col, val in invalid_cases:
        with pytest.raises(PipelineValidationError):
            validate_pipeline_steps(BASE_SCHEMA, [FillNullsStep(column=col, value=val)])


def test_cast_type_allowed_and_rejected_sources():
    for col, target in (
        ("Amount", "string"),
        ("OrderDate", "timestamp"),
        ("CreatedAt", "date"),
        ("Active", "int"),
        ("Ratio", "bool"),
        ("CustomerID", "date"),
    ):
        validate_pipeline_steps(BASE_SCHEMA, [CastTypeStep(column=col, target_type=target)])

    for col, target in (
        ("OrderDate", "int"),
        ("OrderDate", "float"),
        ("OrderDate", "bool"),
        ("CreatedAt", "int"),
        ("Amount", "date"),
        ("Ratio", "timestamp"),
        ("Active", "date"),
    ):
        with pytest.raises(PipelineValidationError):
            validate_pipeline_steps(BASE_SCHEMA, [CastTypeStep(column=col, target_type=target)])


def test_drop_columns_cannot_drop_all_columns():
    with pytest.raises(PipelineValidationError):
        validate_pipeline_steps(
            {"a": "string"},
            [DropColumnsStep(columns=["a"])],
        )


def test_filter_rows_literal_compatibility_matrix():
    # Valid filters
    valid = [
        StrictFilterSpec(column="CustomerID", operator="eq", value="abc"),
        StrictFilterSpec(column="CustomerID", operator="contains", value="ab"),
        StrictFilterSpec(column="Amount", operator="gt", value=2.5),
        StrictFilterSpec(column="Amount", operator="in", value=[1, 2.0, 3]),
        StrictFilterSpec(column="Ratio", operator="lte", value=10),
        StrictFilterSpec(column="Active", operator="eq", value=True),
        StrictFilterSpec(column="Active", operator="in", value=[True, False]),
        StrictFilterSpec(column="OrderDate", operator="gte", value="2024-02-29"),
        StrictFilterSpec(
            column="CreatedAt",
            operator="lt",
            value="2026-01-02T10:30:00+05:30",
        ),
    ]
    for spec in valid:
        validate_pipeline_steps(BASE_SCHEMA, [FilterRowsStep(filter=spec)])

    # Invalid filters
    invalid = [
        StrictFilterSpec(column="CustomerID", operator="gt", value="a"),
        StrictFilterSpec(column="CustomerID", operator="eq", value=123),
        StrictFilterSpec(column="Amount", operator="eq", value=True),
        StrictFilterSpec(column="Amount", operator="in", value=[1, False]),
        StrictFilterSpec(column="Amount", operator="contains", value="1"),
        StrictFilterSpec(column="Ratio", operator="eq", value="1.5"),
        StrictFilterSpec(column="Active", operator="gt", value=False),
        StrictFilterSpec(column="Active", operator="eq", value=1),
        StrictFilterSpec(column="OrderDate", operator="eq", value="2026-02-29"),
        StrictFilterSpec(column="OrderDate", operator="eq", value="01/02/2026"),
        StrictFilterSpec(
            column="CreatedAt",
            operator="eq",
            value="2026-01-02T10:00:00+25:00",
        ),
    ]
    for spec in invalid:
        with pytest.raises(PipelineValidationError):
            validate_pipeline_steps(BASE_SCHEMA, [FilterRowsStep(filter=spec)])
