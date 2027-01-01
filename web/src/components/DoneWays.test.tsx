import "@testing-library/jest-dom/vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { vi } from "vitest";
import { fakeApi, renderApp } from "../test-utils";
import words from "../wording/en.json";
import { DoneButton, DoneCheck } from "./DoneWays";

// The difference between a to-do's circle and Drop (S-3248): one pair of words, by pointer, by keyboard and for a screen reader.

const DONE = "Mark done: it's finished, and it counts";
const OFF = "No longer needed: kept in history, but doesn't count";
const tip = () => screen.queryByRole("tooltip");

test("the pointer resting on the circle says what the press means, and the button is still named for its to-do", async () => {
  const user = userEvent.setup();
  fakeApi({});
  renderApp(
    <>
      <button type="button">Beside</button>
      <DoneCheck text="Order the flowers" onClick={() => undefined} />
    </>,
  );
  const mark = screen.getByRole("button", { name: "Mark done: Order the flowers" });
  expect(tip()).toBeNull();
  // Resting on anything else says nothing; the first movement is how the page knows a pointer is in use.
  await user.click(screen.getByRole("button", { name: "Beside" }));
  expect(tip()).toBeNull();
  await user.hover(mark);
  expect(await screen.findByRole("tooltip")).toHaveTextContent(DONE);
  // One hint, never the browser's own beside it.
  expect(mark).not.toHaveAttribute("title");
  expect(mark).toHaveAccessibleName("Mark done: Order the flowers");
});

test("the keyboard reaching the circle says it too, as the button's description, and Enter and Space still press it once each", async () => {
  const user = userEvent.setup();
  const run = vi.fn();
  fakeApi({});
  renderApp(<DoneCheck text="Order the flowers" data-key="done" onClick={run} />);
  await user.tab();
  const mark = screen.getByRole("button", { name: "Mark done: Order the flowers" });
  expect(mark).toHaveFocus();
  expect(mark).toHaveAttribute("data-key", "done");
  await waitFor(() => expect(mark).toHaveAccessibleDescription(DONE));
  await user.keyboard("{Enter}");
  expect(run).toHaveBeenCalledTimes(1);
  await user.keyboard(" ");
  expect(run).toHaveBeenCalledTimes(2);
  // Escape puts the hint away without leaving the circle.
  await user.keyboard("{Escape}");
  await waitFor(() => expect(tip()).toBeNull());
  expect(mark).toHaveFocus();
});

test("a Done button says the same words, and keeps what it was already described by", async () => {
  const user = userEvent.setup();
  const run = vi.fn();
  fakeApi({});
  renderApp(
    <>
      <span id="about">Order the flowers</span>
      <DoneButton aria-describedby="about" onClick={run}>
        Done
      </DoneButton>
    </>,
  );
  const button = screen.getByRole("button", { name: "Done" });
  expect(button).toHaveAccessibleDescription("Order the flowers");
  await user.tab();
  await waitFor(() => expect(button).toHaveAccessibleDescription(`Order the flowers ${DONE}`));
  await user.click(button);
  expect(run).toHaveBeenCalledTimes(1);
});

test("the two ways answer each other, and the message after each says which it was", () => {
  const said = words as Record<string, string>;
  expect([said["todo.done_tip"], said["todo.drop_note"]]).toEqual([DONE, OFF]);
  expect(`Mark done: ${said["todo.done_note"][0].toLowerCase()}${said["todo.done_note"].slice(1)}`).toBe(DONE);
  expect(said["toast.action_done_named"]).toMatch(/^Marked done/);
  for (const key of ["toast.action_dropped", "toast.action_dropped_note"]) expect(said[key]).toMatch(/^Dropped as no longer needed\./);
});

// Every circle before a to-do comes from here, so no screen has a circle that says something else or nothing.
test("no screen draws a to-do's circle without the words", () => {
  const files = readdirSync(__dirname).filter((f) => f.endsWith(".tsx") && !f.endsWith(".test.tsx") && !["DoneWays.tsx", "StyleGuide.tsx"].includes(f));
  expect(files.filter((f) => /<RoundCheck\b/.test(readFileSync(join(__dirname, f), "utf8")))).toEqual([]);
  expect(files.filter((f) => /<DoneCheck\b/.test(readFileSync(join(__dirname, f), "utf8"))).sort()).toEqual(["OpenItems.tsx", "ScheduleEntry.tsx"]);
});
