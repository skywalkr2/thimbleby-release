import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, renderApp } from "../test-utils";
import { Stages } from "./Stages";
import { StageTodayRows, useStageToday } from "./StageToday";
import { WhatChanged } from "./WhatChanged";

/** The rows Today adds for stages, on their own. */
function StageRowsOnToday() {
  const today = useStageToday();
  return (
    <ol>
      <StageTodayRows today={today} />
    </ol>
  );
}

const stages = [
  { id: "first", label: "First step" },
  { id: "second", label: "Second step" },
  { id: "third", label: "Third step" },
];

function view(id: string, title: string, extra: Partial<S["StageView"]> = {}): S["StageView"] {
  return {
    record: { kind: "project", id },
    title,
    version: 3,
    current: "second",
    current_label: "Second step",
    next: stages[2],
    stages,
    checks: [],
    ready: true,
    ...extra,
  };
}

const ready = view("A-1", "Alpha item");
const blocked = view("A-2", "Beta item", {
  current: "first",
  current_label: "First step",
  next: stages[1],
  ready: false,
  checks: [
    { id: "one", passed: false, reason: "Add the missing text first." },
    { id: "two", passed: true, reason: "Already fine." },
  ],
});
const fresh = view("A-3", "Gamma item", { current: null, current_label: null, next: stages[0] });

function request(extra: Partial<S["StageRequestView"]> = {}): S["StageRequestView"] {
  return {
    id: "R-1",
    version: 2,
    task: "notes",
    state: "needs_you",
    approval: "required",
    waiting: "Waiting for you to start it.",
    stage_start: { kind: "project", record: "A-1", stage: "second", changeset: "CS-1" },
    ...extra,
  };
}

// These tests are about the list; the board has its own (StagesBoard.test.tsx).
beforeEach(() => window.localStorage.setItem("stages.view", "list"));
afterEach(() => window.localStorage.clear());

const row = (title: string) => screen.getByRole("listitem", { name: title });

test("a ready item shows where it is and one action to move on, and moving offers Undo", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET stages/records": () => [ready, blocked, fresh],
    "GET stages/requests": () => [],
    "POST stages/move": () => ({ changeset: "CS-9", stages: ready }),
    "POST changesets/CS-9/undo": () => ({ restored: [{ kind: "project", id: "A-1" }], skipped: [] }),
  });
  renderApp(<Stages />);
  const alpha = await screen.findByRole("listitem", { name: "Alpha item" });
  expect(within(alpha).getByText("Second step")).toBeInTheDocument();
  expect(within(alpha).getByText("Can move to Third step")).toBeInTheDocument();
  expect(within(row("Gamma item")).getByText("No stage yet")).toBeInTheDocument();
  await user.click(within(alpha).getByRole("button", { name: "Move to Third step" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST stages/move")?.body).toEqual({
      record: ready.record,
      to: "third",
      read_version: 3,
    }),
  );
  expect(await screen.findByText("Moved Alpha item to Third step.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.map((c) => c.route)).toContain("POST changesets/CS-9/undo"));
});

test("a blocked item lists each failed check and has no move button", async () => {
  fakeApi({ "GET stages/records": () => [blocked], "GET stages/requests": () => [] });
  renderApp(<Stages />);
  const beta = await screen.findByRole("listitem", { name: "Beta item" });
  expect(within(beta).getByText("Can't move to Second step yet")).toBeInTheDocument();
  expect(within(beta).getByText("Before it can move to Second step:")).toBeInTheDocument();
  expect(within(beta).getByText("Add the missing text first.")).toBeInTheDocument();
  expect(within(beta).queryByText("Already fine.")).toBeNull();
  expect(within(beta).queryByRole("button", { name: /^Move to/ })).toBeNull();
});

