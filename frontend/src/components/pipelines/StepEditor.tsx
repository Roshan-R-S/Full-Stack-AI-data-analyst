import { useState } from "react";
import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react";
import type {
  FilterOperator,
  LogicalType,
  PipelineStep,
  StrictScalar,
} from "../../types/pipeline";

const MAX_STEPS = 25;

const STEP_TYPES: Array<{ value: PipelineStep["step_type"]; label: string }> = [
  { value: "trim_strings", label: "TRIM STRINGS" },
  { value: "drop_nulls", label: "DROP NULLS" },
  { value: "fill_nulls", label: "FILL NULLS" },
  { value: "deduplicate", label: "DEDUPLICATE" },
  { value: "cast_type", label: "CAST TYPE" },
  { value: "rename_columns", label: "RENAME COLUMNS" },
  { value: "drop_columns", label: "DROP COLUMNS" },
  { value: "filter_rows", label: "FILTER ROWS" },
];

const LOGICAL_TYPES: LogicalType[] = [
  "string",
  "int",
  "float",
  "bool",
  "date",
  "timestamp",
];

const FILTER_OPERATORS: FilterOperator[] = [
  "eq",
  "ne",
  "gt",
  "gte",
  "lt",
  "lte",
  "in",
  "contains",
];

type ScalarKind = "string" | "int" | "float" | "bool";

function defaultStep(
  stepType: PipelineStep["step_type"],
  firstCol: string,
): PipelineStep {
  const col = firstCol || "column_name";
  switch (stepType) {
    case "trim_strings":
      return { step_type: "trim_strings", columns: [col], case: "none" };
    case "drop_nulls":
      return { step_type: "drop_nulls", columns: [col], how: "any" };
    case "fill_nulls":
      return { step_type: "fill_nulls", column: col, value: "" };
    case "deduplicate":
      return { step_type: "deduplicate", subset: null, keep: "first" };
    case "cast_type":
      return {
        step_type: "cast_type",
        column: col,
        target_type: "int",
        on_error: "null",
      };
    case "rename_columns":
      return { step_type: "rename_columns", mapping: { [col]: `${col}_new` } };
    case "drop_columns":
      return { step_type: "drop_columns", columns: [col] };
    case "filter_rows":
      return {
        step_type: "filter_rows",
        filter: { column: col, operator: "eq", value: "" },
      };
  }
}

