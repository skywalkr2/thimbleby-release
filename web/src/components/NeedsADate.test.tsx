import "@testing-library/jest-dom/vitest";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { RestartProvider } from "../lib/restart";
import { person, project } from "../lib/records-fixtures";
import { fakeApi, renderApp, statusFixture, type Routes } from "../test-utils";
import { OpenItems } from "./OpenItems";
import { PANE_QUERY } from "../lib/widths";
import { Today } from "./Today";

// "Needs a date" (design 7.5): the open to-dos with no date that the person owns or has told someone about are a group at the top
// of the to-dos, each with a date picker. Picking a day is the person's own change, at once, with Undo, and the row leaves the group.
// Today has one line for the ones added lately, which opens the to-dos.

const action = (id: string, text: string, over: Partial<S["OpenActionView"]> = {}): S["OpenActionView"] => ({
  id,
  version: 4,
  text,
  state: "open",
  owners: [{ person: "P-1", name: "Quinn Sample" }],
  due: null,
  project: "PRJ-1",
  project_name: "Harbor",
  parent_name: null,
  notes: null,
  since: "2026-10-12",
  on_hold: null,
  blocker: null,
  duplicate: null,
  origin: null,
  untouched_days: null,
  owner_question: null,
  to_send: false,
  ...over,
});

const undated = action("A-1", "Tidy the style sheet", { needs_date: true });
const told = action("A-2", "Fix the cover file", { owners: [{ person: "P-2", name: "Robin Sample" }], needs_date: true });
const dated = action("A-3", "Send the proof", { due: "2026-10-30" });

function api(shown: S["OpenActionView"][], extra: Routes = {}) {
  return fakeApi({
    "GET open-items": () => ({ actions: shown, questions: [], stale_days: 21 }),
    "GET people": () => [person("P-1", "Quinn Sample"), person("P-2", "Robin Sample")],
    "GET projects": () => [project("PRJ-1", "Harbor")],
    "POST records/edit": () => ({ changeset: "CS-7" }),
    "POST changesets/CS-7/undo": () => ({ restored: [0], skipped: [] }),
    ...extra,
  });
}