test("the menu moves back to each earlier stage and shows the history in plain words", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET stages/records": () => [ready],
    "GET stages/requests": () => [],
    "GET records/A-1/stage-history?kind=project": () => [
      { sequence: 1, at: "2026-10-09T14:00:00Z", from_stage: null, to_stage: "first", version: 1, actor: "pm", op: "stage.move", changeset: "CS-1", request: null, source: null },
      { sequence: 2, at: "2026-10-09T15:00:00Z", from_stage: "first", to_stage: "second", version: 2, actor: "rule", op: "stage.move", changeset: null, request: null, source: null },
      { sequence: 3, at: "2026-10-09T16:00:00Z", from_stage: "second", to_stage: "first", version: 3, actor: "pm", op: "undo", changeset: "CS-1", request: null, source: null },
    ],
    "POST stages/move": () => ({ changeset: "CS-8", stages: ready }),
  });
  renderApp(<Stages />);
  const alpha = await screen.findByRole("listitem", { name: "Alpha item" });
  await user.click(within(alpha).getByRole("button", { name: /More actions for Alpha item/ }));
  const items = await screen.findAllByRole("menuitem");
  expect(items.map((i) => i.textContent)).toEqual(["Move back to First step", "History"]);
  await user.click(items[1]);
  const list = await within(alpha).findByRole("list", { name: "Where it has been" });
  const lines = within(list).getAllByRole("listitem").map((li) => li.textContent ?? "");
  expect(lines[0]).toMatch(/^Second step to First step · .* · after undoing a change$/);
  expect(lines[1]).toMatch(/^First step to Second step · .* · by a rule$/);
  expect(lines[2]).toMatch(/^No stage yet to First step · .* · by you$/);
  await user.click(within(alpha).getByRole("button", { name: /More actions for Alpha item/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Move back to First step" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST stages/move")?.body).toMatchObject({ to: "first", read_version: 3 }));
});

test("a refusal shows as a plain message on the row", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET stages/records": () => [ready], "GET stages/requests": () => [] });
  renderApp(<Stages />);
  const alpha = await screen.findByRole("listitem", { name: "Alpha item" });
  await user.click(within(alpha).getByRole("button", { name: "Move to Third step" }));
  expect(await within(alpha).findByRole("alert")).toHaveTextContent("That didn't work.");
});

