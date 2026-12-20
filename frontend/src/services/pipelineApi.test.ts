import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "./api";
import { deleteDataset } from "./datasetApi";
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
} from "./pipelineApi";

function mockJson(body: unknown, status = 200, headers: Record<string, string> = {}) {
  const fn = vi.fn().mockResolvedValue(
    new Response(status === 204 ? null : JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json", ...headers },
    }),
  );
  vi.stubGlobal("fetch", fn);
  return fn;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("pipelineApi", () => {
  it("calls all CRUD endpoints with exact paths and methods", async () => {
    const fetchMock = mockJson([]);
    await listPipelines();
    expect(fetchMock).toHaveBeenCalledWith("/api/v1/pipelines", undefined);

    const createReq = {
      name: "Clean",
      default_mode: "elt" as const,
      steps: [],
    };
    mockJson({ id: "p1", ...createReq, description: null, source_dataset_id: null, step_count: 0, created_at: "", updated_at: "", recent_runs: [] }, 201);
    await createPipeline(createReq);
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe("/api/v1/pipelines");
    expect(vi.mocked(fetch).mock.calls[0][1]?.method).toBe("POST");

    mockJson({ id: "p1" });
    await getPipeline("p1");
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe("/api/v1/pipelines/p1");

    mockJson({ id: "p1" });
    await updatePipeline("p1", {
      name: "Clean v2",
      description: null,
      default_mode: "etl",
      source_dataset_id: null,
      steps: [],
    });
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe("/api/v1/pipelines/p1");
    expect(vi.mocked(fetch).mock.calls[0][1]?.method).toBe("PUT");

    mockJson(null, 204);
    await deletePipeline("p1");
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe("/api/v1/pipelines/p1");
    expect(vi.mocked(fetch).mock.calls[0][1]?.method).toBe("DELETE");
  });

  it("calls preview, run, ingest, runs list, and run detail", async () => {
    mockJson({ dataset_id: "d1" });
    await previewPipeline({ dataset_id: "d1", mode: "elt", steps: [] });
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe("/api/v1/pipelines/preview");

    mockJson({ run_id: "r1" }, 201);
    await runPipeline({ dataset_id: "d1", mode: "etl", steps: [] });
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe("/api/v1/pipelines/run");

    const file = new File(["a,b\n1,2\n"], "test.csv", { type: "text/csv" });
    mockJson({ run_id: "r2" }, 201);
    await ingestPipeline({ file, mode: "elt", name: "out", steps: [] });
    const [ingestUrl, ingestOpts] = vi.mocked(fetch).mock.calls[0];
    expect(ingestUrl).toBe("/api/v1/pipelines/ingest");
    expect(ingestOpts?.body).toBeInstanceOf(FormData);
    const form = ingestOpts?.body as FormData;
    expect(form.get("mode")).toBe("elt");
    expect(form.get("name")).toBe("out");
    expect(form.get("steps_json")).toBe("[]");

    mockJson({ items: [], total: 0, limit: 10, offset: 0 });
    await listPipelineRuns({ dataset_id: "d1", mode: "elt", status: "succeeded", limit: 10, offset: 20 });
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe(
      "/api/v1/pipelines/runs?dataset_id=d1&mode=elt&status=succeeded&limit=10&offset=20",
    );

    mockJson({ id: "r1" });
    await getPipelineRun("r1");
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe("/api/v1/pipelines/runs/r1");
  });

  it("preserves top-level structured 409 payload and code on ApiError", async () => {
    mockJson(
      {
        detail: "Dataset has dependent processed datasets.",
        code: "has_dependents",
        dependents: [{ id: "b1", filename: "stage_b", layer: "processed", depth: 1 }],
        dependent_counts: { datasets: 1, conversations: 2, saved_analyses: 0 },
      },
      409,
    );

    let caught: unknown;
    try {
      await deleteDataset("a1");
    } catch (err) {
      caught = err;
    }

    expect(caught).toBeInstanceOf(ApiError);
    const apiErr = caught as ApiError;
    expect(apiErr.status).toBe(409);
    expect(apiErr.code).toBe("has_dependents");
    expect(apiErr.message).toContain("dependent processed datasets");
    expect(apiErr.payload?.dependent_counts).toEqual({
      datasets: 1,
      conversations: 2,
      saved_analyses: 0,
    });
  });

  it("passes cascade=true query param when deleting with cascade", async () => {
    const fetchMock = mockJson(null, 204);
    await deleteDataset("a1", true);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/datasets/a1?cascade=true",
      { method: "DELETE" },
    );
  });
});
