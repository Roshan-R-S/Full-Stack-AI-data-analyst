import { useEffect, useState } from "react";
import UploadZone from "../components/upload/UploadZone";
import DatasetTable from "../components/datasets/DatasetTable";
import ColumnInspector from "../components/datasets/ColumnInspector";
import LoadingSkeleton from "../components/common/LoadingSkeleton";
import { DatasetBadges, LineageSummary } from "../components/pipelines/LineageBadge";
import { useActiveDataset } from "../services/activeDataset";
import { ApiError } from "../services/api";

import {
  listDatasets,
  uploadDataset,
  getDatasetPreview,
  getDatasetProfile,
  deleteDataset,
} from "../services/datasetApi";

import type {
  Dataset,
  DatasetPreview,
  DatasetProfile,
  HasDependentsErrorPayload,
  RepairRequiredErrorPayload,
} from "../types/dataset";

export default function DatasetsPage() {
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const {
    activeDatasetId,
    setActiveDatasetId,
    reconcileDatasets,
  } = useActiveDataset();

  const selectedId =
    datasets.some((item) => item.id === activeDatasetId)
      ? activeDatasetId
      : null;
  const [preview, setPreview] = useState<DatasetPreview | null>(null);
  const [profile, setProfile] = useState<DatasetProfile | null>(null);
  const [page, setPage] = useState(1);
  const [uploading, setUploading] = useState(false);
  const [loadingDatasets, setLoadingDatasets] = useState(true);
  const [loadingProfile, setLoadingProfile] = useState(false);
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState("[READY]");
  const [error, setError] = useState("");
  const [cascadePrompt, setCascadePrompt] =
    useState<HasDependentsErrorPayload | null>(null);
  const [repairAlert, setRepairAlert] =
    useState<RepairRequiredErrorPayload | null>(null);
  const [deleting, setDeleting] = useState(false);

  useEffect(() => {
    let active = true;

    listDatasets()
      .then((items) => {
        if (!active) return;
        setDatasets(items);
        reconcileDatasets(items);
      })
      .catch((err: unknown) => {
        if (active) {
          setError(
            err instanceof Error ? err.message : "Failed to load datasets",
          );
        }
      })
      .finally(() => {
        if (active) setLoadingDatasets(false);
      });

    return () => { active = false; };
  }, []);

  // Dataset profiling is independent of preview pagination.
  useEffect(() => {
    setProfile(null);
    setLoadingProfile(Boolean(selectedId));

    if (!selectedId) return;

    let active = true;

    getDatasetProfile(selectedId)
      .then((nextProfile) => {
        if (active) setProfile(nextProfile);
      })
      .catch((err: unknown) => {
        if (active) {
          setError(
            err instanceof Error ? err.message : "Dataset profiling failed",
          );
        }
      })
      .finally(() => {
        if (active) setLoadingProfile(false);
      });

    return () => { active = false; };
  }, [selectedId]);

  // Fetch only preview rows when the page changes.
  useEffect(() => {
    setPreview(null);

    if (!selectedId) {
      setLoading(false);
      return;
    }

    let active = true;
    setLoading(true);

    getDatasetPreview(selectedId, page)
      .then((nextPreview) => {
        if (active) setPreview(nextPreview);
      })
      .catch((err: unknown) => {
        if (active) {
          setError(
            err instanceof Error ? err.message : "Dataset preview failed",
          );
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => { active = false; };
  }, [selectedId, page]);

  async function handleUpload(file: File) {
    setUploading(true);
    setError("");
    setStatus("[UPLOADING...]");

    try {
      const dataset = await uploadDataset(file);
      setDatasets((existing) => [dataset, ...existing]);
      setActiveDatasetId(dataset.id);
      setPage(1);
      setStatus(`[IMPORTED] ${dataset.filename}`);
    } catch (err) {
      setStatus("[UPLOAD FAILED]");
      throw err;
    } finally {
      setUploading(false);
    }
  }

  function selectDataset(id: string) {
    setActiveDatasetId(id);
    setPage(1);
    setError("");
    setCascadePrompt(null);
    setRepairAlert(null);
  }

  async function finalizeDelete(id: string, cascade: boolean) {
    setDeleting(true);
    setError("");
    setRepairAlert(null);
    try {
      await deleteDataset(id, cascade);
      const removedIds = new Set<string>([id]);
      if (cascade && cascadePrompt) {
        for (const dep of cascadePrompt.dependents) {
          removedIds.add(dep.id);
        }
      }

      const remaining = datasets.filter((item) => !removedIds.has(item.id));
      setDatasets(remaining);
      setActiveDatasetId(remaining[0]?.id ?? "");
      setPage(1);
      setCascadePrompt(null);
      setStatus(cascade ? "[CASCADE DELETE COMPLETE]" : "[DATASET DELETED]");
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 409 && err.payload) {
        if (err.code === "has_dependents") {
          setCascadePrompt(err.payload as unknown as HasDependentsErrorPayload);
          setStatus("[CONFIRM CASCADE DELETE]");
          return;
        }
        if (err.code === "repair_required") {
          setRepairAlert(err.payload as unknown as RepairRequiredErrorPayload);
          setCascadePrompt(null);
          setStatus("[REPAIR REQUIRED]");
          return;
        }
      }
      setError(err instanceof Error ? err.message : "Delete failed");
    } finally {
      setDeleting(false);
    }
  }

  async function handleDelete() {
    if (!selectedId) return;

    const dataset = datasets.find((d) => d.id === selectedId);
    if (!dataset) return;

    if (!window.confirm(`Delete dataset "${dataset.filename}"?`)) {
      return;
    }

    await finalizeDelete(selectedId, false);
  }

  const selectedDataset = datasets.find(
    (dataset) => dataset.id === selectedId,
  );

  return (
    <div className="dataset-workspace">
      <UploadZone
        onUpload={handleUpload}
        uploading={uploading}
      />

      <div className="workspace-status" role="status">
        {status}
      </div>

      {error && (
        <p className="inline-error" role="alert">
          [ERROR] {error}
        </p>
      )}

      <div className="workspace-columns">
        <aside className="dataset-sidebar">
          <div className="section-heading">
            <span>STORED DATASETS</span>
            <span>{datasets.length}</span>
          </div>

          {loadingDatasets ? (
            <LoadingSkeleton variant="list" label="Loading datasets" />
          ) : datasets.length === 0 ? (
            <p className="meta-note">
              [NO DATASETS] Upload a CSV to begin.
            </p>
          ) : (
            <div className="dataset-list">
              {datasets.map((dataset, index) => (
                <button
                  type="button"
                  key={dataset.id}
                  className={`dataset-entry ${
                    selectedId === dataset.id ? "selected" : ""
                  }`}
                  onClick={() => selectDataset(dataset.id)}
                >
                  <span className="dataset-entry-number">
                    {String(index + 1).padStart(2, "0")}
                  </span>
                  <span className="dataset-entry-info">
                    <strong>{dataset.filename}</strong>
                    <small>
                      {dataset.row_count.toLocaleString()} ROWS /{" "}
                      {dataset.column_count} COLS
                    </small>
                    <DatasetBadges dataset={dataset} compact />
                  </span>
                </button>
              ))}
            </div>
          )}
        </aside>

        <div className="dataset-main">
          {!selectedDataset ? (
            <div className="empty-workspace">
              <p className="eyebrow">DATA WORKSPACE / EMPTY</p>
              <h2>NO DATA SELECTED.</h2>
              <p>Upload your first CSV to inspect its contents.</p>
            </div>
          ) : (
            <>
              <div className="selected-dataset-heading">
                <div>
                  <p className="eyebrow">ACTIVE DATASET</p>
                  <h2>{selectedDataset.filename}</h2>
                  <DatasetBadges dataset={selectedDataset} />
                  <LineageSummary
                    dataset={selectedDataset}
                    datasets={datasets}
                    onSelectDataset={selectDataset}
                  />
                </div>

                <button
                  className="nd-outline danger-action"
                  type="button"
                  disabled={deleting}
                  onClick={() => void handleDelete()}
                >
                  {deleting ? "DELETING..." : "DELETE"}
                </button>
              </div>

              {cascadePrompt && (
                <div className="cascade-confirm-panel" role="alertdialog" aria-labelledby="cascade-title">
                  <div className="section-heading">
                    <span id="cascade-title">DEPENDENT DATASETS FOUND</span>
                    <span>CASCADE REQUIRED</span>
                  </div>
                  <p>{cascadePrompt.detail}</p>
                  <ul className="dependent-list">
                    {cascadePrompt.dependents.map((dep) => (
                      <li key={dep.id}>
                        <strong>{dep.filename}</strong>{" "}
                        <small>
                          ({dep.layer.toUpperCase()} / depth {dep.depth})
                        </small>
                      </li>
                    ))}
                  </ul>
                  <p className="meta-note">
                    AFFECTED: {cascadePrompt.dependent_counts.datasets} dependent dataset(s),{" "}
                    {cascadePrompt.dependent_counts.conversations} conversation(s),{" "}
                    {cascadePrompt.dependent_counts.saved_analyses} saved analysis(es).
                  </p>
                  <div className="action-row">
                    <button
                      type="button"
                      className="nd-outline danger-action"
                      disabled={deleting}
                      onClick={() => void finalizeDelete(selectedDataset.id, true)}
                    >
                      {deleting ? "DELETING..." : "CASCADE DELETE ALL"}
                    </button>
                    <button
                      type="button"
                      className="nd-outline"
                      disabled={deleting}
                      onClick={() => {
                        setCascadePrompt(null);
                        setStatus("[READY]");
                      }}
                    >
                      CANCEL
                    </button>
                  </div>
                </div>
              )}

              {repairAlert && (
                <div className="inline-error" role="alert">
                  [REPAIR REQUIRED] {repairAlert.detail} Affected IDs:{" "}
                  {repairAlert.dataset_ids.join(", ")}
                </div>
              )}

              <div className="metrics-grid">
                <div className="dataset-metric">
                  <span>ROWS</span>
                  <strong>
                    {selectedDataset.row_count.toLocaleString()}
                  </strong>
                </div>
                <div className="dataset-metric">
                  <span>COLUMNS</span>
                  <strong>{selectedDataset.column_count}</strong>
                </div>
                <div className="dataset-metric">
                  <span>MISSING CELLS</span>
                  <strong>{profile?.missing_cells ?? "—"}</strong>
                </div>
                <div className="dataset-metric">
                  <span>DUPLICATES</span>
                  <strong>{profile?.duplicate_rows ?? "—"}</strong>
                </div>
              </div>

              <DatasetTable
                preview={preview}
                loading={loading}
                page={page}
                onPageChange={setPage}
              />

              {loadingProfile ? (
                <LoadingSkeleton
                  variant="list"
                  label="Loading column profile"
                />
              ) : (
                <ColumnInspector profile={profile} />
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}