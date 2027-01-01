import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { RestartProvider } from "../lib/restart";
import { fakeApi, renderApp, statusFixture, type Routes } from "../test-utils";
import { Today } from "./Today";

type Line = S["QueueLineView"];

const line = (kind: Line["kind"], over: Partial<Line> = {}): Line => ({
  key: kind,
  group: kind === "stale" ? "review" : "risk",
  kind,
  count: 1,
  untrusted: false,
  unpriced: 0,
  actions: [],
  questions: [],
  outcome: {},
  ...over,
});

function show(lines: Line[], extra: Routes = {}) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  const calls = fakeApi({
    "GET today/queue": () => lines,
    "GET changes": () => [],
    "GET followups": () => [],
    "GET plugin-today": () => [],
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET stages/requests": () => [],
    "GET today/agenda": () => [],
    "GET today/todo": () => [],
    "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0 }),
    "GET watch": () => [],
    "GET projects": () => [],
    "GET people": () => [],
    "GET status": () => statusFixture({}, { assistant: { last_run_at: "2026-10-20T08:00:00Z" } }),
    "GET runtime-config": () => ({ instance: null }),
    "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [] }),
    "POST suggestions/not-now/SIG-1/undo": () => ({ ok: "SIG-1" }),
    ...extra,
  });
  const onOpenRecord = vi.fn();
  renderApp(
    <RestartProvider hellos={1}>
      <Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={onOpenRecord} />
    </RestartProvider>,
  );
  return { calls, onOpenRecord };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

const row = (kind: string) => document.querySelector<HTMLElement>(`[data-queue-line="${kind}"]`)!;

const same = line("same", {
  key: "same:EVT-3",
  group: "decide",
  text: "Holiday Lights Tour",
  other: "Holiday Lights Tour",
  entry: "EVT-3",
  due: "2026-10-27",
});

test("an entry made from a mail that looks like a calendar event is one line asking whether they are the same, with Same as the one main button", async () => {
  show([same]);
  expect(await screen.findByText(/^Are these the same\? Holiday Lights Tour and Holiday Lights Tour, /)).toBeInTheDocument();
  const found = row("same");
  expect(within(found).getByRole("button", { name: "Different" })).toBeInTheDocument();
  expect(within(found).getAllByRole("button").filter((b) => b.getAttribute("data-variant") === "primary")).toHaveLength(1);
  expect(within(found).getByRole("button", { name: "Same" })).toBeInTheDocument();
});

const MADE_FROM = [
  ["mail", "the message “Your tour is booked”"],
  ["note", "your note “Your tour is booked”"],
  ["handed", "“Your tour is booked”, which you handed in"],
  [undefined, "something that came in"],
] as const;

test.each(MADE_FROM)("the line names what the entry was really made from, and the calendar the other is in (S-2990): %s", async (state, made) => {
  show([{ ...same, state: state as never, subject: state ? "Your tour is booked" : null, other_source_name: "Studio calendar" }]);
  expect(await screen.findByText(new RegExp(`^One was made from ${made}, the other is in Studio calendar\\. Same makes them one entry`))).toBeInTheDocument();
});

test("Same makes them one entry at once, and Undo takes it back", async () => {
  const user = userEvent.setup();
  const { calls } = show([same], { "POST events/EVT-3/same": () => ({ changeset: "CS-1" }) });
  await user.click(await screen.findByRole("button", { name: "Same" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST events/EVT-3/same")).toBe(true));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("Different keeps both, and Undo asks again", async () => {
  const user = userEvent.setup();
  const { calls } = show([same], { "POST events/EVT-3/not-same": () => ({ signal: "SIG-1" }) });
  await user.click(await screen.findByRole("button", { name: "Different" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST events/EVT-3/not-same")).toBe(true));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST suggestions/not-now/SIG-1/undo")).toBe(true));
});

test("a clash of more than two says how many things overlap and gives the minutes of the two it names", async () => {
  show([
    line("clash", {
      key: "clash:a",
      group: "risk",
      count: 3,
      text: "Planning",
      other: "Review",
      state: "overlap",
      minutes: 30,
      due: "2026-10-27",
      starts: "2026-10-27T09:00:00+00:00",
      ends: "2026-10-27T10:00:00+00:00",
      other_starts: "2026-10-27T09:30:00+00:00",
      other_ends: "2026-10-27T10:30:00+00:00",
    }),
  ]);
  expect(await screen.findByText(/^Clash: 3 things overlap · /)).toBeInTheDocument();
  expect(screen.queryByText(/meetings overlap/)).toBeNull();
  expect(await screen.findByText("Planning and Review overlap by 30 minutes")).toBeInTheDocument();
});
