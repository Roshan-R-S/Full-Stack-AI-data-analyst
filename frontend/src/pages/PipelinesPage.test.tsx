// @vitest-environment jsdom

import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import PipelinesPage from "./PipelinesPage";

function stubRoutes(handlers: Record<string, (init?: RequestInit) => Response>) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      const key = `${method} ${url}`;
      if (handlers[key]) return handlers[key](init);
      const basePath = url.split("?")[0];
      const baseKey = `${method} ${basePath}`;
      if (handlers[baseKey]) return handlers[baseKey](init);
      return new Response(JSON.stringify({ detail: `Unhandled ${key}` }), { status: 404 });
    }),
  );
}

const sampleDataset = {
  id: "ds-1",
  filename: "sales.csv",
  row_count: 12,
  column_count: 2,
  uploaded_at: "2026-12-20T00:00:00Z",
  layer: "raw",
  storage_backend: "csv",
  storage_status: "ok",
  parent_dataset_id: null,
  pipeline_run_id: null,
  ingestion_mode: "raw",
};

const sampleReport = {
  rows_in: 12,
  rows_out: 10,
  rows_dropped: 2,
  nulls_before: 1,
  nulls_after: 0,
  duplicates_removed: 2,
  cast_errors_total: 0,
  steps: [],
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("PipelinesPage", () => {
  it("supports CRUD, preview warnings/truncation, execution, and run details", async () => {
    const user = userEvent.setup();
    const onOpenDatasets = vi.fn();

    stubRoutes({
      "GET /api/v1/datasets": () =>
        new Response(JSON.stringify([sampleDataset]), { status: 200 }),
      "GET /api/v1/datasets/ds-1/profile": () =>
        new Response(
          JSON.stringify({
            dataset_id: "ds-1",
            row_count: 12,
            column_count: 2,
            missing_cells: 0,
            duplicate_rows: 0,
            columns: [
              { name: "Customer", dtype: "object", missing: 0, unique: 10 },
              { name: "Amount", dtype: "object", missing: 0, unique: 10 },
            ],
          }),
          { status: 200 },
        ),
      "GET /api/v1/pipelines": () => new Response(JSON.stringify([]), { status: 200 }),
      "POST /api/v1/pipelines": () =>
        new Response(
          JSON.stringify({
            id: "pipe-1",
            name: "Clean Sales",
            description: null,
            default_mode: "etl",
            source_dataset_id: "ds-1",
            step_count: 0,
            steps: [],
            recent_runs: [],
            created_at: "2026-12-20T00:00:00Z",
            updated_at: "2026-12-20T00:00:00Z",
          }),
          { status: 201 },
        ),
      "POST /api/v1/pipelines/preview": () =>
        new Response(
          JSON.stringify({
            dataset_id: "ds-1",
            mode: "etl",
            sample_limited: true,
            sampled_rows: 10,
            total_rows: 12,
            preview_truncated: true,
            before_columns: [{ name: "Customer", dtype: "string" }],
            after_columns: [{ name: "Customer", dtype: "string" }],
            before_rows: [{ Customer: " Alice " }],
            after_rows: [],
            validation_report: { ...sampleReport, rows_out: 0, rows_dropped: 12 },
            warnings: ["Sample produced 0 rows."],
          }),
          { status: 200 },
        ),
      "POST /api/v1/pipelines/run": () =>
        new Response(
          JSON.stringify({
            run_id: "run-1",
            pipeline_id: null,
            mode: "etl",
            status: "succeeded",
            source_dataset_id: "ds-1",
            output_dataset: {
              ...sampleDataset,
              id: "ds-2",
              filename: "sales_clean",
              layer: "processed",
              storage_backend: "duckdb",
              parent_dataset_id: "ds-1",
              pipeline_run_id: "run-1",
              ingestion_mode: "etl",
            },
            duration_ms: 45,
            validation_report: sampleReport,
          }),
          { status: 201 },
        ),
      "GET /api/v1/pipelines/runs": () =>
        new Response(
          JSON.stringify({
            items: [
              {
                id: "run-1",
                pipeline_id: null,
                source_dataset_id: "ds-1",
                output_dataset_id: "ds-2",
                source_dataset_available: true,
                output_dataset_available: true,
                mode: "etl",
                status: "succeeded",
                rows_in: 12,
                rows_out: 10,
                duration_ms: 45,
                error_message: null,
                started_at: "2026-12-20T00:00:00Z",
                finished_at: "2026-12-20T00:00:01Z",
              },
            ],
            total: 1,
            limit: 10,
            offset: 0,
          }),
          { status: 200 },
        ),
      "GET /api/v1/pipelines/runs/run-1": () =>
        new Response(
          JSON.stringify({
            id: "run-1",
            pipeline_id: null,
            source_dataset_id: "ds-1",
            output_dataset_id: "ds-2",
            source_dataset_available: true,
            output_dataset_available: true,
            mode: "etl",
            status: "succeeded",
            rows_in: 12,
            rows_out: 10,
            duration_ms: 45,
            error_message: null,
            started_at: "2026-12-20T00:00:00Z",
            finished_at: "2026-12-20T00:00:01Z",
            steps: [],
            validation_report: sampleReport,
          }),
          { status: 200 },
        ),
    });

    render(<PipelinesPage onOpenDatasets={onOpenDatasets} />);

    // Wait for datasets to load.
    await waitFor(() => {
      expect(
        screen.getByRole("option", { name: /sales\.csv \(12 rows\)/i }),
      ).toBeTruthy();
    });

    // Switch mode to ETL and save pipeline.
    await user.click(screen.getByLabelText(/ETL \/ PANDAS/i));
    await user.type(screen.getByLabelText("NAME"), "Clean Sales");
    await user.click(screen.getByRole("button", { name: "SAVE PIPELINE" }));

    await waitFor(() => {
      expect(screen.getByText(/\[SAVED\] Clean Sales/)).toBeTruthy();
    });

    // Preview shows sample-limited, truncated, and 0-row warning.
    await user.click(screen.getByRole("button", { name: "PREVIEW & VALIDATE" }));
    await waitFor(() => {
      expect(screen.getByText(/\[SAMPLE LIMITED\]/)).toBeTruthy();
      expect(screen.getByText(/\[TRUNCATED\]/)).toBeTruthy();
      expect(screen.getByText(/Sample produced 0 rows\./)).toBeTruthy();
    });

    // Run pipeline via ETL and inspect result.
    await user.click(screen.getByRole("button", { name: "RUN VIA ETL" }));
    await waitFor(() => {
      expect(screen.getByText(/EXECUTION SUCCEEDED/)).toBeTruthy();
    });

    // Inspect run detail and navigate to datasets.
    await user.click(screen.getByRole("button", { name: "DETAILS" }));
    await waitFor(() => {
      expect(screen.getByText(/RUN DETAIL \/ run-1/)).toBeTruthy();
    });

    await user.click(
      screen.getAllByRole("button", { name: "INSPECT OUTPUT DATASET" })[0],
    );
    expect(onOpenDatasets).toHaveBeenCalledTimes(1);
  });

  it("disables preview in new CSV upload mode and surfaces structured 409 storage_busy", async () => {
    const user = userEvent.setup();
    stubRoutes({
      "GET /api/v1/datasets": () =>
        new Response(JSON.stringify([sampleDataset]), { status: 200 }),
      "GET /api/v1/datasets/ds-1/profile": () =>
        new Response(
          JSON.stringify({
            dataset_id: "ds-1",
            row_count: 12,
            column_count: 2,
            missing_cells: 0,
            duplicate_rows: 0,
            columns: [],
          }),
          { status: 200 },
        ),
      "GET /api/v1/pipelines": () => new Response(JSON.stringify([]), { status: 200 }),
      "GET /api/v1/pipelines/runs": () =>
        new Response(
          JSON.stringify({ items: [], total: 0, limit: 10, offset: 0 }),
          { status: 200 },
        ),
      "POST /api/v1/pipelines/ingest": () =>
        new Response(
          JSON.stringify({
            detail: "Another DuckDB operation is in progress. Please retry.",
            code: "storage_busy",
          }),
          { status: 409, headers: { "Retry-After": "2" } },
        ),
    });

    render(<PipelinesPage />);

    await user.click(screen.getByRole("button", { name: "NEW CSV UPLOAD" }));
    expect(
      (screen.getByRole("button", { name: "PREVIEW & VALIDATE" }) as HTMLButtonElement).disabled,
    ).toBe(true);

    const fileInput = screen.getByLabelText(/CSV FILE/i);
    const csv = new File(["a,b\n1,2\n"], "incoming.csv", { type: "text/csv" });
    await user.upload(fileInput, csv);

    await user.click(screen.getByRole("button", { name: "INGEST VIA ELT" }));
    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toMatch(/busy/i);
    });
  });
});
