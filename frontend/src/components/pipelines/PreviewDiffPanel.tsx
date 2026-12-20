import type {
  PipelinePreviewResponse,
  PreviewColumn,
  ValidationReport,
} from "../../types/pipeline";

function formatCell(value: unknown): string {
  if (value === null || value === undefined) return "NULL";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

interface ReportProps {
  report: ValidationReport;
}

export function ValidationReportSummary({ report }: ReportProps) {
  return (
    <div className="validation-report">
      <div className="metrics-grid">
        <div className="dataset-metric">
          <span>ROWS IN</span>
          <strong>{report.rows_in.toLocaleString()}</strong>
        </div>
        <div className="dataset-metric">
          <span>ROWS OUT</span>
          <strong>{report.rows_out.toLocaleString()}</strong>
        </div>
        <div className="dataset-metric">
          <span>ROWS DROPPED</span>
          <strong>{report.rows_dropped.toLocaleString()}</strong>
        </div>
        <div className="dataset-metric">
          <span>CAST ERRORS</span>
          <strong>{report.cast_errors_total.toLocaleString()}</strong>
        </div>
        <div className="dataset-metric">
          <span>NULLS BEFORE</span>
          <strong>{report.nulls_before.toLocaleString()}</strong>
        </div>
        <div className="dataset-metric">
          <span>NULLS AFTER</span>
          <strong>{report.nulls_after.toLocaleString()}</strong>
        </div>
        <div className="dataset-metric">
          <span>DUPLICATES REMOVED</span>
          <strong>{report.duplicates_removed.toLocaleString()}</strong>
        </div>
      </div>

      {report.steps.length > 0 && (
        <div className="table-scroll">
          <table className="nd-table">
            <thead>
              <tr>
                <th>#</th>
                <th>STEP</th>
                <th>IN</th>
                <th>OUT</th>
                <th>FILLED</th>
                <th>DEDUPED</th>
                <th>CAST ERR</th>
                <th>WARNINGS</th>
              </tr>
            </thead>
            <tbody>
              {report.steps.map((s) => (
                <tr key={`${s.index}-${s.step_type}`}>
                  <td>{s.index + 1}</td>
                  <td>{s.step_type}</td>
                  <td>{s.rows_in.toLocaleString()}</td>
                  <td>{s.rows_out.toLocaleString()}</td>
                  <td>{s.nulls_filled.toLocaleString()}</td>
                  <td>{s.duplicates_removed.toLocaleString()}</td>
                  <td>{s.cast_errors.toLocaleString()}</td>
                  <td>{s.warnings.length ? s.warnings.join(" ") : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

interface SampleTableProps {
  title: string;
  columns: PreviewColumn[];
  rows: Record<string, unknown>[];
}

function SampleTable({ title, columns, rows }: SampleTableProps) {
  return (
    <div className="preview-table-block">
      <div className="section-heading">
        <span>{title}</span>
        <span>{columns.length} COLS / {rows.length} SHOWN</span>
      </div>
      {rows.length === 0 ? (
        <p className="meta-note">[0 ROWS IN SAMPLE]</p>
      ) : (
        <div className="table-scroll">
          <table className="nd-table">
            <thead>
              <tr>
                {columns.map((col) => (
                  <th key={col.name}>
                    <span>{col.name}</span>
                    <small className="col-dtype">{col.dtype}</small>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, idx) => (
                <tr key={idx}>
                  {columns.map((col) => (
                    <td key={col.name}>{formatCell(row[col.name])}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

interface Props {
  preview: PipelinePreviewResponse;
}

export default function PreviewDiffPanel({ preview }: Props) {
  return (
    <section className="preview-diff-panel" aria-label="Pipeline preview results">
      <div className="section-heading">
        <span>PREVIEW / VALIDATION REPORT</span>
        <span>
          {preview.mode.toUpperCase()} / SAMPLED {preview.sampled_rows.toLocaleString()} OF{" "}
          {preview.total_rows.toLocaleString()}
        </span>
      </div>

      {(preview.sample_limited || preview.preview_truncated || preview.warnings.length > 0) && (
        <div className="preview-notices" role="status">
          {preview.sample_limited && (
            <p className="inline-warning">
              [SAMPLE LIMITED] Preview evaluated the first{" "}
              {preview.sampled_rows.toLocaleString()} of{" "}
              {preview.total_rows.toLocaleString()} rows.
            </p>
          )}
          {preview.preview_truncated && (
            <p className="inline-warning">
              [TRUNCATED] Displayed rows or cell text were truncated to stay within preview limits.
            </p>
          )}
          {preview.warnings.map((w, i) => (
            <p key={i} className="inline-warning">
              [WARNING] {w}
            </p>
          ))}
        </div>
      )}

      <ValidationReportSummary report={preview.validation_report} />

      <div className="preview-diff-grid">
        <SampleTable
          title="BEFORE"
          columns={preview.before_columns}
          rows={preview.before_rows}
        />
        <SampleTable
          title="AFTER"
          columns={preview.after_columns}
          rows={preview.after_rows}
        />
      </div>
    </section>
  );
}
