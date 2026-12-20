import { apiJson } from "./api";
import type {
  PipelineCreateRequest,
  PipelineDetail,
  PipelineIngestInput,
  PipelinePreviewRequest,
  PipelinePreviewResponse,
  PipelineRunDetail,
  PipelineRunListParams,
  PipelineRunListResponse,
  PipelineRunRequest,
  PipelineRunResponse,
  PipelineSummary,
  PipelineUpdateRequest,
} from "../types/pipeline";

export function listPipelines(): Promise<PipelineSummary[]> {
  return apiJson<PipelineSummary[]>("/pipelines");
}

export function getPipeline(pipelineId: string): Promise<PipelineDetail> {
  return apiJson<PipelineDetail>(
    `/pipelines/${encodeURIComponent(pipelineId)}`,
  );
}

export function createPipeline(
  request: PipelineCreateRequest,
): Promise<PipelineDetail> {
  return apiJson<PipelineDetail>("/pipelines", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
}

export function updatePipeline(
  pipelineId: string,
  request: PipelineUpdateRequest,
): Promise<PipelineDetail> {
  return apiJson<PipelineDetail>(
    `/pipelines/${encodeURIComponent(pipelineId)}`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    },
  );
}

export function deletePipeline(pipelineId: string): Promise<void> {
  return apiJson<void>(`/pipelines/${encodeURIComponent(pipelineId)}`, {
    method: "DELETE",
  });
}

export function previewPipeline(
  request: PipelinePreviewRequest,
): Promise<PipelinePreviewResponse> {
  return apiJson<PipelinePreviewResponse>("/pipelines/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
}

export function runPipeline(
  request: PipelineRunRequest,
): Promise<PipelineRunResponse> {
  return apiJson<PipelineRunResponse>("/pipelines/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
}

export function ingestPipeline(
  input: PipelineIngestInput,
): Promise<PipelineRunResponse> {
  const form = new FormData();
  form.append("file", input.file);
  form.append("mode", input.mode);
  if (input.name && input.name.trim()) {
    form.append("name", input.name.trim());
  }
  form.append("steps_json", JSON.stringify(input.steps));

  return apiJson<PipelineRunResponse>("/pipelines/ingest", {
    method: "POST",
    body: form,
  });
}

export function listPipelineRuns(
  params: PipelineRunListParams = {},
): Promise<PipelineRunListResponse> {
  const search = new URLSearchParams();
  if (params.pipeline_id) search.set("pipeline_id", params.pipeline_id);
  if (params.dataset_id) search.set("dataset_id", params.dataset_id);
  if (params.mode) search.set("mode", params.mode);
  if (params.status) search.set("status", params.status);
  if (params.limit !== undefined) search.set("limit", String(params.limit));
  if (params.offset !== undefined) search.set("offset", String(params.offset));
  const query = search.toString();
  return apiJson<PipelineRunListResponse>(
    query ? `/pipelines/runs?${query}` : "/pipelines/runs",
  );
}

export function getPipelineRun(runId: string): Promise<PipelineRunDetail> {
  return apiJson<PipelineRunDetail>(
    `/pipelines/runs/${encodeURIComponent(runId)}`,
  );
}
