import LoadingSkeleton from "../common/LoadingSkeleton";
import { ValidationReportSummary } from "./PreviewDiffPanel";
import type { Dataset } from "../../types/dataset";
import type {
  PipelineMode,
  PipelineRunDetail,
  PipelineRunListParams,
  PipelineRunSummary,
  PipelineSummary,
  RunStatus,
} from "../../types/pipeline";

const RUN_STATUSES: RunStatus[] = [
  "pending",
  "staging",
  "validated",
  "promoting",
  "succeeded",
  "failed",
];

interface Props {
  runs: PipelineRunSummary[];
  total: number;
  limit: number;
  offset: number;
  filters: PipelineRunListParams;
  pipelines: PipelineSummary[];
  datasets: Dataset[];
  loading: boolean;
  selectedRun: PipelineRunDetail | null;
  loadingDetail: boolean;
  onFiltersChange: (next: PipelineRunListParams) => void;
  onSelectRun: (runId: string) => void;
  onInspectDataset: (datasetId: string) => void;
}

export default function RunHistoryPanel({
  runs,
  total,
  limit,
  offset,
  filters,
  pipelines,
  datasets,
  loading,
  selectedRun,
  loadingDetail,
  onFiltersChange,
  onSelectRun,
  onInspectDataset,
}: Props) {
  const canPrev = offset > 0;
  const canNext = offset + limit < total;

  return (
    <section className="run-history-panel" aria-label="Pipeline run history">
      <div className="section-heading">
        <span>06 / RUN HISTORY</span>
        <span>{total} TOTAL</span>
      </div>

      <div className="run-filters">
        <div className="step-field">
          <label htmlFor="run-filter-pipeline">PIPELINE</label>
          <select
            id="run-filter-pipeline"
            value={filters.pipeline_id ?? ""}
            onChange={(e) =>
              onFiltersChange({
                ...filters,
                pipeline_id: e.target.value || undefined,
                offset: 0,
              })
            }
          >
            <option value="">All pipelines</option>
            {pipelines.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>

        <div className="step-field">
          <label htmlFor="run-filter-dataset">DATASET</label>
          <select
            id="run-filter-dataset"
            value={filters.dataset_id ?? ""}
            onChange={(e) =>
              onFiltersChange({
                ...filters,
                dataset_id: e.target.value || undefined,
                offset: 0,
              })
            }
          >
            <option value="">All datasets</option>
            {datasets.map((d) => (
              <option key={d.id} value={d.id}>
                {d.filename}
              </option>
            ))}
          </select>
        </div>

        <div className="step-field">
          <label htmlFor="run-filter-mode">MODE</label>
          <select
            id="run-filter-mode"
            value={filters.mode ?? ""}
            onChange={(e) =>
              onFiltersChange({
                ...filters,
                mode: (e.target.value || undefined) as PipelineMode | undefined,
                offset: 0,
              })
            }
          >
            <option value="">All modes</option>
            <option value="etl">ETL</option>
            <option value="elt">ELT</option>
          </select>
        </div>

        <div className="step-field">
          <label htmlFor="run-filter-status">STATUS</label>
          <select
            id="run-filter-status"
            value={filters.status ?? ""}
            onChange={(e) =>
              onFiltersChange({
                ...filters,
                status: (e.target.value || undefined) as RunStatus | undefined,
                offset: 0,
              })
            }
          >
            <option value="">All statuses</option>
            {RUN_STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </div>
      </div>

      {loading ? (
        <LoadingSkeleton variant="list" label="Loading run history" />
      ) : runs.length === 0 ? (
        <p className="meta-note">[NO RUNS] No pipeline executions match the current filters.</p>
      ) : (
        <>
          <div className="table-scroll">
            <table className="nd-table">
              <thead>
                <tr>
                  <th>STATUS</th>
                  <th>MODE</th>
                  <th>ROWS IN / OUT</th>
                  <th>DURATION</th>
                  <th>STARTED</th>
                  <th>ACTION</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((run) => (
                  <tr
                    key={run.id}
                    className={selectedRun?.id === run.id ? "selected-row" : ""}
                  >
                    <td>
                      <span className={`nd-badge status-${run.status}`}>
                        {run.status.toUpperCase()}
                      </span>
                    </td>
                    <td>{run.mode.toUpperCase()}</td>
                    <td>
                      {run.rows_in ?? "—"} → {run.rows_out ?? "—"}
                    </td>
                    <td>
                      {run.duration_ms !== null ? `${run.duration_ms} ms` : "—"}
                    </td>
                    <td>{new Date(run.started_at).toLocaleString()}</td>
                    <td>
                      <button
                        type="button"
                        className="nd-outline small-btn"
                        onClick={() => onSelectRun(run.id)}
                      >
                        DETAILS
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="pagination-row">
            <button
              type="button"
              className="nd-outline small-btn"
              disabled={!canPrev}
              onClick={() =>
                onFiltersChange({ ...filters, offset: Math.max(0, offset - limit) })
              }
            >
              PREV
            </button>
            <span className="meta-note">
              SHOWING {offset + 1}–{Math.min(offset + runs.length, total)} OF {total}
            </span>
            <button
              type="button"
              className="nd-outline small-btn"
              disabled={!canNext}
              onClick={() => onFiltersChange({ ...filters, offset: offset + limit })}
            >
              NEXT
            </button>
          </div>
        </>
      )}

      {loadingDetail && (
        <LoadingSkeleton variant="list" label="Loading run details" />
      )}

      {!loadingDetail && selectedRun && (
        <div className="run-detail-card" aria-label="Selected run details">
          <div className="section-heading">
            <span>RUN DETAIL / {selectedRun.id.slice(0, 8)}</span>
            <span className={`nd-badge status-${selectedRun.status}`}>
              {selectedRun.status.toUpperCase()}
            </span>
          </div>

          <div className="run-detail-meta">
            <span>MODE: {selectedRun.mode.toUpperCase()}</span>
            <span>
              DURATION:{" "}
              {selectedRun.duration_ms !== null ? `${selectedRun.duration_ms} ms` : "—"}
            </span>
            <span>
              SOURCE:{" "}
              {selectedRun.source_dataset_id
                ? selectedRun.source_dataset_available
                  ? "Available"
                  : "Deleted"
                : "None (ETL ingest)"}
            </span>
            <span>
              OUTPUT:{" "}
              {selectedRun.output_dataset_id
                ? selectedRun.output_dataset_available
                  ? "Available"
                  : "Deleted"
                : "None"}
            </span>
          </div>

          {selectedRun.error_message && (
            <p className="inline-error" role="alert">
              [ERROR] {selectedRun.error_message}
            </p>
          )}

          {((selectedRun.source_dataset_id && selectedRun.source_dataset_available) ||
            (selectedRun.output_dataset_id && selectedRun.output_dataset_available)) && (
            <div className="action-row">
              {selectedRun.source_dataset_id && selectedRun.source_dataset_available && (
                <button
                  type="button"
                  className="nd-outline small-btn"
                  onClick={() => onInspectDataset(selectedRun.source_dataset_id!)}
                >
                  INSPECT SOURCE DATASET
                </button>
              )}

              {selectedRun.output_dataset_id && selectedRun.output_dataset_available && (
                <button
                  type="button"
                  className="nd-outline small-btn"
                  onClick={() => onInspectDataset(selectedRun.output_dataset_id!)}
                >
                  INSPECT OUTPUT DATASET
                </button>
              )}
            </div>
          )}

          <div className="run-steps-snapshot">
            <span className="field-label">
              EXECUTED STEPS ({selectedRun.steps.length})
            </span>
            <pre className="json-snapshot">
              {JSON.stringify(selectedRun.steps, null, 2)}
            </pre>
          </div>

          {selectedRun.validation_report && (
            <ValidationReportSummary report={selectedRun.validation_report} />
          )}
        </div>
      )}
    </section>
  );
}
