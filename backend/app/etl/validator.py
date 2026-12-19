from __future__ import annotations

from collections.abc import Mapping, Sequence

from app.etl.constants import (
    ALLOWED_CAST_SOURCES,
    MAX_PIPELINE_STEPS,
    parse_iso_date_literal,
    parse_iso_timestamp_literal,
)
from app.etl.schemas import (
    CastTypeStep,
    DeduplicateStep,
    DropColumnsStep,
    DropNullsStep,
    FillNullsStep,
    FilterRowsStep,
    LogicalType,
    PipelineStep,
    RenameColumnsStep,
    StrictFilterSpec,
    StrictScalar,
    TrimStringsStep,
)

NUMERIC_TYPES = frozenset({"int", "float"})
ORDERABLE_TYPES = frozenset({"int", "float", "date", "timestamp"})


class PipelineValidationError(ValueError):
    """Raised when a pipeline step sequence is invalid for a schema."""


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_strict_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
    )


def _require_column(
    schema: Mapping[str, LogicalType],
    column: str,
    step_index: int,
) -> LogicalType:
    if column not in schema:
        raise PipelineValidationError(
            f"Step {step_index}: unknown column '{column}' "
            "(matching is exact and case-sensitive)."
        )
    return schema[column]


def _validate_fill_value(
    col_type: LogicalType,
    value: StrictScalar,
    column: str,
    step_index: int,
) -> None:
    if col_type in {"date", "timestamp"}:
        raise PipelineValidationError(
            f"Step {step_index}: fill_nulls is not supported "
            f"for {col_type} column '{column}'."
        )
    if col_type == "string":
        if not isinstance(value, str):
            raise PipelineValidationError(
                f"Step {step_index}: fill_nulls on string column "
                f"'{column}' requires a string constant."
            )
    elif col_type == "int":
        if not _is_strict_int(value):
            raise PipelineValidationError(
                f"Step {step_index}: fill_nulls on int column "
                f"'{column}' requires an integer constant."
            )
    elif col_type == "float":
        if not _is_strict_number(value):
            raise PipelineValidationError(
                f"Step {step_index}: fill_nulls on float column "
                f"'{column}' requires a numeric constant."
            )
    elif col_type == "bool" and not isinstance(value, bool):
        raise PipelineValidationError(
            f"Step {step_index}: fill_nulls on bool column "
            f"'{column}' requires a boolean constant."
        )


def _validate_filter_literal(
    col_type: LogicalType,
    value: StrictScalar,
    column: str,
    step_index: int,
) -> None:
    if col_type == "string":
        if not isinstance(value, str):
            raise PipelineValidationError(
                f"Step {step_index}: filter on string column "
                f"'{column}' requires a string literal."
            )
    elif col_type in NUMERIC_TYPES:
        if not _is_strict_number(value):
            raise PipelineValidationError(
                f"Step {step_index}: filter on {col_type} column "
                f"'{column}' requires a numeric literal (booleans rejected)."
            )
    elif col_type == "bool":
        if not isinstance(value, bool):
            raise PipelineValidationError(
                f"Step {step_index}: filter on bool column "
                f"'{column}' requires a boolean literal."
            )
    elif col_type == "date":
        if not isinstance(value, str):
            raise PipelineValidationError(
                f"Step {step_index}: filter on date column "
                f"'{column}' requires an ISO-8601 date string."
            )
        try:
            parse_iso_date_literal(value)
        except ValueError as exc:
            raise PipelineValidationError(
                f"Step {step_index}: invalid ISO-8601 date literal "
                f"for column '{column}'."
            ) from exc
    elif col_type == "timestamp":
        if not isinstance(value, str):
            raise PipelineValidationError(
                f"Step {step_index}: filter on timestamp column "
                f"'{column}' requires an ISO-8601 timestamp string."
            )
        try:
            parse_iso_timestamp_literal(value)
        except ValueError as exc:
            raise PipelineValidationError(
                f"Step {step_index}: invalid ISO-8601 timestamp literal "
                f"for column '{column}'."
            ) from exc


