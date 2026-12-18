import "@testing-library/jest-dom/vitest";
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { snapshotOf } from "./test-utils";

test("a list that never opens fails with its own message inside the test's budget", async () => {
  render(<button aria-haspopup="listbox" aria-expanded="false" aria-controls="never-drawn">Calendar</button>);
  await expect(snapshotOf(screen.getByRole("button", { name: "Calendar" }))).rejects.toThrow("The list did not open.");
});