test("a task waiting for the go shows under its item, and Go sends the version read", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET stages/records": () => [ready],
    "GET stages/requests": () => [request(), request({ id: "R-2", approval: "granted" })],
    "POST requests/R-1/go": () => ({ ok: "queued" }),
  });
  renderApp(<Stages />);
  const alpha = await screen.findByRole("listitem", { name: "Alpha item" });
  const waiting = await within(alpha).findByRole("list", { name: "Waiting for you to start it" });
  expect(within(waiting).getAllByRole("listitem")).toHaveLength(1);
  expect(within(waiting).getByText("Filing notes is waiting for you to start it")).toBeInTheDocument();
  await user.click(within(waiting).getByRole("button", { name: "Start" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST requests/R-1/go")?.body).toEqual({ read_version: 2 }));
});

test("with nothing in stages, it says so", async () => {
  fakeApi({ "GET stages/records": () => [], "GET stages/requests": () => [] });
  renderApp(<Stages />);
  expect(await screen.findByText("Nothing is moving through stages yet")).toBeInTheDocument();
  expect(screen.getByText("This page is used by add-ons. Nothing to do here until you install one.")).toBeInTheDocument();
  expect(document.body.textContent).not.toMatch(/\bsteps\b/);
  expect(screen.getByRole("link", { name: "Find an add-on for it" })).toHaveAttribute("href", expect.stringContaining("settings/addons"));
  // One sentence, not a definition.
  expect(screen.queryByText(/A stage is where/)).toBeNull();
});

test("Today lists tasks waiting for a go and items ready to move on, never internal names", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET changes": () => [
      { id: "R-1", version: 2, dismissed: false, state: "needs_you", waiting: "Waiting for you to start it.", created_at: "2026-10-09T14:00:00Z", note: null, source: null, source_title: null, approval: "required", stage_task: true, estimate_usd: 0.4, changeset: null },
    ],
    "GET stages/records": () => [ready, blocked],
    "GET stages/ready": () => [ready],
    "GET stages/requests": () => [request({ task: "some/unnamed-kind", estimate_usd: 0.4 })],
    "POST requests/R-1/go": () => ({ ok: "queued" }),
    "POST stages/move": () => ({ changeset: "CS-7", stages: ready }),
  });
  renderApp(<StageRowsOnToday />);
  const go = await screen.findByRole("listitem", { name: "Alpha item: Helper's work is waiting for you to start it" });
  expect(within(go).getByText("About $0.40")).toBeInTheDocument();
  expect(screen.queryByText(/unnamed-kind/)).toBeNull();
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  const moveRow = screen.getByRole("listitem", { name: "Alpha item can move to Third step" });
  await user.click(within(go).getByRole("button", { name: "Start" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST requests/R-1/go")?.body).toEqual({ read_version: 2 }));
  await user.click(within(moveRow).getByRole("button", { name: "Move to Third step" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST stages/move")?.body).toMatchObject({ to: "third" }));
});

test("What changed is the history: a stage's go and an item ready to move are not rows of it, and its plain request row is left out", async () => {
  fakeApi({
    "GET changes": () => [
      { id: "R-1", version: 2, dismissed: false, state: "needs_you", waiting: "Waiting for you to start it.", created_at: "2026-10-09T14:00:00Z", note: null, source: null, source_title: "A stage task", approval: "required", stage_task: true, first_go: false, refused: false, estimate_usd: 0.4, changeset: null },
    ],
    "GET stages/records": () => [ready, blocked],
    "GET stages/ready": () => [ready],
    "GET stages/requests": () => [request({ task: "some/unnamed-kind", estimate_usd: 0.4 })],
  });
  renderApp(<WhatChanged />);
  await screen.findByText(/Nothing here yet/);
  expect(screen.queryByRole("listitem", { name: /Helper's work is waiting for you to start it/ })).toBeNull();
  expect(screen.queryByRole("listitem", { name: "Alpha item can move to Third step" })).toBeNull();
  expect(screen.queryByRole("listitem", { name: "A stage task" })).toBeNull();
});

test("a task waiting for the go shows its estimate under the item once it has one, and nothing before", async () => {
  fakeApi({
    "GET stages/records": () => [ready],
    "GET stages/requests": () => [request({ estimate_usd: 0.4 }), request({ id: "R-3", estimate_usd: null })],
  });
  renderApp(<Stages />);
  const alpha = await screen.findByRole("listitem", { name: "Alpha item" });
  const waiting = await within(alpha).findByRole("list", { name: "Waiting for you to start it" });
  const lines = within(waiting).getAllByRole("listitem");
  expect(lines).toHaveLength(2);
  expect(within(lines[0]).getByText("About $0.40")).toBeInTheDocument();
  expect(within(lines[1]).queryByText(/\$|cent/)).toBeNull();
});

test("a plugin's actions for an item are in its menu after the stage items, and the row's one primary action is unchanged", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET stages/records": () => [ready],
    "GET stages/requests": () => [],
    "GET plugin-actions?kind=project&id=A-1": () => [{ name: "demo/export", label: "Export this item", on: "project" }],
    "POST plugin-actions/demo/export/preview": () => ({
      token: "tok-9",
      action: "demo/export",
      summary: "Export Alpha item",
      ops: [],
      files: [],
      previews: [],
      choices: [],
      notes: [],
      expires_at: "2026-10-09T15:00:00Z",
    }),
  });
  renderApp(<Stages />);
  const alpha = await screen.findByRole("listitem", { name: "Alpha item" });
  expect(within(alpha).getAllByRole("button", { name: /^Move to/ })).toHaveLength(1);
  const more = within(alpha).getByRole("button", { name: /More actions for Alpha item/ });
  await user.click(more);
  const items = await screen.findAllByRole("menuitem");
  expect(items.map((i) => i.textContent)).toEqual(["Move back to First step", "History", "Export this item"]);
  await user.click(items[2]);
  await screen.findByRole("dialog", { name: "Export Alpha item" });
  expect(calls.find((c) => c.route === "POST plugin-actions/demo/export/preview")?.body).toEqual({
    target: { kind: "project", id: "A-1" },
    choices: {},
  });
});

test("a stage whose own name starts with 'Ready for' is never repeated in the lines about it", async () => {
  const review = { id: "review", label: "Ready for review" };
  const item = view("A-4", "Delta item", { next: review, stages: [...stages, review] });
  const waiting = view("A-5", "Echo item", { current: "first", current_label: "First step", next: review, stages: [...stages, review], ready: false, checks: [{ id: "one", passed: false, reason: "Add the missing text first." }] });
  fakeApi({
    "GET changes": () => [],
    "GET stages/records": () => [item, waiting],
    "GET stages/ready": () => [item],
    "GET stages/requests": () => [],
  });
  renderApp(<StageRowsOnToday />);
  await screen.findByRole("listitem", { name: "Delta item can move to Ready for review" });
  expect(document.body.textContent).not.toMatch(/ready for ready for/i);
});

test("the stage list says it can move to the next stage, not that it is ready for it", async () => {
  const review = { id: "review", label: "Ready for review" };
  fakeApi({
    "GET stages/records": () => [
      view("A-4", "Delta item", { next: review, stages: [...stages, review] }),
      view("A-5", "Echo item", { current: "first", current_label: "First step", next: review, stages: [...stages, review], ready: false }),
    ],
    "GET stages/requests": () => [],
  });
  renderApp(<Stages />);
  await screen.findByRole("listitem", { name: "Delta item" });
  expect(screen.getByText("Can move to Ready for review")).toBeInTheDocument();
  expect(screen.getByText("Can't move to Ready for review yet")).toBeInTheDocument();
  expect(document.body.textContent).not.toMatch(/ready for ready for/i);
});

// T3-13: an item with no name of its own goes by a plain word, never by its id, in its row and in the toast.
test("an item with no name is called a plain word, never its id", async () => {
  const user = userEvent.setup();
  const bare = view("REM-2", "REM-2");
  fakeApi({
    "GET stages/records": () => [bare],
    "GET stages/requests": () => [],
    "POST stages/move": () => ({ changeset: "CS-9", stages: bare }),
  });
  renderApp(<Stages />);
  const item = await screen.findByRole("listitem", { name: "An item with no name" });
  expect(screen.queryByText("REM-2")).toBeNull();
  await user.click(within(item).getByRole("button", { name: "Move to Third step" }));
  expect(await screen.findByText("Moved An item with no name to Third step.")).toBeInTheDocument();
});

test("what blocks an item links to the item's own page, and a lone group with no name of its own shows no heading", async () => {
  const loose = { ...blocked, record: { kind: "demo/item", id: "A-2" } };
  fakeApi({ "GET stages/records": () => [loose], "GET stages/requests": () => [], "GET plugin-actions": () => [] });
  renderApp(<Stages />);
  const row = await screen.findByRole("listitem", { name: "Beta item" });
  const link = within(row).getByRole("link", { name: "Open it to fix this" });
  expect(link).toHaveAttribute("href", expect.stringContaining("records/demo%2Fitem/A-2"));
  // "Other items" is said to a screen reader only, since it is the only group and tells nothing.
  const heading = screen.getByRole("heading", { level: 2 });
  expect(heading.parentElement).toHaveClass("sr");
  expect(heading.parentElement).not.toHaveClass("heading");
});
