import type { Dataset } from "../../types/dataset";

interface BadgeProps {
  dataset: Dataset;
  compact?: boolean;
}

export function DatasetBadges({ dataset, compact = false }: BadgeProps) {
  const layer = dataset.layer ?? "raw";
  const backend = dataset.storage_backend ?? "csv";
  const mode = dataset.ingestion_mode ?? "raw";
  const status = dataset.storage_status ?? "ok";

  return (
    <span className={`dataset-badges ${compact ? "compact" : ""}`}>
      <span className={`nd-badge layer-${layer}`}>{layer.toUpperCase()}</span>
      <span className="nd-badge backend">{backend.toUpperCase()}</span>
      {mode !== "raw" && (
        <span className={`nd-badge mode-${mode}`}>{mode.toUpperCase()}</span>
      )}
      {status !== "ok" && (
        <span className="nd-badge status-warn" role="status">
          {status.toUpperCase()}
        </span>
      )}
    </span>
  );
}

interface LineageSummaryProps {
  dataset: Dataset;
  datasets: Dataset[];
  onSelectDataset?: (datasetId: string) => void;
}

export function LineageSummary({
  dataset,
  datasets,
  onSelectDataset,
}: LineageSummaryProps) {
  const parent = dataset.parent_dataset_id
    ? datasets.find((d) => d.id === dataset.parent_dataset_id) ?? null
    : null;
  const children = datasets.filter((d) => d.parent_dataset_id === dataset.id);

  if (!dataset.parent_dataset_id && children.length === 0) {
    return null;
  }

  return (
    <div className="lineage-summary" aria-label="Dataset lineage">
      {dataset.parent_dataset_id && (
        <div className="lineage-row">
          <span className="lineage-label">PARENT</span>
          {parent ? (
            onSelectDataset ? (
              <button
                type="button"
                className="lineage-link"
                onClick={() => onSelectDataset(parent.id)}
              >
                {parent.filename}
              </button>
            ) : (
              <span>{parent.filename}</span>
            )
          ) : (
            <span className="meta-note">Unavailable ({dataset.parent_dataset_id.slice(0, 8)})</span>
          )}
        </div>
      )}
      {children.length > 0 && (
        <div className="lineage-row">
          <span className="lineage-label">CHILDREN ({children.length})</span>
          <span className="lineage-children">
            {children.map((child) =>
              onSelectDataset ? (
                <button
                  key={child.id}
                  type="button"
                  className="lineage-link"
                  onClick={() => onSelectDataset(child.id)}
                >
                  {child.filename}
                </button>
              ) : (
                <span key={child.id}>{child.filename}</span>
              ),
            )}
          </span>
        </div>
      )}
    </div>
  );
}