test("the to-dos that need a date are listed at the foot of the list under one line, each with its date picker, and not listed again above it", async () => {
  api([dated, undated, told]);
  renderApp(<OpenItems />);
  expect(await screen.findByText("2 to-dos need a date")).toBeInTheDocument();
  const group = await screen.findByRole("region", { name: /Needs a date/ });
  expect(screen.queryByRole("button", { name: "Give them dates" })).toBeNull();
  const rows = within(group).getAllByRole("listitem").filter((row) => row.hasAttribute("data-needs-row"));
  expect(rows).toHaveLength(2);
  expect(within(rows[0]).getByRole("link", { name: "Tidy the style sheet" })).toBeInTheDocument();
  expect(within(rows[1]).getByText(/Robin Sample/)).toBeInTheDocument();
  // The picker is beside each to-do from the first look, with nothing to press first.
  expect(within(rows[0]).getByLabelText("Date for Tidy the style sheet")).toBeInTheDocument();
  const list = screen.getByRole("list", { name: "Open to-dos" });
  expect(within(list).getByText("Send the proof")).toBeInTheDocument();
  // Each to-do is listed once: the dated ones as rows, the undated ones only in the group the line opens.
  expect(screen.getAllByRole("link", { name: "Tidy the style sheet" })).toHaveLength(1);
  // The line and its group are at the foot of the list, after the dated to-dos.
  expect(within(list).getByText("Send the proof").compareDocumentPosition(group) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

test("with every to-do dated there is no group", async () => {
  api([dated]);
  renderApp(<OpenItems />);
  await screen.findByText("Send the proof");
  expect(screen.queryByRole("region", { name: /Needs a date/ })).toBeNull();
});


test("a card left alone sets no date: the field starts empty with 'Pick a day' and there is no Set button", async () => {
  const sent: unknown[] = [];
  api([undated], { "POST records/edit": (body) => { sent.push(body); return { changeset: "CS-7" }; } });
  renderApp(<OpenItems />);
  const picker = await screen.findByLabelText("Date for Tidy the style sheet");
  expect(picker).toHaveValue("");
  expect(picker).toHaveAttribute("placeholder", "Pick a day");
  // The label that repeated the title is gone; the name stays for a screen reader.
  expect(screen.queryByText("Date for Tidy the style sheet")).toBeNull();
  expect(screen.queryByRole("button", { name: "Set" })).toBeNull();
  await act(async () => undefined);
  expect(sent).toEqual([]);
});

test("a picked day is saved at once as the person's own change, and Undo takes it back", async () => {
  const sent: unknown[] = [];
  api([undated], { "POST records/edit": (body) => { sent.push(body); return { changeset: "CS-7" }; } });
  renderApp(<OpenItems />);
  const picker = await screen.findByLabelText("Date for Tidy the style sheet");
  fireEvent.change(picker, { target: { value: "2026-10-22" } });
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toEqual({ kind: "action", id: "A-1", fields: { due: "2026-10-22", due_words: null, due_check: false }, read_version: 4 });
  expect(await screen.findByText(/Dated Tidy the style sheet/)).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(screen.queryByText(/Dated Tidy the style sheet/)).toBeNull());
});

test("Enter in the field sets the day too", async () => {
  const sent: unknown[] = [];
  api([undated], { "POST records/edit": (body) => { sent.push(body); return { changeset: "CS-7" }; } });
  renderApp(<OpenItems />);
  const picker = await screen.findByLabelText("Date for Tidy the style sheet");
  fireEvent.change(picker, { target: { value: "2026-10-22" } });
  fireEvent.keyDown(picker, { key: "Enter" });
  await waitFor(() => expect(sent).toHaveLength(1));
});

// H1-10: a day in words that only the server's reader knows ("next Tuesday") is read in this box as in the add box.
test("Enter after typing 'next Tuesday' sets the day the server's reader gives, and words it cannot read are said", async () => {
  const sent: unknown[] = [];
  const asked: string[] = [];
  api([undated], {
    "POST todos/day": (body) => {
      const words = (body as { words: string }).words;
      asked.push(words);
      return words === "next Tuesday" ? { status: "ok", day: "2026-11-17" } : { status: "unclear", day: null };
    },
    "POST records/edit": (body) => {
      sent.push(body);
      return { changeset: "CS-7" };
    },
  });
  renderApp(<OpenItems />);
  const picker = await screen.findByLabelText("Date for Tidy the style sheet");
  fireEvent.change(picker, { target: { value: "whenever" } });
  fireEvent.keyDown(picker, { key: "Enter" });
  await waitFor(() => expect(picker).toHaveAttribute("aria-invalid", "true"));
  expect(sent).toEqual([]);
  fireEvent.change(picker, { target: { value: "next Tuesday" } });
  fireEvent.keyDown(picker, { key: "Enter" });
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({ id: "A-1", fields: { due: "2026-11-17" } });
  expect(asked).toEqual(["whenever", "next Tuesday"]);
});

test("a year only half typed is never saved", async () => {
  const sent: unknown[] = [];
  api([undated], { "POST records/edit": (body) => { sent.push(body); return { changeset: "CS-7" }; } });
  renderApp(<OpenItems />);
  const picker = await screen.findByLabelText("Date for Tidy the style sheet");
  fireEvent.change(picker, { target: { value: "0002-10-22" } });
  fireEvent.keyDown(picker, { key: "Enter" });
  await act(async () => undefined);
  expect(sent).toEqual([]);
});

test("the undated ones are rows of the list's pages, and 'Give all 8 a day…' says how many it dates before it dates those on other pages too, with one Undo", async () => {
  const many = Array.from({ length: 8 }, (_, i) => action(`A-${20 + i}`, `Undated number ${i + 1}`, { needs_date: true }));
  const sent: Array<{ id: string }> = [];
  api(many, { "POST records/edit": (body) => { sent.push(body as { id: string }); return { changeset: `CS-${sent.length}` }; }, "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [] }) });
  renderApp(<OpenItems />, {}, { listRows: 5 });
  const needs = () => screen.getByRole("region", { name: /Needs a date/ });
  const undatedRows = () => within(needs()).getAllByRole("listitem").filter((r) => r.hasAttribute("data-needs-row"));
  await screen.findByRole("region", { name: /Needs a date/ });
  expect(undatedRows()).toHaveLength(5);
  fireEvent.click(screen.getByRole("button", { name: "Next page" }));
  expect(undatedRows()).toHaveLength(3);
  const group = needs();
  expect(within(group).queryByRole("button", { name: "Give them all a day…" })).toBeNull();
  fireEvent.click(within(group).getByRole("button", { name: "Give all 8 a day…" }));
  fireEvent.change(within(group).getByLabelText("Day for all 8 to-dos"), { target: { value: "2026-10-22" } });
  await waitFor(() => expect(sent).toHaveLength(8));
  expect(await screen.findByText(/Dated 8 to-dos/)).toBeInTheDocument();
});

// ---- Today -------------------------------------------------------------------------------------------------------------

type Line = S["QueueLineView"];
const line = (over: Partial<Line> = {}): Line => ({ key: "needs_date", group: "review", kind: "needs_date", count: 3, untrusted: false, unpriced: 0, actions: ["A-1", "A-2", "A-4"], questions: [], outcome: {}, ...over });

function today(lines: Line[], onView = vi.fn(), onOpenRecord = vi.fn(), actions: S["OpenActionView"][] = []) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  fakeApi({
    "GET today/queue": () => lines,
    "GET open-items": () => ({ actions, questions: [] }),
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
  });
  renderApp(
    <RestartProvider hellos={1}>
      <Today workspace="Workspace" onView={onView} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={onOpenRecord} />
    </RestartProvider>,
  );
  return onView;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

test("a single to-do with no date is named on Today's line, and its date box opens under it", async () => {
  today([line({ count: 1, actions: ["A-1"], subject: "Tidy the style sheet" })], vi.fn(), vi.fn(), [undated]);
  const row = await screen.findByRole("group", { name: "Give “Tidy the style sheet” a date" });
  fireEvent.click(within(row).getByRole("button", { name: "Give it a date" }));
  expect(await screen.findByLabelText("Date for Tidy the style sheet")).toBeInTheDocument();
});

test("Today's line opens its to-dos under it, each with a date box that has the cursor, and leaves Today for nothing", async () => {
  const onOpen = vi.fn();
  const onView = today([line({ count: 2, actions: ["A-1", "A-2"] })], vi.fn(), onOpen, [dated, undated, told]);
  const row = await screen.findByRole("group", { name: "Give 2 new to-dos a date" });
  fireEvent.click(within(row).getByRole("button", { name: "Give them dates" }));
  const first = await screen.findByLabelText("Date for Tidy the style sheet");
  expect(screen.getByLabelText("Date for Fix the cover file")).toBeInTheDocument();
  expect(screen.getAllByLabelText(/^Date for /)).toHaveLength(2);
  await waitFor(() => expect(first).toHaveFocus());
  expect(onView).not.toHaveBeenCalled();
  expect(onOpen).not.toHaveBeenCalled();
});

test("one new to-do is said in the singular", async () => {
  today([line({ count: 1, actions: ["A-1"] })]);
  const row = await screen.findByRole("group", { name: "Give 1 new to-do a date" });
  expect(within(row).getByRole("button", { name: "Give it a date" })).toBeInTheDocument();
  expect(row).not.toHaveTextContent(/them|they/);
});

test("beside the list, a to-do that needs a date is shown in the panel when its row or its date box is chosen", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === PANE_QUERY, media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) {
    return this.hasAttribute("data-split") ? 1400 : 0;
  });
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockImplementation(function (this: HTMLElement) {
    return this.hasAttribute("data-detail-pane") ? 420 : 0;
  });
  try {
    api([dated, undated, told]);
    renderApp(<OpenItems />);
    const group = await screen.findByRole("region", { name: /Needs a date/ });
    const chosen = () => Array.from(document.querySelectorAll<HTMLElement>("[data-choice][aria-current=true]")).map((row) => row.dataset.choice);
    await waitFor(() => expect(chosen()).toEqual(["A-3"]));
    // Reaching for the date box shows that to-do.
    act(() => within(group).getByLabelText("Date for Tidy the style sheet").focus());
    await waitFor(() => expect(chosen()).toEqual(["A-1"]));
    // So does a click on the row itself.
    fireEvent.click(document.querySelector<HTMLElement>('[data-choice="A-2"]')!);
    await waitFor(() => expect(chosen()).toEqual(["A-2"]));
  } finally {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

test("a to-do whose date is to be checked can keep it in one press, and one day for all leaves it alone", async () => {
  const sent: { id: string; fields: Record<string, unknown> }[] = [];
  const bill = action("A-5", "Pay the printer", { due: "2026-10-12", due_check: true, needs_date: true });
  api([bill, undated, told], { "POST records/edit": (body) => { sent.push(body as (typeof sent)[number]); return { changeset: "CS-7" }; } });
  renderApp(<OpenItems />);
  fireEvent.click(await screen.findByRole("button", { name: /^Keep .* for Pay the printer$/ }));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({ id: "A-5", fields: { due: "2026-10-12", due_check: false } });
  // Only a to-do with a day has one to keep.
  expect(screen.queryByRole("button", { name: /^Keep .* for Tidy the style sheet$/ })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Give them all a day…" }));
  expect(await screen.findByLabelText("Day for all 2 to-dos")).toBeInTheDocument();
});
