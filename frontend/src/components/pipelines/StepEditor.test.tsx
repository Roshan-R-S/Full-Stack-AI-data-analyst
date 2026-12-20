// @vitest-environment jsdom

import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it } from "vitest";

import StepEditor from "./StepEditor";
import type { PipelineStep } from "../../types/pipeline";

afterEach(cleanup);

function Harness({ initial = [] }: { initial?: PipelineStep[] }) {
  const [steps, setSteps] = useState<PipelineStep[]>(initial);
  return (
    <div>
      <StepEditor
        steps={steps}
        availableColumns={["ID", "CustomerName", "Amount"]}
        onChange={setSteps}
      />
      <pre data-testid="steps-json">{JSON.stringify(steps)}</pre>
    </div>
  );
}

describe("StepEditor", () => {
  it("supports adding all eight transformation types", async () => {
    const user = userEvent.setup();
    render(<Harness />);

    const select = screen.getByLabelText("Transformation step type");
    const addBtn = screen.getByRole("button", { name: /add step/i });

    const allTypes = [
      "trim_strings",
      "drop_nulls",
      "fill_nulls",
      "deduplicate",
      "cast_type",
      "rename_columns",
      "drop_columns",
      "filter_rows",
    ];

    for (const type of allTypes) {
      await user.selectOptions(select, type);
      await user.click(addBtn);
    }

    const parsed = JSON.parse(
      screen.getByTestId("steps-json").textContent || "[]",
    ) as PipelineStep[];
    expect(parsed.map((s) => s.step_type)).toEqual(allTypes);
    expect(screen.getByText("8 / 25 STEPS")).toBeTruthy();
  });

  it("reorders and removes steps via accessible buttons", async () => {
    const user = userEvent.setup();
    render(
      <Harness
        initial={[
          { step_type: "trim_strings", columns: ["CustomerName"], case: "lower" },
          { step_type: "drop_columns", columns: ["ID"] },
        ]}
      />,
    );

    await user.click(screen.getByRole("button", { name: "Move step 2 up" }));
    let parsed = JSON.parse(
      screen.getByTestId("steps-json").textContent || "[]",
    ) as PipelineStep[];
    expect(parsed.map((s) => s.step_type)).toEqual([
      "drop_columns",
      "trim_strings",
    ]);

    await user.click(screen.getByRole("button", { name: "Remove step 1" }));
    parsed = JSON.parse(
      screen.getByTestId("steps-json").textContent || "[]",
    ) as PipelineStep[];
    expect(parsed).toHaveLength(1);
    expect(parsed[0].step_type).toBe("trim_strings");
  });

  it("serializes strict scalar types for fill_nulls and filter_rows in list", async () => {
    const user = userEvent.setup();
    render(
      <Harness
        initial={[
          { step_type: "fill_nulls", column: "Amount", value: "" },
          {
            step_type: "filter_rows",
            filter: { column: "ID", operator: "eq", value: "001" },
          },
        ]}
      />,
    );

    await user.selectOptions(screen.getByLabelText("FILL TYPE"), "int");
    const fillVal = screen.getByLabelText("FILL VALUE");
    await user.clear(fillVal);
    await user.type(fillVal, "42");

    await user.selectOptions(screen.getByLabelText("OPERATOR"), "in");
    const listInput = screen.getByLabelText(/values \(comma-separated/i);
    await user.clear(listInput);
    await user.type(listInput, "001, 002");

    const parsed = JSON.parse(
      screen.getByTestId("steps-json").textContent || "[]",
    ) as PipelineStep[];
    expect(parsed[0]).toEqual({ step_type: "fill_nulls", column: "Amount", value: 42 });
    expect(parsed[1]).toEqual({
      step_type: "filter_rows",
      filter: { column: "ID", operator: "in", value: ["001", "002"] },
    });
  });

  it("disables adding steps once the 25-step limit is reached", () => {
    const twentyFive: PipelineStep[] = Array.from({ length: 25 }, () => ({
      step_type: "trim_strings",
      columns: ["ID"],
      case: "none",
    }));
    render(<Harness initial={twentyFive} />);
    expect(screen.getByText("25 / 25 STEPS")).toBeTruthy();
    expect(
      (screen.getByRole("button", { name: /add step/i }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });
});