def _validate_filter_spec(
    schema: Mapping[str, LogicalType],
    spec: StrictFilterSpec,
    step_index: int,
) -> None:
    col_type = _require_column(schema, spec.column, step_index)
    op = spec.operator

    if op == "contains":
        if col_type != "string":
            raise PipelineValidationError(
                f"Step {step_index}: 'contains' requires a string column "
                f"(got {col_type} for '{spec.column}')."
            )
        if not isinstance(spec.value, str):
            raise PipelineValidationError(
                f"Step {step_index}: 'contains' requires a string literal."
            )
        return

    if op in {"gt", "gte", "lt", "lte"} and col_type not in ORDERABLE_TYPES:
        raise PipelineValidationError(
            f"Step {step_index}: ordering operator '{op}' is not supported "
            f"for {col_type} column '{spec.column}'."
        )

    if op == "in":
        assert isinstance(spec.value, list)
        for item in spec.value:
            _validate_filter_literal(col_type, item, spec.column, step_index)
    else:
        assert not isinstance(spec.value, list)
        _validate_filter_literal(col_type, spec.value, spec.column, step_index)


def validate_pipeline_steps(
    initial_schema: Mapping[str, LogicalType],
    steps: Sequence[PipelineStep],
) -> dict[str, LogicalType]:
    """Sequentially validate steps and return the resulting logical schema.

    Raises PipelineValidationError on any schema, type, or rule violation.
    """
    if not initial_schema:
        raise PipelineValidationError("Input schema must contain at least one column.")
    if len(steps) > MAX_PIPELINE_STEPS:
        raise PipelineValidationError(
            f"Pipeline exceeds the {MAX_PIPELINE_STEPS}-step limit."
        )

    schema: dict[str, LogicalType] = dict(initial_schema)

    for index, step in enumerate(steps):
        if isinstance(step, TrimStringsStep):
            for column in step.columns:
                col_type = _require_column(schema, column, index)
                if col_type != "string":
                    raise PipelineValidationError(
                        f"Step {index}: trim_strings requires a string column "
                        f"(got {col_type} for '{column}')."
                    )

        elif isinstance(step, DropNullsStep):
            for column in step.columns:
                _require_column(schema, column, index)

        elif isinstance(step, FillNullsStep):
            col_type = _require_column(schema, step.column, index)
            _validate_fill_value(col_type, step.value, step.column, index)

        elif isinstance(step, DeduplicateStep):
            if step.subset is not None:
                for column in step.subset:
                    _require_column(schema, column, index)

        elif isinstance(step, CastTypeStep):
            col_type = _require_column(schema, step.column, index)
            allowed = ALLOWED_CAST_SOURCES[step.target_type]
            if col_type not in allowed:
                raise PipelineValidationError(
                    f"Step {index}: cannot cast {col_type} column "
                    f"'{step.column}' to {step.target_type}."
                )
            schema[step.column] = step.target_type

        elif isinstance(step, RenameColumnsStep):
            for source in step.mapping:
                _require_column(schema, source, index)

            # Simultaneous rename against pre-step schema (allows swaps).
            new_schema: dict[str, LogicalType] = {}
            seen_lower: set[str] = set()
            for col_name, col_type in schema.items():
                renamed = step.mapping.get(col_name, col_name)
                lowered = renamed.casefold()
                if lowered in seen_lower:
                    raise PipelineValidationError(
                        f"Step {index}: rename produces case-insensitive "
                        f"column collision on '{renamed}'."
                    )
                seen_lower.add(lowered)
                new_schema[renamed] = col_type
            schema = new_schema

        elif isinstance(step, DropColumnsStep):
            for column in step.columns:
                _require_column(schema, column, index)
            to_drop = set(step.columns)
            remaining = {
                name: dtype
                for name, dtype in schema.items()
                if name not in to_drop
            }
            if not remaining:
                raise PipelineValidationError(
                    f"Step {index}: drop_columns must leave at least "
                    "one data column."
                )
            schema = remaining

        elif isinstance(step, FilterRowsStep):
            _validate_filter_spec(schema, step.filter, index)

        else:
            raise PipelineValidationError(
                f"Step {index}: unsupported step type."
            )

    return schema
