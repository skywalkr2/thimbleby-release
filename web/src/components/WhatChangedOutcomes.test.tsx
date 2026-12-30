// What changed's detail and its place (design 7.3, Phase 3B build B5b): the view and the chosen change are kept when the person
// leaves and comes back; Before and Now, the matter's link and the source at its line are in the detail; Correct opens beside the
// item and its evidence; and results that arrive while a note is being written wait, and never take the note away.
import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { besidePane, fakeApi, renderApp } from "../test-utils";
import { WhatChanged } from "./WhatChanged";

afterEach(() => vi.unstubAllGlobals());

type Op = S["OpView"];

function op(over: Partial<Op> = {}): Op {
  return {
    index: 0,
    op: "record.set",
    status: "applied",
    reason: null,
    group: "op0",
    title: "Pay the printer",
    meta: { owners: [], field: "text", value: "Pay the printer on Friday", before: "Pay the printer", after: "Pay the printer on Friday" },
    evidence: { quote: "please pay on Friday" },
    record: { kind: "action", id: "ACT-1" },
    ask: null,
    ...over,
  };
}

function change(id: string, title: string, ops: Op[] = [op()], extra: Partial<S["ChangeItem"]> = {}): S["ChangeItem"] {
  return {
    id,
    version: 4,
    dismissed: false,
    stage_task: false,
    first_go: false,
    refused: false,
    state: "done",
    views: ["new"],
    review: "new",
    waiting: null,
    created_at: "2026-10-09T14:00:00Z",
    note: null,
    source: "SRC-1",
    source_title: title,
    changeset: { id: `CS-${id}`, summary: "", status: "applied", reviewed: false, trust: "untrusted", ops },
    ...extra,
  };
}

const ROUTES = {
  "GET stages/requests": () => [],
  "GET stages/records": () => [],
  "GET stages/ready": () => [],
  "GET plugin-today": () => [],
  "GET acts": () => ({ acts: [] }),
  "GET people": () => [],
};

const SOURCE = {
  id: "SRC-1",
  title: "Email from the printer",
  kind: "pasted",
  trust: "untrusted",
  received_at: "2026-10-09T14:00:00Z",
  url: null,
  text: Array.from({ length: 40 }, (_, i) => (i === 31 ? "please pay on Friday" : `Filler line ${i + 1}`)).join("\n"),
};

