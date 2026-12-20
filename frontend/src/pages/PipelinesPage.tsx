import { useCallback, useEffect, useState } from "react";
import type { ChangeEvent } from "react";

import ModeSelector from "../components/pipelines/ModeSelector";
import PipelineList from "../components/pipelines/PipelineList";
import PreviewDiffPanel, {
  ValidationReportSummary,
} from "../components/pipelines/PreviewDiffPanel";
import RunHistoryPanel from "../components/pipelines/RunHistoryPanel";
import StepEditor from "../components/pipelines/StepEditor";
import { DatasetBadges, LineageSummary } from "../components/pipelines/LineageBadge";
import { useActiveDataset } from "../services/activeDataset";
import { ApiError } from "../services/api";
import { getDatasetProfile, listDatasets } from "../services/datasetApi";
import {
  createPipeline,
  deletePipeline,
  getPipeline,
  getPipelineRun,
  ingestPipeline,
  listPipelineRuns,
  listPipelines,
  previewPipeline,
  runPipeline,
  updatePipeline,
} from "../services/pipelineApi";
import type { Dataset } from "../types/dataset";
import type {
  PipelineMode,
  PipelinePreviewResponse,
  PipelineRunDetail,
  PipelineRunListParams,
  PipelineRunResponse,
  PipelineRunSummary,
  PipelineStep,
  PipelineSummary,
} from "../types/pipeline";

type SourceKind = "dataset" | "upload";

interface Props {
  onOpenDatasets?: () => void;
}

const RUNS_PAGE_SIZE = 10;

