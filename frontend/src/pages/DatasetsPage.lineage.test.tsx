// @vitest-environment jsdom

import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setActiveDatasetId } from "../services/activeDataset";
import DatasetsPage from "./DatasetsPage";

const rootDataset = {
  id: "ds-root",
  filename: "root.csv",
  row_count: 10,
  column_count: 2,
  uploaded_at: "2026-12-20T00:00:00Z",
  layer: "raw",
  storage_backend: "csv+duckdb",
  storage_status: "ok",
  parent_dataset_id: null,
  pipeline_run_id: null,
  ingestion_mode: "elt",
};

const childDataset = {
  id: "ds-child",
  filename: "child_clean",
  row_count: 8,
  column_count: 2,
  uploaded_at: "2026-12-20T00:01:00Z",
  layer: "processed",
  storage_backend: "duckdb",
  storage_status: "ok",
  parent_dataset_id: "ds-root",
  pipeline_run_id: "run-1",
  ingestion_mode: "elt",
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("DatasetsPage lineage and deletion safeguards", () => {
  it("shows lineage badges and requires explicit confirmation before cascade delete", async () => {
    const user = userEvent.setup();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    setActiveDatasetId("ds-root");

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "GET" && url === "/api/v1/datasets") {
        return new Response(JSON.stringify([rootDataset, childDataset]), { status: 200 });
      }
      if (method === "GET" && url.includes("/preview")) {
        return new Response(
          JSON.stringify({
            dataset_id: "ds-root",
            page: 1,
            page_size: 20,
            total_rows: 1,
            columns: ["a"],
            rows: [{ a: "1" }],
          }),
          { status: 200 },
        );
      }
      if (method === "GET" && url.includes("/profile")) {
        return new Response(
          JSON.stringify({
            dataset_id: "ds-root",
            row_count: 10,
            column_count: 2,
            missing_cells: 0,
            duplicate_rows: 0,
            columns: [{ name: "a", dtype: "object", missing: 0, unique: 1 }],
          }),
          { status: 200 },
        );
      }
      if (method === "DELETE" && url === "/api/v1/datasets/ds-root") {
        return new Response(
          JSON.stringify({
            detail: "Dataset has dependent processed datasets. Pass cascade=true to delete them.",
            code: "has_dependents",
            dependents: [
              { id: "ds-child", filename: "child_clean", layer: "processed", depth: 1 },
            ],
            dependent_counts: { datasets: 1, conversations: 2, saved_analyses: 1 },
          }),
          { status: 409 },
        );
      }
      if (method === "DELETE" && url === "/api/v1/datasets/ds-root?cascade=true") {
        return new Response(null, { status: 204 });
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DatasetsPage />);

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "root.csv" })).toBeTruthy();
    });
    expect(screen.getAllByText("CSV+DUCKDB").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("PROCESSED").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByLabelText("Dataset lineage").textContent).toContain("child_clean");

    // First delete attempt returns 409 has_dependents -> does NOT auto-cascade.
    await user.click(screen.getByRole("button", { name: "DELETE" }));
    await waitFor(() => {
      expect(screen.getByRole("alertdialog")).toBeTruthy();
    });
    expect(screen.getByRole("alertdialog").textContent).toContain("2 conversation(s)");
    expect(screen.getByRole("alertdialog").textContent).toContain("1 saved analysis(es)");
    expect(
      fetchMock.mock.calls.some(([u]) => String(u).includes("cascade=true")),
    ).toBe(false);

    // Explicit second action triggers cascade=true.
    await user.click(screen.getByRole("button", { name: "CASCADE DELETE ALL" }));
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([u]) => String(u) === "/api/v1/datasets/ds-root?cascade=true"),
      ).toBe(true);
    });
  });

  it("displays repair_required alert cleanly without deleting", async () => {
    const user = userEvent.setup();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    setActiveDatasetId("ds-broken");

    const broken = { ...rootDataset, id: "ds-broken", filename: "broken.csv", storage_status: "invalid_table_ref" };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (method === "GET" && url === "/api/v1/datasets") {
          return new Response(JSON.stringify([broken]), { status: 200 });
        }
        if (method === "GET" && url.includes("/preview")) {
          return new Response(JSON.stringify({ dataset_id: "ds-broken", page: 1, page_size: 20, total_rows: 0, columns: [], rows: [] }), { status: 200 });
        }
        if (method === "GET" && url.includes("/profile")) {
          return new Response(JSON.stringify({ dataset_id: "ds-broken", row_count: 0, column_count: 0, missing_cells: 0, duplicate_rows: 0, columns: [] }), { status: 200 });
        }
        if (method === "DELETE") {
          return new Response(
            JSON.stringify({
              detail: "Dataset storage state requires repair before deletion.",
              code: "repair_required",
              dataset_ids: ["ds-broken"],
            }),
            { status: 409 },
          );
        }
        return new Response("{}", { status: 404 });
      }),
    );

    render(<DatasetsPage />);
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "broken.csv" })).toBeTruthy();
    });
    expect(screen.getAllByText("INVALID_TABLE_REF").length).toBeGreaterThanOrEqual(1);

    await user.click(screen.getByRole("button", { name: "DELETE" }));
    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toContain("REPAIR REQUIRED");
      expect(screen.getByRole("alert").textContent).toContain("ds-broken");
    });
  });
});
