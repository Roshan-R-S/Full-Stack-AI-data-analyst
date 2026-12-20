import type { PipelineMode } from "../../types/pipeline";

interface Props {
  value: PipelineMode;
  onChange: (mode: PipelineMode) => void;
  disabled?: boolean;
}

export default function ModeSelector({ value, onChange, disabled = false }: Props) {
  return (
    <fieldset className="mode-selector" disabled={disabled}>
      <legend className="field-label">EXECUTION MODE</legend>
      <div className="mode-options">
        <label className={`mode-option ${value === "etl" ? "active" : ""}`}>
          <input
            type="radio"
            name="pipeline-mode"
            value="etl"
            checked={value === "etl"}
            onChange={() => onChange("etl")}
          />
          <span className="mode-title">ETL / PANDAS</span>
          <span className="mode-desc">
            Transforms in memory before loading. No persistent raw CSV or raw table saved on ingest.
          </span>
        </label>

        <label className={`mode-option ${value === "elt" ? "active" : ""}`}>
          <input
            type="radio"
            name="pipeline-mode"
            value="elt"
            checked={value === "elt"}
            onChange={() => onChange("elt")}
          />
          <span className="mode-title">ELT / DUCKDB SQL</span>
          <span className="mode-desc">
            Retains raw source data in DuckDB and executes compiled SQL transforms post-load.
          </span>
        </label>
      </div>
    </fieldset>
  );
}