export default function PipelinesPage({ onOpenDatasets }: Props) {
  const { setActiveDatasetId, reconcileDatasets } = useActiveDataset();

  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [pipelines, setPipelines] = useState<PipelineSummary[]>([]);
  const [loadingPipelines, setLoadingPipelines] = useState(true);

  // Builder state
  const [selectedPipelineId, setSelectedPipelineId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [sourceKind, setSourceKind] = useState<SourceKind>("dataset");
  const [sourceDatasetId, setSourceDatasetId] = useState("");
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [outputName, setOutputName] = useState("");
  const [mode, setMode] = useState<PipelineMode>("elt");
  const [steps, setSteps] = useState<PipelineStep[]>([]);
  const [availableColumns, setAvailableColumns] = useState<string[]>([]);

  // Feedback state
  const [status, setStatus] = useState("[READY]");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [executing, setExecuting] = useState(false);
  const [preview, setPreview] = useState<PipelinePreviewResponse | null>(null);
  const [lastRun, setLastRun] = useState<PipelineRunResponse | null>(null);

  // Run history state
  const [runs, setRuns] = useState<PipelineRunSummary[]>([]);
  const [runsTotal, setRunsTotal] = useState(0);
  const [runFilters, setRunFilters] = useState<PipelineRunListParams>({
    limit: RUNS_PAGE_SIZE,
    offset: 0,
  });
  const [loadingRuns, setLoadingRuns] = useState(true);
  const [selectedRun, setSelectedRun] = useState<PipelineRunDetail | null>(null);
  const [loadingRunDetail, setLoadingRunDetail] = useState(false);

  const loadDatasetsAndPipelines = useCallback(async () => {
    setLoadingPipelines(true);
    try {
      const [dsList, pipeList] = await Promise.all([
        listDatasets(),
        listPipelines(),
      ]);
      setDatasets(dsList);
      reconcileDatasets(dsList);
      setPipelines(pipeList);
      setSourceDatasetId((prev) =>
        prev && dsList.some((d) => d.id === prev) ? prev : (dsList[0]?.id ?? ""),
      );
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Failed to load pipelines or datasets.",
      );
    } finally {
      setLoadingPipelines(false);
    }
  }, [reconcileDatasets]);

  const loadRuns = useCallback(async (params: PipelineRunListParams) => {
    setLoadingRuns(true);
    try {
      const res = await listPipelineRuns({
        ...params,
        limit: params.limit ?? RUNS_PAGE_SIZE,
        offset: params.offset ?? 0,
      });
      setRuns(res.items);
      setRunsTotal(res.total);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to load run history.");
    } finally {
      setLoadingRuns(false);
    }
  }, []);

  useEffect(() => {
    void loadDatasetsAndPipelines();
  }, [loadDatasetsAndPipelines]);

  useEffect(() => {
    void loadRuns(runFilters);
  }, [loadRuns, runFilters]);

  useEffect(() => {
    if (sourceKind !== "dataset" || !sourceDatasetId) {
      setAvailableColumns([]);
      return;
    }
    let active = true;
    getDatasetProfile(sourceDatasetId)
      .then((profile) => {
        if (active) setAvailableColumns(profile.columns.map((c) => c.name));
      })
      .catch(() => {
        if (active) setAvailableColumns([]);
      });
    return () => {
      active = false;
    };
  }, [sourceKind, sourceDatasetId]);

  function resetToNew() {
    setSelectedPipelineId(null);
    setName("");
    setDescription("");
    setMode("elt");
    setSteps([]);
    setPreview(null);
    setLastRun(null);
    setError("");
    setStatus("[NEW PIPELINE]");
  }

  async function handleSelectPipeline(pipelineId: string) {
    setError("");
    setPreview(null);
    setLastRun(null);
    setStatus("[LOADING PIPELINE...]");
    try {
      const detail = await getPipeline(pipelineId);
      setSelectedPipelineId(detail.id);
      setName(detail.name);
      setDescription(detail.description ?? "");
      setMode(detail.default_mode);
      setSteps(detail.steps);
      if (detail.source_dataset_id) {
        setSourceKind("dataset");
        setSourceDatasetId(detail.source_dataset_id);
      }
      setStatus(`[LOADED] ${detail.name}`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to load pipeline.");
      setStatus("[ERROR]");
    }
  }

  async function handleDeletePipeline(pipeline: PipelineSummary) {
    if (!window.confirm(`Delete saved pipeline "${pipeline.name}"? Run history will be preserved.`)) {
      return;
    }
    setError("");
    try {
      await deletePipeline(pipeline.id);
      setPipelines((existing) => existing.filter((p) => p.id !== pipeline.id));
      if (selectedPipelineId === pipeline.id) {
        resetToNew();
      }
      setStatus("[PIPELINE DELETED]");
      void loadRuns(runFilters);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to delete pipeline.");
    }
  }

  async function handleSavePipeline() {
    const cleanName = name.trim();
    if (!cleanName) {
      setError("Pipeline name is required before saving.");
      return;
    }
    setSaving(true);
    setError("");
    setStatus("[SAVING...]");

    const boundSourceId =
      sourceKind === "dataset" && sourceDatasetId ? sourceDatasetId : null;

    try {
      if (selectedPipelineId) {
        const updated = await updatePipeline(selectedPipelineId, {
          name: cleanName,
          description: description.trim() || null,
          default_mode: mode,
          source_dataset_id: boundSourceId,
          steps,
        });
        setPipelines((existing) =>
          existing.map((p) => (p.id === updated.id ? updated : p)),
        );
        setStatus(`[UPDATED] ${updated.name}`);
      } else {
        const created = await createPipeline({
          name: cleanName,
          description: description.trim() || null,
          default_mode: mode,
          source_dataset_id: boundSourceId,
          steps,
        });
        setSelectedPipelineId(created.id);
        setPipelines((existing) => [created, ...existing]);
        setStatus(`[SAVED] ${created.name}`);
      }
    } catch (err: unknown) {
      setError(formatPipelineError(err, "Failed to save pipeline."));
      setStatus("[SAVE FAILED]");
    } finally {
      setSaving(false);
    }
  }

  async function handlePreview() {
    if (sourceKind !== "dataset" || !sourceDatasetId) {
      setError("Select an existing stored dataset to preview and validate.");
      return;
    }
    setPreviewing(true);
    setError("");
    setPreview(null);
    setStatus("[PREVIEWING...]");
    try {
      const res = await previewPipeline({
        dataset_id: sourceDatasetId,
        mode,
        steps,
      });
      setPreview(res);
      setStatus(
        res.warnings.length > 0
          ? "[PREVIEW READY WITH WARNINGS]"
          : "[PREVIEW VALID]",
      );
    } catch (err: unknown) {
      setError(formatPipelineError(err, "Preview failed."));
      setStatus("[PREVIEW FAILED]");
    } finally {
      setPreviewing(false);
    }
  }

  async function handleExecute() {
    setExecuting(true);
    setError("");
    setLastRun(null);
    setStatus("[EXECUTING...]");

    try {
      let response: PipelineRunResponse;
      if (sourceKind === "upload") {
        if (!uploadFile) {
          setError("Select a CSV file before running ingest.");
          setStatus("[READY]");
          return;
        }
        response = await ingestPipeline({
          file: uploadFile,
          mode,
          name: outputName.trim() || undefined,
          steps,
        });
      } else {
        if (!sourceDatasetId) {
          setError("Select a source dataset before running.");
          setStatus("[READY]");
          return;
        }
        // Backend requires exact XOR: pipeline_id OR steps.
        // Run with current inline steps so unsaved edits execute verbatim.
        response = await runPipeline({
          dataset_id: sourceDatasetId,
          mode,
          output_name: outputName.trim() || null,
          steps,
        });
      }

      setLastRun(response);
      setStatus(`[SUCCEEDED] ${response.output_dataset.filename} (${response.duration_ms} ms)`);
      const freshDatasets = await listDatasets();
      setDatasets(freshDatasets);
      void loadRuns(runFilters);
    } catch (err: unknown) {
      setError(formatPipelineError(err, "Pipeline execution failed."));
      setStatus("[EXECUTION FAILED]");
      void loadRuns(runFilters);
    } finally {
      setExecuting(false);
    }
  }

  async function handleSelectRun(runId: string) {
    setLoadingRunDetail(true);
    setError("");
    try {
      const detail = await getPipelineRun(runId);
      setSelectedRun(detail);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to load run details.");
    } finally {
      setLoadingRunDetail(false);
    }
  }

  function handleInspectDataset(datasetId: string) {
    setActiveDatasetId(datasetId);
    onOpenDatasets?.();
  }

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0] ?? null;
    if (file && !file.name.toLowerCase().endsWith(".csv")) {
      setError("Only CSV files are supported.");
      setUploadFile(null);
      event.target.value = "";
      return;
    }
    if (file && file.size > 10 * 1024 * 1024) {
      setError("Maximum CSV upload size is 10 MB.");
      setUploadFile(null);
      event.target.value = "";
      return;
    }
    setError("");
    setUploadFile(file);
  }

  const selectedDataset = datasets.find((d) => d.id === sourceDatasetId) ?? null;
  const busy = saving || previewing || executing;

  return (
    <div className="pipeline-workspace">
      <div className="workspace-status" role="status" aria-live="polite">
        {status}
      </div>

      {error && (
        <p className="inline-error" role="alert">
          [ERROR] {error}
        </p>
      )}

      <div className="pipeline-layout">
        <PipelineList
          pipelines={pipelines}
          selectedId={selectedPipelineId}
          loading={loadingPipelines}
          onSelect={(id) => void handleSelectPipeline(id)}
          onCreateNew={resetToNew}
          onDelete={(p) => void handleDeletePipeline(p)}
        />

        <div className="pipeline-main">
          {/* Step 1: Pipeline Identity */}
          <section className="nd-section pipeline-card">
            <div className="section-heading">
              <span>01 / PIPELINE DEFINITION</span>
              <span>{selectedPipelineId ? "EDITING SAVED" : "NEW DRAFT"}</span>
            </div>
            <div className="pipeline-meta-grid">
              <div className="step-field">
                <label htmlFor="pipeline-name">NAME</label>
                <input
                  id="pipeline-name"
                  value={name}
                  maxLength={120}
                  placeholder="e.g. Clean Sales Export"
                  disabled={busy}
                  onChange={(e) => setName(e.target.value)}
                />
              </div>
              <div className="step-field">
                <label htmlFor="pipeline-description">DESCRIPTION (optional)</label>
                <input
                  id="pipeline-description"
                  value={description}
                  maxLength={500}
                  placeholder="Short description of what this pipeline does"
                  disabled={busy}
                  onChange={(e) => setDescription(e.target.value)}
                />
              </div>
            </div>
            <div className="action-row">
              <button
                type="button"
                className="nd-outline"
                disabled={busy}
                onClick={() => void handleSavePipeline()}
              >
                {saving
                  ? "SAVING..."
                  : selectedPipelineId
                    ? "UPDATE PIPELINE"
                    : "SAVE PIPELINE"}
              </button>
            </div>
          </section>

          {/* Step 2: Source & Execution Mode */}
          <section className="nd-section pipeline-card">
            <div className="section-heading">
              <span>02 / SOURCE &amp; MODE</span>
              <span>{sourceKind === "upload" ? "INGEST" : "EXISTING DATASET"}</span>
            </div>

            <div className="source-kind-toggle" role="group" aria-label="Input source type">
              <button
                type="button"
                className={`nd-outline small-btn ${sourceKind === "dataset" ? "active" : ""}`}
                aria-pressed={sourceKind === "dataset"}
                onClick={() => {
                  setSourceKind("dataset");
                  setPreview(null);
                  setError("");
                }}
              >
                EXISTING DATASET
              </button>
              <button
                type="button"
                className={`nd-outline small-btn ${sourceKind === "upload" ? "active" : ""}`}
                aria-pressed={sourceKind === "upload"}
                onClick={() => {
                  setSourceKind("upload");
                  setPreview(null);
                  setError("");
                }}
              >
                NEW CSV UPLOAD
              </button>
            </div>

            {sourceKind === "dataset" ? (
              <div className="source-picker">
                <div className="step-field">
                  <label htmlFor="pipeline-source-dataset">SOURCE DATASET</label>
                  <select
                    id="pipeline-source-dataset"
                    value={sourceDatasetId}
                    disabled={busy || datasets.length === 0}
                    onChange={(e) => {
                      setSourceDatasetId(e.target.value);
                      setPreview(null);
                    }}
                  >
                    {datasets.length === 0 ? (
                      <option value="">No datasets stored yet</option>
                    ) : (
                      datasets.map((d) => (
                        <option key={d.id} value={d.id}>
                          {d.filename} ({d.row_count.toLocaleString()} rows)
                        </option>
                      ))
                    )}
                  </select>
                </div>

                {selectedDataset && (
                  <div className="source-meta">
                    <DatasetBadges dataset={selectedDataset} compact />
                    <LineageSummary
                      dataset={selectedDataset}
                      datasets={datasets}
                      onSelectDataset={(id) => {
                        setSourceDatasetId(id);
                        setPreview(null);
                      }}
                    />
                  </div>
                )}
              </div>
            ) : (
              <div className="step-field">
                <label htmlFor="pipeline-csv-file">CSV FILE (MAX 10 MB)</label>
                <input
                  id="pipeline-csv-file"
                  type="file"
                  accept=".csv,text/csv"
                  disabled={busy}
                  onChange={handleFileChange}
                />
                {uploadFile && (
                  <p className="meta-note">
                    SELECTED: {uploadFile.name} ({Math.ceil(uploadFile.size / 1024)} KB)
                  </p>
                )}
              </div>
            )}

            <div className="step-field">
              <label htmlFor="pipeline-output-name">OUTPUT DATASET NAME (optional)</label>
              <input
                id="pipeline-output-name"
                value={outputName}
                maxLength={255}
                placeholder="Defaults to source filename + mode"
                disabled={busy}
                onChange={(e) => setOutputName(e.target.value)}
              />
            </div>

            <ModeSelector value={mode} onChange={setMode} disabled={busy} />
          </section>

          {/* Step 3: Visual Transformation Editor */}
          <section className="nd-section pipeline-card">
            <StepEditor
              steps={steps}
              availableColumns={availableColumns}
              onChange={(nextSteps) => {
                setSteps(nextSteps);
                setPreview(null);
              }}
              disabled={busy}
            />
          </section>

          {/* Steps 4 & 5: Preview/Validate & Execute */}
          <section className="nd-section pipeline-card">
            <div className="section-heading">
              <span>04 / PREVIEW &amp; 05 / EXECUTE</span>
              <span>{mode.toUpperCase()}</span>
            </div>

            <div className="action-row">
              <button
                type="button"
                className="nd-outline"
                disabled={busy || sourceKind === "upload" || !sourceDatasetId}
                onClick={() => void handlePreview()}
              >
                {previewing ? "PREVIEWING..." : "PREVIEW & VALIDATE"}
              </button>

              <button
                type="button"
                className="nd-btn"
                disabled={
                  busy ||
                  (sourceKind === "dataset" ? !sourceDatasetId : !uploadFile)
                }
                onClick={() => void handleExecute()}
              >
                {executing
                  ? "EXECUTING..."
                  : sourceKind === "upload"
                    ? `INGEST VIA ${mode.toUpperCase()}`
                    : `RUN VIA ${mode.toUpperCase()}`}
              </button>
            </div>

            {sourceKind === "upload" && (
              <p className="meta-note">
                Dry-run preview is available for stored datasets only; new CSV uploads are validated during ingest.
              </p>
            )}

            {preview && <PreviewDiffPanel preview={preview} />}

            {lastRun && (
              <div className="run-result-card" role="status">
                <div className="section-heading">
                  <span>EXECUTION SUCCEEDED</span>
                  <span>{lastRun.duration_ms} MS</span>
                </div>
                <p>
                  Created <strong>{lastRun.output_dataset.filename}</strong> (
                  {lastRun.output_dataset.row_count.toLocaleString()} rows,{" "}
                  {lastRun.output_dataset.column_count} cols) via{" "}
                  {lastRun.mode.toUpperCase()}.
                </p>
                <div className="action-row">
                  <button
                    type="button"
                    className="nd-btn"
                    onClick={() => handleInspectDataset(lastRun.output_dataset.id)}
                  >
                    INSPECT OUTPUT DATASET
                  </button>
                  {lastRun.source_dataset_id && (
                    <button
                      type="button"
                      className="nd-outline"
                      onClick={() => handleInspectDataset(lastRun.source_dataset_id!)}
                    >
                      INSPECT SOURCE
                    </button>
                  )}
                </div>
                <ValidationReportSummary report={lastRun.validation_report} />
              </div>
            )}
          </section>

          {/* Step 6: Run History & Details */}
          <section className="nd-section pipeline-card">
            <RunHistoryPanel
              runs={runs}
              total={runsTotal}
              limit={runFilters.limit ?? RUNS_PAGE_SIZE}
              offset={runFilters.offset ?? 0}
              filters={runFilters}
              pipelines={pipelines}
              datasets={datasets}
              loading={loadingRuns}
              selectedRun={selectedRun}
              loadingDetail={loadingRunDetail}
              onFiltersChange={setRunFilters}
              onSelectRun={(id) => void handleSelectRun(id)}
              onInspectDataset={handleInspectDataset}
            />
          </section>
        </div>
      </div>
    </div>
  );
}

function formatPipelineError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    if (err.code === "storage_busy") {
      return "Storage is currently busy with another DuckDB operation. Please retry in a few seconds.";
    }
    return err.message;
  }
  return err instanceof Error ? err.message : fallback;
}
