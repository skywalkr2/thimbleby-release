import "@testing-library/jest-dom/vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { day } from "../lib/dates";
import { RestartProvider } from "../lib/restart";
import { dueToday, type OpenAction } from "../lib/open-items";
import { narrowedTo, needsPerson, tuckedLines } from "../lib/today";
import { fakeApi, Refuse, renderApp, statusFixture, type Routes } from "../test-utils";
import { Today } from "./Today";

// The person's own to-dos for today (design 7.7, S-3223, S-3231): a line each with Done on it, and one line that lists the rest.

type Line = S["QueueLineView"];

const line = (n: number, over: Partial<Line> = {}): Line => ({
  key: `todo_now:ACT-${n}`,
  group: "risk",
  kind: "todo_now",
  state: "due",
  count: 1,
  untrusted: false,
  unpriced: 0,
  actions: [`ACT-${n}`],
  questions: [],
  outcome: {},
  text: `Send floor plan ${n}`,
  subject: `Send floor plan ${n}`,
  due: "2026-10-19",
  ways: ["later"],
  ...over,
});
const urgent = (n: number, over: Partial<Line> = {}) => line(n, { state: "urgent", due: null, person: "PER-2", person_name: "Dana Lark", ...over });
const rest = (...parts: Line[]): Line => line(0, { key: "todo_now:more", state: "due", count: parts.length, actions: parts.flatMap((p) => p.actions ?? []), text: null, subject: null, due: null, parts });

function show(lines: Line[], extra: Routes = {}) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  return fakeApi({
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
    "GET status": () => statusFixture(),
    "GET runtime-config": () => ({ instance: null }),
    "POST actions/ACT-1/status": () => ({ ok: "ACT-1", request: null }),
    "POST actions/ACT-5/status": () => ({ ok: "ACT-5", request: null }),
    "POST suggestions/not-now": () => ({ signal: "SIG-1", until: "2026-10-20T00:00:00-05:00" }),
    "POST suggestions/not-now/SIG-1/undo": () => ({ ok: "SIG-1" }),
    ...extra,
  });
}
const open = () =>
  renderApp(
    <RestartProvider hellos={1}>
      <Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={vi.fn()} />
    </RestartProvider>,
  );

afterEach(() => vi.unstubAllGlobals());

const rowOf = async (title: string) => (await screen.findByRole("group", { name: title })) as HTMLElement;

test("a to-do due today is its own words, says Due today, and Done on the line closes it with Undo", async () => {
  const user = userEvent.setup();
  const calls = show([line(1)]);
  open();
  const row = await rowOf("Send floor plan 1");
  expect(row).toHaveTextContent("Due today");
  // Nothing is wrong with it: no alarm sign and no red.
  expect(row.querySelector('[data-icon="alert"]')).toBeNull();
  expect(row).not.toHaveAttribute("data-state", "danger");
  await user.click(within(row).getByRole("button", { name: "Done" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/status")?.body).toEqual({ status: "done" }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST actions/ACT-1/status").map((c) => c.body)).toEqual([{ status: "done" }, { status: "open" }]));
});