function parseScalarList(csv: string): string[] {
  return csv
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

interface CsvListInputProps {
  id: string;
  value: string[];
  list?: string;
  placeholder?: string;
  disabled?: boolean;
  onChange: (next: string[]) => void;
}

/** Controlled text input so typing trailing commas/spaces is never eaten mid-keystroke. */
function CsvListInput({
  id,
  value,
  list,
  placeholder,
  disabled = false,
  onChange,
}: CsvListInputProps) {
  const [text, setText] = useState(value.join(", "));

  // Keep draft synchronized when parent updates the array externally (e.g. step reorder).
  const serialized = value.join(", ");
  const currentParsed = parseScalarList(text).join(", ");
  const displayValue = currentParsed === serialized ? text : serialized;

  return (
    <input
      id={id}
      list={list}
      placeholder={placeholder}
      value={displayValue}
      disabled={disabled}
      onChange={(e) => {
        const raw = e.target.value;
        setText(raw);
        onChange(parseScalarList(raw));
      }}
    />
  );
}

function detectScalarKind(value: StrictScalar): ScalarKind {
  if (typeof value === "boolean") return "bool";
  if (typeof value === "number") {
    return Number.isInteger(value) ? "int" : "float";
  }
  return "string";
}

function coerceScalar(raw: string, kind: ScalarKind): StrictScalar {
  if (kind === "bool") return raw === "true";
  if (kind === "int") {
    const parsed = Number.parseInt(raw, 10);
    return Number.isFinite(parsed) ? parsed : 0;
  }
  if (kind === "float") {
    const parsed = Number.parseFloat(raw);
    return Number.isFinite(parsed) ? parsed : 0;
  }
  return raw;
}

interface ScalarInputProps {
  idPrefix: string;
  label: string;
  value: StrictScalar;
  onChange: (next: StrictScalar) => void;
  disabled?: boolean;
}

function ScalarInput({
  idPrefix,
  label,
  value,
  onChange,
  disabled = false,
}: ScalarInputProps) {
  const kind = detectScalarKind(value);

  return (
    <div className="scalar-input-row">
      <div className="step-field">
        <label htmlFor={`${idPrefix}-kind`}>{label} TYPE</label>
        <select
          id={`${idPrefix}-kind`}
          value={kind}
          disabled={disabled}
          onChange={(e) => {
            const nextKind = e.target.value as ScalarKind;
            if (nextKind === "bool") onChange(false);
            else if (nextKind === "int") onChange(0);
            else if (nextKind === "float") onChange(0.5);
            else onChange("");
          }}
        >
          <option value="string">string</option>
          <option value="int">int</option>
          <option value="float">float</option>
          <option value="bool">bool</option>
        </select>
      </div>
      <div className="step-field step-field-grow">
        <label htmlFor={`${idPrefix}-val`}>{label} VALUE</label>
        {kind === "bool" ? (
          <select
            id={`${idPrefix}-val`}
            value={String(value)}
            disabled={disabled}
            onChange={(e) => onChange(e.target.value === "true")}
          >
            <option value="true">true</option>
            <option value="false">false</option>
          </select>
        ) : (
          <input
            id={`${idPrefix}-val`}
            type={kind === "string" ? "text" : "number"}
            step={kind === "float" ? "any" : "1"}
            value={String(value)}
            disabled={disabled}
            onChange={(e) => onChange(coerceScalar(e.target.value, kind))}
          />
        )}
      </div>
    </div>
  );
}

interface Props {
  steps: PipelineStep[];
  availableColumns: string[];
  onChange: (nextSteps: PipelineStep[]) => void;
  disabled?: boolean;
}

export default function StepEditor({
  steps,
  availableColumns,
  onChange,
  disabled = false,
}: Props) {
  const [newStepType, setNewStepType] =
    useState<PipelineStep["step_type"]>("trim_strings");

  const datalistId = "pipeline-column-suggestions";
  const firstCol = availableColumns[0] ?? "";

  function updateStep(index: number, next: PipelineStep) {
    onChange(steps.map((s, i) => (i === index ? next : s)));
  }

  function removeStep(index: number) {
    onChange(steps.filter((_, i) => i !== index));
  }

  function moveStep(index: number, delta: -1 | 1) {
    const target = index + delta;
    if (target < 0 || target >= steps.length) return;
    const copy = [...steps];
    const [moved] = copy.splice(index, 1);
    copy.splice(target, 0, moved);
    onChange(copy);
  }

  function addStep() {
    if (steps.length >= MAX_STEPS) return;
    onChange([...steps, defaultStep(newStepType, firstCol)]);
  }

  return (
    <section className="step-editor" aria-label="Transformation steps">
      <div className="section-heading">
        <span>03 / TRANSFORMATIONS</span>
        <span>
          {steps.length} / {MAX_STEPS} STEPS
        </span>
      </div>

      {availableColumns.length > 0 && (
        <datalist id={datalistId}>
          {availableColumns.map((col) => (
            <option key={col} value={col} />
          ))}
        </datalist>
      )}

      <div className="step-add-bar">
        <label htmlFor="new-step-type" className="visually-hidden">
          Transformation step type
        </label>
        <select
          id="new-step-type"
          value={newStepType}
          onChange={(e) =>
            setNewStepType(e.target.value as PipelineStep["step_type"])
          }
          disabled={disabled || steps.length >= MAX_STEPS}
        >
          {STEP_TYPES.map((item) => (
            <option key={item.value} value={item.value}>
              {item.label}
            </option>
          ))}
        </select>
        <button
          type="button"
          className="nd-btn"
          onClick={addStep}
          disabled={disabled || steps.length >= MAX_STEPS}
        >
          <Plus size={14} aria-hidden="true" /> ADD STEP
        </button>
      </div>

      {steps.length === 0 ? (
        <p className="meta-note">
          [NO STEPS] Empty pipeline acts as a pass-through (canonical CSV load + typed DuckDB persistence).
        </p>
      ) : (
        <ol className="step-list">
          {steps.map((step, index) => {
            const idPrefix = `step-${index}`;
            return (
              <li key={`${step.step_type}-${index}`} className="step-card">
                <div className="step-card-header">
                  <span className="step-index">
                    {String(index + 1).padStart(2, "0")} / {step.step_type.toUpperCase()}
                  </span>
                  <div className="step-actions">
                    <button
                      type="button"
                      className="icon-btn"
                      onClick={() => moveStep(index, -1)}
                      disabled={disabled || index === 0}
                      aria-label={`Move step ${index + 1} up`}
                    >
                      <ArrowUp size={14} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      className="icon-btn"
                      onClick={() => moveStep(index, 1)}
                      disabled={disabled || index === steps.length - 1}
                      aria-label={`Move step ${index + 1} down`}
                    >
                      <ArrowDown size={14} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      className="icon-btn danger"
                      onClick={() => removeStep(index)}
                      disabled={disabled}
                      aria-label={`Remove step ${index + 1}`}
                    >
                      <Trash2 size={14} aria-hidden="true" />
                    </button>
                  </div>
                </div>

                <div className="step-card-body">
                  {step.step_type === "trim_strings" && (
                    <>
                      <div className="step-field step-field-grow">
                        <label htmlFor={`${idPrefix}-cols`}>
                          COLUMNS (comma-separated, exact case)
                        </label>
                        <CsvListInput
                          id={`${idPrefix}-cols`}
                          list={datalistId}
                          value={step.columns}
                          disabled={disabled}
                          onChange={(columns) =>
                            updateStep(index, { ...step, columns })
                          }
                        />
                      </div>
                      <div className="step-field">
                        <label htmlFor={`${idPrefix}-case`}>CASE</label>
                        <select
                          id={`${idPrefix}-case`}
                          value={step.case}
                          disabled={disabled}
                          onChange={(e) =>
                            updateStep(index, {
                              ...step,
                              case: e.target.value as "none" | "lower" | "upper",
                            })
                          }
                        >
                          <option value="none">none</option>
                          <option value="lower">lower</option>
                          <option value="upper">upper</option>
                        </select>
                      </div>
                    </>
                  )}

                  {step.step_type === "drop_nulls" && (
                    <>
                      <div className="step-field step-field-grow">
                        <label htmlFor={`${idPrefix}-cols`}>
                          COLUMNS (comma-separated, exact case)
                        </label>
                        <CsvListInput
                          id={`${idPrefix}-cols`}
                          list={datalistId}
                          value={step.columns}
                          disabled={disabled}
                          onChange={(columns) =>
                            updateStep(index, { ...step, columns })
                          }
                        />
                      </div>
                      <div className="step-field">
                        <label htmlFor={`${idPrefix}-how`}>HOW</label>
                        <select
                          id={`${idPrefix}-how`}
                          value={step.how}
                          disabled={disabled}
                          onChange={(e) =>
                            updateStep(index, {
                              ...step,
                              how: e.target.value as "any" | "all",
                            })
                          }
                        >
                          <option value="any">any</option>
                          <option value="all">all</option>
                        </select>
                      </div>
                    </>
                  )}

                  {step.step_type === "fill_nulls" && (
                    <>
                      <div className="step-field">
                        <label htmlFor={`${idPrefix}-col`}>COLUMN</label>
                        <input
                          id={`${idPrefix}-col`}
                          list={datalistId}
                          value={step.column}
                          disabled={disabled}
                          onChange={(e) =>
                            updateStep(index, { ...step, column: e.target.value })
                          }
                        />
                      </div>
                      <ScalarInput
                        idPrefix={`${idPrefix}-fill`}
                        label="FILL"
                        value={step.value}
                        disabled={disabled}
                        onChange={(value) => updateStep(index, { ...step, value })}
                      />
                    </>
                  )}

                  {step.step_type === "deduplicate" && (
                    <>
                      <div className="step-field step-field-grow">
                        <label htmlFor={`${idPrefix}-subset`}>
                          SUBSET (blank = all columns)
                        </label>
                        <CsvListInput
                          id={`${idPrefix}-subset`}
                          list={datalistId}
                          value={step.subset ?? []}
                          placeholder="All columns"
                          disabled={disabled}
                          onChange={(parsed) =>
                            updateStep(index, {
                              ...step,
                              subset: parsed.length > 0 ? parsed : null,
                            })
                          }
                        />
                      </div>
                      <div className="step-field">
                        <label htmlFor={`${idPrefix}-keep`}>KEEP</label>
                        <select
                          id={`${idPrefix}-keep`}
                          value={step.keep}
                          disabled={disabled}
                          onChange={(e) =>
                            updateStep(index, {
                              ...step,
                              keep: e.target.value as "first" | "last",
                            })
                          }
                        >
                          <option value="first">first</option>
                          <option value="last">last</option>
                        </select>
                      </div>
                    </>
                  )}

                  {step.step_type === "cast_type" && (
                    <>
                      <div className="step-field">
                        <label htmlFor={`${idPrefix}-col`}>COLUMN</label>
                        <input
                          id={`${idPrefix}-col`}
                          list={datalistId}
                          value={step.column}
                          disabled={disabled}
                          onChange={(e) =>
                            updateStep(index, { ...step, column: e.target.value })
                          }
                        />
                      </div>
                      <div className="step-field">
                        <label htmlFor={`${idPrefix}-target`}>TARGET TYPE</label>
                        <select
                          id={`${idPrefix}-target`}
                          value={step.target_type}
                          disabled={disabled}
                          onChange={(e) =>
                            updateStep(index, {
                              ...step,
                              target_type: e.target.value as LogicalType,
                            })
                          }
                        >
                          {LOGICAL_TYPES.map((t) => (
                            <option key={t} value={t}>
                              {t}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div className="step-field">
                        <label htmlFor={`${idPrefix}-onerror`}>ON ERROR</label>
                        <select
                          id={`${idPrefix}-onerror`}
                          value={step.on_error}
                          disabled={disabled}
                          onChange={(e) =>
                            updateStep(index, {
                              ...step,
                              on_error: e.target.value as "null" | "fail",
                            })
                          }
                        >
                          <option value="null">null</option>
                          <option value="fail">fail</option>
                        </select>
                      </div>
                    </>
                  )}

                  {step.step_type === "rename_columns" && (
                    <div className="rename-mapping-editor">
                      {Object.entries(step.mapping).map(([src, dst], pairIdx) => (
                        <div key={pairIdx} className="rename-pair-row">
                          <div className="step-field">
                            <label htmlFor={`${idPrefix}-src-${pairIdx}`}>
                              FROM
                            </label>
                            <input
                              id={`${idPrefix}-src-${pairIdx}`}
                              list={datalistId}
                              value={src}
                              disabled={disabled}
                              onChange={(e) => {
                                const entries = Object.entries(step.mapping);
                                entries[pairIdx] = [e.target.value, dst];
                                updateStep(index, {
                                  ...step,
                                  mapping: Object.fromEntries(entries),
                                });
                              }}
                            />
                          </div>
                          <div className="step-field">
                            <label htmlFor={`${idPrefix}-dst-${pairIdx}`}>
                              TO
                            </label>
                            <input
                              id={`${idPrefix}-dst-${pairIdx}`}
                              value={dst}
                              disabled={disabled}
                              onChange={(e) => {
                                const entries = Object.entries(step.mapping);
                                entries[pairIdx] = [src, e.target.value];
                                updateStep(index, {
                                  ...step,
                                  mapping: Object.fromEntries(entries),
                                });
                              }}
                            />
                          </div>
                          {Object.keys(step.mapping).length > 1 && (
                            <button
                              type="button"
                              className="icon-btn danger"
                              disabled={disabled}
                              aria-label={`Remove rename mapping ${pairIdx + 1} in step ${index + 1}`}
                              onClick={() => {
                                const entries = Object.entries(step.mapping).filter(
                                  (_, i) => i !== pairIdx,
                                );
                                updateStep(index, {
                                  ...step,
                                  mapping: Object.fromEntries(entries),
                                });
                              }}
                            >
                              <Trash2 size={14} aria-hidden="true" />
                            </button>
                          )}
                        </div>
                      ))}
                      <button
                        type="button"
                        className="nd-outline small-btn"
                        disabled={disabled}
                        onClick={() => {
                          const nextKey = `col_${Object.keys(step.mapping).length + 1}`;
                          updateStep(index, {
                            ...step,
                            mapping: { ...step.mapping, [nextKey]: `${nextKey}_new` },
                          });
                        }}
                      >
                        + ADD MAPPING
                      </button>
                    </div>
                  )}

                  {step.step_type === "drop_columns" && (
                    <div className="step-field step-field-grow">
                      <label htmlFor={`${idPrefix}-cols`}>
                        COLUMNS TO DROP (comma-separated, exact case)
                      </label>
                      <input
                        id={`${idPrefix}-cols`}
                        list={datalistId}
                        value={step.columns.join(", ")}
                        disabled={disabled}
                        onChange={(e) =>
                          updateStep(index, {
                            ...step,
                            columns: parseScalarList(e.target.value),
                          })
                        }
                      />
                    </div>
                  )}

                  {step.step_type === "filter_rows" && (
                    <>
                      <div className="step-field">
                        <label htmlFor={`${idPrefix}-fcol`}>COLUMN</label>
                        <input
                          id={`${idPrefix}-fcol`}
                          list={datalistId}
                          value={step.filter.column}
                          disabled={disabled}
                          onChange={(e) =>
                            updateStep(index, {
                              ...step,
                              filter: { ...step.filter, column: e.target.value },
                            })
                          }
                        />
                      </div>
                      <div className="step-field">
                        <label htmlFor={`${idPrefix}-fop`}>OPERATOR</label>
                        <select
                          id={`${idPrefix}-fop`}
                          value={step.filter.operator}
                          disabled={disabled}
                          onChange={(e) => {
                            const operator = e.target.value as FilterOperator;
                            const nextValue =
                              operator === "in"
                                ? Array.isArray(step.filter.value)
                                  ? step.filter.value
                                  : [step.filter.value]
                                : Array.isArray(step.filter.value)
                                  ? (step.filter.value[0] ?? "")
                                  : step.filter.value;
                            updateStep(index, {
                              ...step,
                              filter: { ...step.filter, operator, value: nextValue },
                            });
                          }}
                        >
                          {FILTER_OPERATORS.map((op) => (
                            <option key={op} value={op}>
                              {op}
                            </option>
                          ))}
                        </select>
                      </div>
                      {step.filter.operator === "in" ? (
                        <div className="step-field step-field-grow">
                          <label htmlFor={`${idPrefix}-fvals`}>
                            VALUES (comma-separated, 1–20 items)
                          </label>
                          <CsvListInput
                            id={`${idPrefix}-fvals`}
                            value={
                              Array.isArray(step.filter.value)
                                ? step.filter.value.map(String)
                                : [String(step.filter.value)]
                            }
                            disabled={disabled}
                            onChange={(values) =>
                              updateStep(index, {
                                ...step,
                                filter: { ...step.filter, value: values },
                              })
                            }
                          />
                        </div>
                      ) : (
                        <ScalarInput
                          idPrefix={`${idPrefix}-filter`}
                          label="FILTER"
                          value={
                            Array.isArray(step.filter.value)
                              ? (step.filter.value[0] ?? "")
                              : step.filter.value
                          }
                          disabled={disabled}
                          onChange={(value) =>
                            updateStep(index, {
                              ...step,
                              filter: { ...step.filter, value },
                            })
                          }
                        />
                      )}
                    </>
                  )}
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
