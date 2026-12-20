import LoadingSkeleton from "../common/LoadingSkeleton";
import type { PipelineSummary } from "../../types/pipeline";

interface Props {
  pipelines: PipelineSummary[];
  selectedId: string | null;
  loading: boolean;
  onSelect: (pipelineId: string) => void;
  onCreateNew: () => void;
  onDelete: (pipeline: PipelineSummary) => void;
}

export default function PipelineList({
  pipelines,
  selectedId,
  loading,
  onSelect,
  onCreateNew,
  onDelete,
}: Props) {
  return (
    <aside className="pipeline-sidebar" aria-label="Saved pipelines">
      <div className="section-heading">
        <span>SAVED PIPELINES</span>
        <span>{pipelines.length}</span>
      </div>

      <button
        type="button"
        className="nd-btn pipeline-new-btn"
        onClick={onCreateNew}
      >
        [ + NEW PIPELINE ]
      </button>

      {loading ? (
        <LoadingSkeleton variant="list" label="Loading pipelines" />
      ) : pipelines.length === 0 ? (
        <p className="meta-note">
          [NO SAVED PIPELINES] Configure steps and save to reuse them.
        </p>
      ) : (
        <div className="dataset-list">
          {pipelines.map((pipeline, index) => (
            <div
              key={pipeline.id}
              className={`pipeline-entry ${
                selectedId === pipeline.id ? "selected" : ""
              }`}
            >
              <button
                type="button"
                className="pipeline-entry-select"
                onClick={() => onSelect(pipeline.id)}
                aria-pressed={selectedId === pipeline.id}
              >
                <span className="dataset-entry-number">
                  {String(index + 1).padStart(2, "0")}
                </span>
                <span className="dataset-entry-info">
                  <strong>{pipeline.name}</strong>
                  <small>
                    {pipeline.default_mode.toUpperCase()} / {pipeline.step_count}{" "}
                    {pipeline.step_count === 1 ? "STEP" : "STEPS"}
                  </small>
                </span>
              </button>
              <button
                type="button"
                className="pipeline-entry-delete"
                onClick={() => onDelete(pipeline)}
                aria-label={`Delete pipeline ${pipeline.name}`}
              >
                DEL
              </button>
            </div>
          ))}
        </div>
      )}
    </aside>
  );
}
