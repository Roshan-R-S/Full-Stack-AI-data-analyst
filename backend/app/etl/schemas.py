from __future__ import annotations

import math
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from app.etl.constants import (
    INT64_MAX,
    INT64_MIN,
    MAX_COLUMN_NAME_LENGTH,
    MAX_IN_FILTER_ITEMS,
    MAX_PIPELINE_STEPS,
    RESERVED_ROW_ID_COLUMN,
    is_valid_column_name,
    is_whitespace_only,
)

PipelineMode = Literal["etl", "elt"]
LogicalType = Literal["string", "int", "float", "bool", "date", "timestamp"]
StorageStatus = Literal[
    "ok",
    "missing_table",
    "missing_csv",
    "unexpected_csv",
    "invalid_table_ref",
    "invalid_storage_state",
]
RunStatus = Literal[
    "pending",
    "staging",
    "validated",
    "promoting",
    "succeeded",
    "failed",
]
StrictScalar = StrictStr | StrictInt | StrictFloat | StrictBool


def _validate_numeric_scalar(value: StrictScalar) -> StrictScalar:
    if isinstance(value, bool):
        return value
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Non-finite float values are not allowed.")
    if isinstance(value, int) and not (INT64_MIN <= value <= INT64_MAX):
        raise ValueError("Integer value is outside signed INT64 range.")
    return value


def _check_unique_columns(columns: list[str]) -> list[str]:
    seen_lower: set[str] = set()
    for name in columns:
        if not name or is_whitespace_only(name):
            raise ValueError("Column names cannot be empty or whitespace-only.")
        if name.casefold() == RESERVED_ROW_ID_COLUMN.casefold():
            raise ValueError("Column '_row_id' is reserved.")
        lowered = name.casefold()
        if lowered in seen_lower:
            raise ValueError(f"Duplicate column reference: {name}")
        seen_lower.add(lowered)
    return columns


class StrictFilterSpec(BaseModel):
    """Exact FilterSpec contract tightened with strict scalar types."""

    model_config = ConfigDict(extra="forbid")

    column: StrictStr = Field(min_length=1)
    operator: Literal[
        "eq",
        "ne",
        "gt",
        "gte",
        "lt",
        "lte",
        "in",
        "contains",
    ]
    value: StrictScalar | list[StrictScalar]

    @field_validator("column")
    @classmethod
    def check_column(cls, value: str) -> str:
        if is_whitespace_only(value):
            raise ValueError("Filter column cannot be whitespace-only.")
        if value.casefold() == RESERVED_ROW_ID_COLUMN.casefold():
            raise ValueError("Column '_row_id' is reserved.")
        return value

    @model_validator(mode="after")
    def check_value_shape(self) -> StrictFilterSpec:
        if self.operator == "in":
            if not isinstance(self.value, list):
                raise ValueError("'in' operator requires a list of values.")
            if not (1 <= len(self.value) <= MAX_IN_FILTER_ITEMS):
                raise ValueError(
                    f"'in' operator requires 1 to {MAX_IN_FILTER_ITEMS} values."
                )
            for item in self.value:
                _validate_numeric_scalar(item)
        else:
            if isinstance(self.value, list):
                raise ValueError(
                    f"'{self.operator}' operator requires a single scalar value."
                )
            _validate_numeric_scalar(self.value)

        if self.operator == "contains" and not isinstance(self.value, str):
            raise ValueError("'contains' operator requires a string literal.")
        return self


class TrimStringsStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_type: Literal["trim_strings"] = "trim_strings"
    columns: list[StrictStr] = Field(min_length=1)
    case: Literal["none", "lower", "upper"] = "none"

    @field_validator("columns")
    @classmethod
    def check_columns(cls, value: list[str]) -> list[str]:
        return _check_unique_columns(value)


class DropNullsStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_type: Literal["drop_nulls"] = "drop_nulls"
    columns: list[StrictStr] = Field(min_length=1)
    how: Literal["any", "all"] = "any"

    @field_validator("columns")
    @classmethod
    def check_columns(cls, value: list[str]) -> list[str]:
        return _check_unique_columns(value)


class FillNullsStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_type: Literal["fill_nulls"] = "fill_nulls"
    column: StrictStr = Field(min_length=1)
    value: StrictScalar

    @field_validator("column")
    @classmethod
    def check_column(cls, value: str) -> str:
        if is_whitespace_only(value):
            raise ValueError("Column name cannot be whitespace-only.")
        if value.casefold() == RESERVED_ROW_ID_COLUMN.casefold():
            raise ValueError("Column '_row_id' is reserved.")
        return value

    @field_validator("value")
    @classmethod
    def check_value(cls, value: StrictScalar) -> StrictScalar:
        return _validate_numeric_scalar(value)


class DeduplicateStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_type: Literal["deduplicate"] = "deduplicate"
    subset: list[StrictStr] | None = Field(default=None, min_length=1)
    keep: Literal["first", "last"] = "first"

    @field_validator("subset")
    @classmethod
    def check_subset(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _check_unique_columns(value)


class CastTypeStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_type: Literal["cast_type"] = "cast_type"
    column: StrictStr = Field(min_length=1)
    target_type: LogicalType
    on_error: Literal["null", "fail"] = "null"

    @field_validator("column")
    @classmethod
    def check_column(cls, value: str) -> str:
        if is_whitespace_only(value):
            raise ValueError("Column name cannot be whitespace-only.")
        if value.casefold() == RESERVED_ROW_ID_COLUMN.casefold():
            raise ValueError("Column '_row_id' is reserved.")
        return value


class RenameColumnsStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_type: Literal["rename_columns"] = "rename_columns"
    mapping: dict[StrictStr, StrictStr] = Field(min_length=1)

    @field_validator("mapping")
    @classmethod
    def check_mapping(cls, value: dict[str, str]) -> dict[str, str]:
        seen_sources: set[str] = set()
        seen_targets: set[str] = set()
        for source, target in value.items():
            if not source or is_whitespace_only(source):
                raise ValueError(
                    "Rename source column cannot be empty or whitespace-only."
                )
            if source.casefold() == RESERVED_ROW_ID_COLUMN.casefold():
                raise ValueError("Column '_row_id' is reserved.")
            src_lower = source.casefold()
            if src_lower in seen_sources:
                raise ValueError(f"Duplicate rename source column: {source}")
            seen_sources.add(src_lower)

            # Target names are preserved verbatim (no silent trimming).
            if not is_valid_column_name(target):
                raise ValueError(
                    "Rename target must be non-empty, non-whitespace-only, "
                    f"at most {MAX_COLUMN_NAME_LENGTH} characters, "
                    "and not reserved '_row_id'."
                )
            tgt_lower = target.casefold()
            if tgt_lower in seen_targets:
                raise ValueError(f"Duplicate rename target column: {target}")
            seen_targets.add(tgt_lower)
        return value


class DropColumnsStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_type: Literal["drop_columns"] = "drop_columns"
    columns: list[StrictStr] = Field(min_length=1)

    @field_validator("columns")
    @classmethod
    def check_columns(cls, value: list[str]) -> list[str]:
        return _check_unique_columns(value)


class FilterRowsStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_type: Literal["filter_rows"] = "filter_rows"
    filter: StrictFilterSpec


PipelineStep = Annotated[
    TrimStringsStep
    | DropNullsStep
    | FillNullsStep
    | DeduplicateStep
    | CastTypeStep
    | RenameColumnsStep
    | DropColumnsStep
    | FilterRowsStep,
    Field(discriminator="step_type"),
]


class PipelineCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: StrictStr = Field(min_length=1, max_length=120)
    description: StrictStr | None = Field(default=None, max_length=500)
    default_mode: PipelineMode
    source_dataset_id: UUID | None = None
    steps: list[PipelineStep] = Field(
        default_factory=list,
        max_length=MAX_PIPELINE_STEPS,
    )

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Pipeline name cannot be empty.")
        return cleaned


class PipelineUpdateRequest(BaseModel):
    """Full replacement contract for PUT /api/v1/pipelines/{pipeline_id}."""

    model_config = ConfigDict(extra="forbid")

    name: StrictStr = Field(min_length=1, max_length=120)
    description: StrictStr | None = Field(default=None, max_length=500)
    default_mode: PipelineMode
    source_dataset_id: UUID | None = None
    steps: list[PipelineStep] = Field(max_length=MAX_PIPELINE_STEPS)

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Pipeline name cannot be empty.")
        return cleaned


class PipelinePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: UUID
    mode: PipelineMode
    steps: list[PipelineStep] = Field(
        default_factory=list,
        max_length=MAX_PIPELINE_STEPS,
    )


class PipelineRunRequest(BaseModel):
    """Requires EXACTLY ONE of pipeline_id or steps (neither or both rejected)."""

    model_config = ConfigDict(extra="forbid")

    dataset_id: UUID
    pipeline_id: UUID | None = None
    mode: PipelineMode
    output_name: StrictStr | None = Field(default=None, max_length=255)
    steps: list[PipelineStep] | None = Field(
        default=None,
        max_length=MAX_PIPELINE_STEPS,
    )

    @model_validator(mode="after")
    def check_exactly_one_source_of_steps(self) -> PipelineRunRequest:
        has_pipeline = self.pipeline_id is not None
        has_steps = self.steps is not None
        if has_pipeline == has_steps:
            raise ValueError(
                "Provide exactly one of 'pipeline_id' or 'steps', "
                "not both or neither."
            )
        return self


class StepValidationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: StrictInt = Field(ge=0)
    step_type: StrictStr
    rows_in: StrictInt = Field(ge=0)
    rows_out: StrictInt = Field(ge=0)
    nulls_filled: StrictInt = Field(ge=0)
    duplicates_removed: StrictInt = Field(ge=0)
    cast_errors: StrictInt = Field(ge=0)
    warnings: list[StrictStr] = Field(default_factory=list)


class ValidationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rows_in: StrictInt = Field(ge=0)
    rows_out: StrictInt = Field(ge=0)
    rows_dropped: StrictInt = Field(ge=0)
    nulls_before: StrictInt = Field(ge=0)
    nulls_after: StrictInt = Field(ge=0)
    duplicates_removed: StrictInt = Field(ge=0)
    cast_errors_total: StrictInt = Field(ge=0)
    steps: list[StepValidationReport] = Field(default_factory=list)


class PipelineRunSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: StrictStr
    pipeline_id: StrictStr | None
    source_dataset_id: StrictStr | None
    output_dataset_id: StrictStr | None
    source_dataset_available: StrictBool
    output_dataset_available: StrictBool
    mode: PipelineMode
    status: RunStatus
    rows_in: StrictInt | None
    rows_out: StrictInt | None
    duration_ms: StrictInt | None
    error_message: StrictStr | None
    started_at: StrictStr
    finished_at: StrictStr | None


class PipelineRunDetail(PipelineRunSummary):
    steps: list[PipelineStep]
    validation_report: ValidationReport | None


class PipelineSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: StrictStr
    name: StrictStr
    description: StrictStr | None
    default_mode: PipelineMode
    source_dataset_id: StrictStr | None
    step_count: StrictInt = Field(ge=0)
    created_at: StrictStr
    updated_at: StrictStr


class PipelineDetail(PipelineSummary):
    steps: list[PipelineStep]
    recent_runs: list[PipelineRunSummary] = Field(default_factory=list)


class PipelineRunListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[PipelineRunSummary]
    total: StrictInt = Field(ge=0)
    limit: StrictInt = Field(ge=1)
    offset: StrictInt = Field(ge=0)


class DatasetOutput(BaseModel):
    """Public dataset representation excluding internal DuckDB table names."""

    model_config = ConfigDict(extra="forbid")

    id: StrictStr
    filename: StrictStr
    row_count: StrictInt = Field(ge=0)
    column_count: StrictInt = Field(ge=0)
    layer: Literal["raw", "processed"]
    storage_backend: Literal["csv", "duckdb", "csv+duckdb"]
    storage_status: StorageStatus
    parent_dataset_id: StrictStr | None
    pipeline_run_id: StrictStr | None
    ingestion_mode: Literal["raw", "etl", "elt"]
    uploaded_at: StrictStr


class PreviewColumn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: StrictStr
    dtype: StrictStr


class PipelinePreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: StrictStr
    mode: PipelineMode
    sample_limited: StrictBool
    sampled_rows: StrictInt = Field(ge=0)
    total_rows: StrictInt = Field(ge=0)
    preview_truncated: StrictBool
    before_columns: list[PreviewColumn]
    after_columns: list[PreviewColumn]
    before_rows: list[dict[str, object]]
    after_rows: list[dict[str, object]]
    validation_report: ValidationReport
    warnings: list[StrictStr] = Field(default_factory=list)


class PipelineRunResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: StrictStr
    pipeline_id: StrictStr | None
    mode: PipelineMode
    status: Literal["succeeded"]
    source_dataset_id: StrictStr | None
    output_dataset: DatasetOutput
    duration_ms: StrictInt = Field(ge=0)
    validation_report: ValidationReport
