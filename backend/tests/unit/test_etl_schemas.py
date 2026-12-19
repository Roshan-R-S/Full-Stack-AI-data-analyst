from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.etl.constants import INT64_MAX, INT64_MIN
from app.etl.schemas import (
    DeduplicateStep,
    DropColumnsStep,
    DropNullsStep,
    FillNullsStep,
    FilterRowsStep,
    PipelineCreateRequest,
    PipelineRunRequest,
    PipelineUpdateRequest,
    RenameColumnsStep,
    StrictFilterSpec,
    TrimStringsStep,
)


def test_extra_fields_rejected():
    with pytest.raises(ValidationError):
        TrimStringsStep(columns=["a"], unexpected=1)


def test_empty_step_list_allowed_and_over_25_rejected():
    req = PipelineCreateRequest(
        name="No-op",
        default_mode="elt",
        steps=[],
    )
    assert req.steps == []

    too_many = [TrimStringsStep(columns=["a"]) for _ in range(26)]
    with pytest.raises(ValidationError):
        PipelineCreateRequest(
            name="Too big",
            default_mode="etl",
            steps=too_many,
        )


def test_empty_and_duplicate_column_lists_rejected():
    for cls in (TrimStringsStep, DropNullsStep, DropColumnsStep):
        with pytest.raises(ValidationError):
            cls(columns=[])
        with pytest.raises(ValidationError):
            cls(columns=["Name", "name"])
        with pytest.raises(ValidationError):
            cls(columns=["_ROW_ID"])
        with pytest.raises(ValidationError):
            cls(columns=["   \u00a0"])


def test_deduplicate_subset_rules():
    assert DeduplicateStep(subset=None, keep="first").subset is None
    with pytest.raises(ValidationError):
        DeduplicateStep(subset=[])
    with pytest.raises(ValidationError):
        DeduplicateStep(subset=["id", "ID"])


def test_fill_nulls_strict_types_and_numeric_bounds():
    assert FillNullsStep(column="x", value=True).value is True
    assert FillNullsStep(column="x", value=INT64_MIN).value == INT64_MIN
    assert FillNullsStep(column="x", value=INT64_MAX).value == INT64_MAX

    with pytest.raises(ValidationError):
        FillNullsStep(column="x", value=INT64_MAX + 1)
    with pytest.raises(ValidationError):
        FillNullsStep(column="x", value=INT64_MIN - 1)
    for bad_float in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValidationError):
            FillNullsStep(column="x", value=bad_float)


def test_rename_columns_rules():
    step = RenameColumnsStep(mapping={"a": "  padded  "})
    assert step.mapping["a"] == "  padded  "  # preserved verbatim

    for bad_map in (
        {},
        {"a": ""},
        {"a": "   \t\u00a0"},
        {"a": "_row_id"},
        {"a": "x", "A": "y"},
        {"a": "Target", "b": "target"},
        {"a": "z" * 129},
    ):
        with pytest.raises(ValidationError):
            RenameColumnsStep(mapping=bad_map)


def test_strict_filter_spec_rules():
    # Valid 'in' mixing int and float
    spec = StrictFilterSpec(column="amount", operator="in", value=[1, 2.5])
    assert spec.value == [1, 2.5]

    with pytest.raises(ValidationError):
        StrictFilterSpec(column="amount", operator="in", value=1)
    with pytest.raises(ValidationError):
        StrictFilterSpec(column="amount", operator="in", value=[])
    with pytest.raises(ValidationError):
        StrictFilterSpec(column="amount", operator="in", value=list(range(21)))
    with pytest.raises(ValidationError):
        StrictFilterSpec(column="amount", operator="eq", value=[1])
    with pytest.raises(ValidationError):
        StrictFilterSpec(column="amount", operator="eq", value=float("nan"))
    with pytest.raises(ValidationError):
        StrictFilterSpec(column="amount", operator="in", value=[1, float("inf")])
    with pytest.raises(ValidationError):
        StrictFilterSpec(column="name", operator="contains", value=123)
    with pytest.raises(ValidationError):
        StrictFilterSpec(column="_row_id", operator="eq", value=0)
    assert isinstance(
        FilterRowsStep(filter=spec).filter, StrictFilterSpec
    )


def test_pipeline_run_request_xor_pipeline_id_and_steps():
    ds_id = uuid4()
    p_id = uuid4()

    # Neither provided -> rejected
    with pytest.raises(ValidationError):
        PipelineRunRequest(dataset_id=ds_id, mode="elt")

    # Both provided -> rejected
    with pytest.raises(ValidationError):
        PipelineRunRequest(
            dataset_id=ds_id,
            pipeline_id=p_id,
            mode="elt",
            steps=[],
        )

    # Exactly one -> accepted
    assert PipelineRunRequest(dataset_id=ds_id, pipeline_id=p_id, mode="elt")
    assert PipelineRunRequest(dataset_id=ds_id, steps=[], mode="etl")


def test_pipeline_update_requires_full_replacement():
    with pytest.raises(ValidationError):
        PipelineUpdateRequest(name="Only name")
    updated = PipelineUpdateRequest(
        name="Full",
        description=None,
        default_mode="etl",
        source_dataset_id=None,
        steps=[],
    )
    assert updated.default_mode == "etl"