describe("beside the list", () => {
  beforeEach(() => besidePane({ room: true }));

  test("the view and the chosen change are kept when the person leaves What changed and comes back", async () => {
    const user = userEvent.setup();
    fakeApi({
      ...ROUTES,
      "GET changes": () => [change("REQ-3", "Third"), change("REQ-2", "Second"), change("REQ-1", "First", [op()], { views: [], review: "seen" })],
    });
    const first = renderApp(<WhatChanged />);
    await screen.findByRole("listitem", { name: "Third" });
    await user.click(screen.getByRole("button", { name: "New" }));
    await user.click(screen.getByRole("listitem", { name: "Second" }));
    await waitFor(() => expect(document.querySelector("[aria-current]")?.getAttribute("data-choice")).toBe("REQ-2"));
    first.unmount();
    renderApp(<WhatChanged />);
    await screen.findByRole("listitem", { name: "Second" });
    expect(screen.getByRole("button", { name: "New" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("listitem", { name: "First" })).toBeNull();
    await waitFor(() => expect(document.querySelector("[aria-current]")?.getAttribute("data-choice")).toBe("REQ-2"));
  });

  test("the change that was chosen is gone on return: its nearest neighbour is chosen, not the first", async () => {
    const user = userEvent.setup();
    let rows = [change("REQ-3", "Third"), change("REQ-2", "Second"), change("REQ-1", "First")];
    fakeApi({ ...ROUTES, "GET changes": () => rows });
    const first = renderApp(<WhatChanged />);
    await user.click(await screen.findByRole("listitem", { name: "Second" }));
    await waitFor(() => expect(document.querySelector("[aria-current]")?.getAttribute("data-choice")).toBe("REQ-2"));
    first.unmount();
    rows = rows.filter((r) => r.id !== "REQ-2");
    renderApp(<WhatChanged />);
    await screen.findByRole("listitem", { name: "Third" });
    await waitFor(() => expect(document.querySelector("[aria-current]")?.getAttribute("data-choice")).toBe("REQ-1"));
  });

  test("the detail has Before and Now for a changed value, and a link to the matter", async () => {
    fakeApi({ ...ROUTES, "GET changes": () => [change("REQ-1", "Printer mail")] });
    renderApp(<WhatChanged />);
    const pane = await screen.findByRole("complementary", { name: "Printer mail" });
    const before = within(pane).getByRole("heading", { name: "Before" }).parentElement as HTMLElement;
    const now = within(pane).getByRole("heading", { name: "Now" }).parentElement as HTMLElement;
    expect(before).toHaveTextContent("Pay the printer");
    expect(now).toHaveTextContent("Pay the printer on Friday");
    expect(within(pane).getByRole("link", { name: "Open the to-do" }).getAttribute("href")).toMatch(/ACT-1/);
  });

  test("an item with no previous value shows no Before and Now", async () => {
    const plain = op({ meta: { owners: [], field: "text", value: "Pay the printer on Friday" } });
    fakeApi({ ...ROUTES, "GET changes": () => [change("REQ-1", "Printer mail", [plain])] });
    renderApp(<WhatChanged />);
    const pane = await screen.findByRole("complementary", { name: "Printer mail" });
    expect(within(pane).queryByRole("heading", { name: "Before" })).toBeNull();
  });

  test("Show source opens the source read-only at the quoted line, scrolled to it and marked", async () => {
    const user = userEvent.setup();
    fakeApi({ ...ROUTES, "GET changes": () => [change("REQ-1", "Printer mail")], "GET sources/SRC-1": () => SOURCE });
    // jsdom has no layout: the quote is 600px down a box 300px high.
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      const mark = this.tagName === "MARK";
      return { top: mark ? 600 : 0, bottom: 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
    });
    const client = HTMLElement.prototype;
    vi.spyOn(client, "clientHeight", "get").mockImplementation(() => 300);
    renderApp(<WhatChanged />);
    const pane = await screen.findByRole("complementary", { name: "Printer mail" });
    await user.click(within(pane).getByRole("button", { name: "Show source" }));
    expect(await within(pane).findByText("Quoted at line 32 of 40")).toBeInTheDocument();
    const mark = await within(pane).findByText((_, el) => el?.tagName === "MARK");
    expect(mark).toHaveTextContent("please pay on Friday");
    const box = mark.closest(".source-text") as HTMLElement;
    expect(box.scrollTop).toBe(500); // 600 down, less a third of the box's height
    expect(box.querySelector("textarea, input, [contenteditable]")).toBeNull();
  });

  test("Correct opens beside the item and its evidence, says what sending does, and keeps Undo a separate act", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      ...ROUTES,
      "GET changes": () => [change("REQ-1", "Printer mail")],
      "POST items/action/ACT-1/change": () => ({ ok: "ACT-1", request: "REQ-9", signal: "SIG-1" }),
      "POST changesets/CS-REQ-1/undo": () => ({ restored: [0], skipped: [] }),
    });
    renderApp(<WhatChanged />);
    const pane = await screen.findByRole("complementary", { name: "Printer mail" });
    await user.click(within(pane).getByRole("button", { name: "More actions for Pay the printer" }));
    await user.click(await screen.findByRole("menuitem", { name: "Correct" }));
    const note = await screen.findByRole("textbox", { name: /What should .* do differently about: Pay the printer/ });
    expect(note).toHaveFocus();
    const box = note.closest("form") as HTMLElement;
    expect(within(box).getByText(/please pay on Friday/)).toBeInTheDocument(); // the evidence is beside the note
    expect(within(box).getByText(/asks Helper to revisit this item/)).toBeInTheDocument();
    expect(within(box).getByText(/doesn't edit the record, create a draft or send anything/)).toBeInTheDocument();
    await user.click(within(box).getByRole("button", { name: "View existing Undo options" }));
    expect(within(box).getByRole("button", { name: "Undo this" })).toBeInTheDocument();
    expect(calls.some((c) => c.route.endsWith("undo"))).toBe(false); // looking at the options takes nothing back
    await user.type(note, "Pay it Monday instead");
    await user.click(within(box).getByRole("button", { name: "Send correction" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST items/action/ACT-1/change")?.body).toEqual({ note: "Pay it Monday instead" }));
    expect(await screen.findByText(/Helper will look at it|will look at/i)).toBeInTheDocument();
  });

  test("results that arrive while a note is being written wait behind one line, and the note stays as it was", async () => {
    const user = userEvent.setup();
    let rows = [change("REQ-1", "Printer mail")];
    fakeApi({ ...ROUTES, "GET changes": () => rows });
    const { client } = renderApp(<WhatChanged />);
    const pane = await screen.findByRole("complementary", { name: "Printer mail" });
    await user.click(within(pane).getByRole("button", { name: "More actions for Pay the printer" }));
    await user.click(await screen.findByRole("menuitem", { name: "Correct" }));
    await user.type(await screen.findByRole("textbox", { name: /What should/ }), "Make it Monday");
    rows = [change("REQ-2", "A newer result"), ...rows];
    await client.invalidateQueries();
    expect(await screen.findByRole("button", { name: "Show 1 new item" })).toBeInTheDocument();
    expect(screen.queryByRole("listitem", { name: "A newer result" })).toBeNull();
    expect(screen.getByRole("textbox", { name: /What should/ })).toHaveValue("Make it Monday");
    expect(document.querySelector("[aria-current]")?.getAttribute("data-choice")).toBe("REQ-1");
  });

  test("an update that changes the item being corrected asks whether to keep the note, and keeps it either way until told", async () => {
    const user = userEvent.setup();
    let rows = [change("REQ-1", "Printer mail")];
    fakeApi({ ...ROUTES, "GET changes": () => rows });
    const { client } = renderApp(<WhatChanged />);
    const pane = await screen.findByRole("complementary", { name: "Printer mail" });
    await user.click(within(pane).getByRole("button", { name: "More actions for Pay the printer" }));
    await user.click(await screen.findByRole("menuitem", { name: "Correct" }));
    await user.type(await screen.findByRole("textbox", { name: /What should/ }), "Make it Monday");
    rows = [change("REQ-1", "Printer mail", [op({ title: "Pay the printer on Monday" })])];
    await client.invalidateQueries();
    expect(await screen.findByText("This item changed while you were writing. Your note is kept.")).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: /What should/ })).toHaveValue("Make it Monday");
    await user.click(screen.getByRole("button", { name: "Keep my note" }));
    expect(screen.queryByText("This item changed while you were writing. Your note is kept.")).toBeNull();
    expect(screen.getByRole("textbox", { name: /What should/ })).toHaveValue("Make it Monday");
  });

  test("a note being written is still there when the person leaves What changed and comes back", async () => {
    const user = userEvent.setup();
    fakeApi({ ...ROUTES, "GET changes": () => [change("REQ-1", "Printer mail")] });
    const first = renderApp(<WhatChanged />);
    const pane = await screen.findByRole("complementary", { name: "Printer mail" });
    await user.click(within(pane).getByRole("button", { name: "More actions for Pay the printer" }));
    await user.click(await screen.findByRole("menuitem", { name: "Correct" }));
    await user.type(await screen.findByRole("textbox", { name: /What should/ }), "Make it Monday");
    first.unmount();
    renderApp(<WhatChanged />);
    expect(await screen.findByRole("textbox", { name: /What should/ })).toHaveValue("Make it Monday");
  });
});

