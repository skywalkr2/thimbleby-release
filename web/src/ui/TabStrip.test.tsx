import "@testing-library/jest-dom/vitest";
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { TabStrip } from "./TabStrip";

test("a tab with a count and a note what is new is read out with both, so the count is never lost to a screen reader", () => {
  render(
    <TabStrip
      label="Lists"
      options={[
        { value: "a", label: "Set aside", count: 2, note: "1 new" },
        { value: "b", label: "Read", count: 4 },
      ]}
      value="b"
      onChange={() => {}}
    />,
  );
  expect(screen.getByRole("button", { name: "Set aside, 2, 1 new" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Read 4" })).toBeInTheDocument();
});