test("Done on the line, on each to-do under it and in the menu says what it means, beside Drop's own words (S-3248)", async () => {
  const user = userEvent.setup();
  show([line(1), rest(line(5), line(6))]);
  open();
  const row = await rowOf("Send floor plan 1");
  await user.tab();
  const done = within(row).getByRole("button", { name: "Done" });
  done.focus();
  await waitFor(() => expect(done).toHaveAccessibleDescription(/Send floor plan 1 Mark done: it's finished, and it counts/));
  await user.click(within(row).getByRole("button", { name: /^More actions for/ }));
  expect(within(await screen.findByRole("menuitem", { name: "Drop" })).getByText("No longer needed: kept in history, but doesn't count")).toBeInTheDocument();
  await user.keyboard("{Escape}");
  await user.click(within(await rowOf("2 more due today")).getByRole("button", { name: "Show them" }));
  const inside = await screen.findByRole("button", { name: "Mark done: Send floor plan 5" });
  await user.tab();
  inside.focus();
  await waitFor(() => expect(inside).toHaveAccessibleDescription("Mark done: it's finished, and it counts"));
});

test("pressed twice, Done is sent once; refused, the line stays and the reason is said", async () => {
  const user = userEvent.setup();
  let answer: (value: unknown) => void = () => undefined;
  const calls = show([line(1)], { "POST actions/ACT-1/status": () => new Promise((resolve) => { answer = resolve; }) });
  open();
  await user.dblClick(within(await rowOf("Send floor plan 1")).getByRole("button", { name: "Done" }));
  answer({ ok: "ACT-1", request: null });
  await screen.findByRole("button", { name: "Undo" });
  expect(calls.filter((c) => c.route === "POST actions/ACT-1/status")).toHaveLength(1);
  cleanup();
  show([line(1)], { "POST actions/ACT-1/status": () => new Refuse(409, "Somebody changed this first") });
  open();
  await user.click(within(await rowOf("Send floor plan 1")).getByRole("button", { name: "Done" }));
  expect(await screen.findByText(/Somebody changed this first/)).toBeInTheDocument();
  expect(await rowOf("Send floor plan 1")).toBeInTheDocument();
});

test("the grey line says the time, or who says it can't wait, and never a day that isn't there", async () => {
  show([
    line(1, { at: "2026-10-19T15:00:00" }),
    urgent(2),
    urgent(3, { person: null, person_name: null, sender: "Wren Harrow" }),
    urgent(4, { person_you: true }),
    urgent(5, { person: null, person_name: null }),
  ]);
  open();
  expect(await rowOf("Send floor plan 1")).toHaveTextContent(/Due today at 3/);
  expect(await rowOf("Send floor plan 2")).toHaveTextContent("Dana Lark says it can’t wait");
  expect(await rowOf("Send floor plan 3")).toHaveTextContent("Wren Harrow says it can’t wait");
  expect(await rowOf("Send floor plan 4")).toHaveTextContent("You said it can’t wait");
  const unnamed = await rowOf("Send floor plan 5");
  expect(unnamed).toHaveTextContent("The message says it can’t wait");
  expect(unnamed).not.toHaveTextContent("Due today");
});

test("the menu keeps the to-do's other ways and Not now, and offers no chasing of whoever said it", async () => {
  const user = userEvent.setup();
  const calls = show([urgent(1)]);
  open();
  const row = await rowOf("Send floor plan 1");
  await user.click(within(row).getByRole("button", { name: /More actions for/ }));
  for (const name of ["New date", "Add a note", "Drop", "Not now"]) expect(screen.getByRole("menuitem", { name })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: /Followed up/ })).toBeNull();
  await user.click(screen.getByRole("menuitem", { name: "Not now" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST suggestions/not-now")?.body).toEqual({ key: "todo_now:ACT-1" }));
  expect(await screen.findByText(new RegExp(day("2026-10-20")))).toBeInTheDocument();
});

test("the rest are one line that opens them under itself, each with its own Done", async () => {
  const user = userEvent.setup();
  const calls = show([line(1), line(2), line(3), rest(line(4), line(5))]);
  open();
  const row = await rowOf("2 more due today");
  expect(screen.queryByText("Send floor plan 5")).toBeNull();
  await user.click(within(row).getByRole("button", { name: "Show them" }));
  const list = await within(row).findByRole("list", { name: "To-dos for today" });
  expect(within(list).getAllByRole("listitem")).toHaveLength(2);
  await user.click(within(list).getByRole("button", { name: "Mark done: Send floor plan 5" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST actions/ACT-5/status")).toBe(true));
  expect(calls.some((c) => c.route === "POST actions/ACT-4/status")).toBe(false);
  cleanup();
  for (const [state, title] of [["urgent", "1 more that can’t wait"], ["mixed", "1 more due today or that can’t wait"], ["due", "1 more due today"]] as const) {
    show([{ ...rest(line(4)), state }]);
    open();
    expect(await rowOf(title)).toBeInTheDocument();
    cleanup();
  }
});

test("lines for today count, are never put behind Show more, and the fold holds only the chosen area's to-dos", () => {
  expect(needsPerson(line(1))).toBe(true);
  const many = Array.from({ length: 12 }, (_, n) => line(n + 1));
  expect([...tuckedLines(many, 2, new Set())]).toEqual([]);
  const fold = rest(line(4, { area: "home" }), line(5, { area: "money" }), urgent(6, { area: "money" }));
  expect(narrowedTo(fold, "all")).toEqual([fold]);
  expect(narrowedTo(fold, "home").map((x) => x.key)).toEqual(["todo_now:ACT-4"]);
  const [money] = narrowedTo(fold, "money");
  expect([money.count, money.state, money.actions]).toEqual([2, "mixed", ["ACT-5", "ACT-6"]]);
  expect(narrowedTo(fold, "health")).toEqual([]);
});

test("due today on To-dos counts what Today does: no day still to check, none that nobody owns yet", () => {
  const row = (over: Partial<OpenAction>) => ({ id: "ACT-1", due: "2026-10-19", state: "open", due_check: false, ...over }) as OpenAction;
  expect(dueToday([row({}), row({ due_check: true }), row({ state: "no_owner" }), row({ state: "overdue" }), row({ due: "2026-10-20" })], "2026-10-19")).toBe(1);
});