// S-1974: a question an earlier version closed unanswered stays in the change it came from, says so, and can be asked again.
test("a question nobody answered reads Not answered with what was left as it was, and Ask again puts it back", async () => {
  besidePane({ room: true });
  const user = userEvent.setup();
  const lapsed = op({ index: 0, op: "action.close", status: "undone", lapsed: "no_answer", title: "Book the hall", reason: "No answer, so I left it as it was", meta: { owners: [] } });
  const calls = fakeApi({ ...ROUTES, "GET changes": () => [change("REQ-1", "Hall notes", [lapsed, op({ index: 1 })])], "GET changes/REQ-1": () => change("REQ-1", "Hall notes", [lapsed, op({ index: 1 })]), "POST changesets/CS-REQ-1/ops/0/undecline": () => ({ ok: "CS-REQ-1" }) });
  renderApp(<WhatChanged />);
  const pill = (await screen.findAllByText("Not answered"))[0]!;
  const row = pill.closest("li")!;
  expect(row).toHaveTextContent("No answer, so I left it as it was");
  expect(within(row).queryByText("Undone")).toBeNull();
  await user.click(within(row).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Ask again" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-REQ-1/ops/0/undecline")).toBe(true));
});

test("a step the person already said no to in the same words reads You said no, and Ask again is in its menu", async () => {
  besidePane({ room: true });
  const user = userEvent.setup();
  const closed = op({ index: 0, op: "action.close", status: "undone", lapsed: "said_no", title: "Book the hall", reason: "You said no to this before, so I left it as it was", meta: { owners: [] } });
  fakeApi({ ...ROUTES, "GET changes": () => [change("REQ-1", "Hall notes", [closed, op({ index: 1 })])], "GET changes/REQ-1": () => change("REQ-1", "Hall notes", [closed, op({ index: 1 })]) });
  renderApp(<WhatChanged />);
  const row = (await screen.findAllByText("You said no"))[0]!.closest("li")!;
  expect(row).toHaveTextContent("You said no to this before, so I left it as it was");
  await user.click(within(row).getByRole("button", { name: /More actions for/ }));
  expect(await screen.findByRole("menuitem", { name: "Ask again" })).toBeInTheDocument();
});

test.each([
  ["asked", "Already asked", "I already ask you this from another message"],
  ["settled", "Settled since", "This was settled since, so I stopped asking"],
] as const)("a question that is over because it was %s says so with why", async (lapsed, pill, reason) => {
  besidePane({ room: true });
  const closed = op({ index: 0, op: "action.close", status: "undone", lapsed, title: "Book the hall", reason, meta: { owners: [] } });
  fakeApi({ ...ROUTES, "GET changes": () => [change("REQ-1", "Hall notes", [closed, op({ index: 1 })])], "GET changes/REQ-1": () => change("REQ-1", "Hall notes", [closed, op({ index: 1 })]) });
  renderApp(<WhatChanged />);
  const row = (await screen.findAllByText(pill))[0]!.closest("li")!;
  expect(row).toHaveTextContent(reason);
  expect(screen.queryByText("Not answered")).toBeNull();
});

test("someone the person never wrote to reads Not added, with why, and nothing asks about them", async () => {
  besidePane({ room: true });
  const reason = "You haven't written to them, so I didn't add them to People";
  const person = op({ index: 0, op: "person.add", status: "undone", lapsed: "not_added", title: "Wren Harrow", reason, meta: { owners: [] } });
  fakeApi({ ...ROUTES, "GET changes": () => [change("REQ-1", "Hall notes", [person, op({ index: 1 })])], "GET changes/REQ-1": () => change("REQ-1", "Hall notes", [person, op({ index: 1 })]) });
  renderApp(<WhatChanged />);
  const row = (await screen.findAllByText("Not added"))[0]!.closest("li")!;
  expect(row).toHaveTextContent(reason);
  expect(screen.queryByText("Not answered")).toBeNull();
});

test("the row of a mail never says somebody was added who wasn't, nor counts a step that was taken back", async () => {
  besidePane({ room: true });
  const fact = op({ index: 1, op: "fact", title: "The hall opens at nine" });
  const person = op({ index: 0, op: "person.add", status: "undone", lapsed: "not_added", title: "Wren Harrow", reason: "You haven't written to them, so I didn't add them to People" });
  const taken = op({ index: 2, op: "action.add", status: "undone", title: "Ring the hall" });
  const rows = [change("REQ-1", "Hall notes", [person, fact, taken]), change("REQ-2", "Maps of the town", [person])];
  fakeApi({ ...ROUTES, "GET changes": () => rows, "GET changes/REQ-1": () => rows[0], "GET changes/REQ-2": () => rows[1] });
  renderApp(<WhatChanged />);
  expect(await screen.findByText(/Recorded “The hall opens at nine”/)).toBeInTheDocument();
  expect(screen.getByText(/Nothing recorded/)).toBeInTheDocument();
  expect(document.body.textContent).not.toMatch(/Added 1 person|Added person|Added to-do/);
});
