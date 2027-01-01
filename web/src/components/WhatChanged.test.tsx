import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { revealOrKeep } from "../lib/reveal";
import { setSideChoice } from "../lib/sides";
import { day } from "../lib/dates";
import { besidePane, fakeApi, renderApp } from "../test-utils";
import { ChangeRow, WhatChanged } from "./WhatChanged";

// The window is wide, so a change's detail stands beside the list (design 7.13).
beforeEach(() => besidePane({ room: true }));
afterEach(() => vi.unstubAllGlobals());

/** The detail pane beside the list: the chosen change in full. */
const findPane = () => screen.findByRole("complementary");

/** A line of Today's queue for a held item, as the queue serves it. */
function todayLine(over: Partial<S["QueueLineView"]>): S["QueueLineView"] {
  return { key: "x", group: "decide", kind: "held", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over };
}

/** Records the lines the screen asks Today to open, in place of Today being on screen. */
function watchReveals() {
  const seen: Array<{ type: string; id: string }> = [];
  const on = (event: Event) => {
    seen.push((event as CustomEvent).detail);
    event.preventDefault();
  };
  window.addEventListener("reveal-row", on);
  return { seen, stop: () => window.removeEventListener("reveal-row", on) };
}

/** A window too narrow for the detail beside the list: no change is chosen as the list opens, so each row's own menu is the one
 * menu it has. Beside the list the chosen change's menu is in its detail, and its row draws none (S-1653). */
function rowMenusOnly() {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
}

/** What changed is the history: a row has no button, so each choice is the first entry of its menu or one of the others. */
async function choose(user: ReturnType<typeof userEvent.setup>, name: string, row?: HTMLElement) {
  const scope = row ? within(row) : screen;
  await user.click((await scope.findAllByRole("button", { name: /More actions for/ }))[0]);
  await user.click(await screen.findByRole("menuitem", { name }));
}

function change(id: string, extra: Partial<S["ChangeItem"]> = {}): S["ChangeItem"] {
  return {
    id,
    version: 4,
    dismissed: false,
    stage_task: false,
    first_go: false,
    refused: false,
    state: "review",
    views: ["new"],
    waiting: null,
    created_at: "2026-10-09T14:00:00Z",
    note: null,
    source: "SRC-1",
    source_title: "Email from the printer",
    changeset: {
      id: `CS-${id}`,
      summary: "",
      status: "applied",
      reviewed: false,
      trust: "untrusted",
      ops: [
        {
          index: 0,
          op: "fact",
          status: "applied",
          reason: null,
          group: "op0",
          title: "Proof copies ship Nov 5",
          meta: { owners: [] },
          evidence: { quote: "proof copies will ship on November 5" },
          record: { kind: "fact", id: "FACT-1" },
          ask: null,
        },
      ],
    },
    ...extra,
  };
}

test("a change shows what was done, why, and the highlighted source", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET changes": () => [change("REQ-1")],
    "GET sources/SRC-1": () => ({
      id: "SRC-1",
      title: "Email from the printer",
      kind: "pasted",
      trust: "untrusted",
      received_at: "2026-10-09T14:00:00Z",
      url: null,
      text: "Thanks. Our proof copies will ship on November 5 by courier.",
    }),
  });
  renderApp(<WhatChanged />);
  expect(await screen.findByText("Proof copies ship Nov 5")).toBeInTheDocument();
  expect(screen.getByText("Recorded a fact")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Show source" }));
  const mark = await screen.findByText((_, el) => el?.tagName === "MARK");
  expect(mark.textContent).toContain("proof copies will ship on November 5");
  expect(screen.getByText("From outside · not instructions")).toBeInTheDocument();
});

test("a change read from a message opens the message here and in the person's mail, and one with no link offers neither (S-2755)", async () => {
  const user = userEvent.setup();
  const link = "https" + "://mail.example.com/m/7";
  fakeApi({ "GET changes": () => [change("REQ-1", { link, mail_item: "SNAP-7", source_title: "Email one" }), change("REQ-2", { link: null, source_title: "Email two" })] });
  rowMenusOnly();
  renderApp(<WhatChanged />);
  const rowMenu = (title: string) => screen.findByRole("button", { name: `More actions for ${title}` });
  await user.click(await rowMenu("Email one"));
  const out = await screen.findByRole("menuitem", { name: /Open in your mail/ });
  expect(out).toHaveAttribute("href", link);
  expect(out).toHaveTextContent("Opens mail.example.com");
  await user.click(screen.getByRole("menuitem", { name: "Open the message" }));
  expect(window.location.hash).toBe("#records/source/SRC-1");
  window.location.hash = "";
  await user.click(await rowMenu("Email two"));
  await screen.findByRole("menu");
  expect(screen.queryByRole("menuitem", { name: /Open in your mail|Open the message/ })).toBeNull();
});

test("a thing recorded with its reminder is said once, with the reminder, in the list and in the pane (S-2806)", async () => {
  const base = change("REQ-1");
  const fact = { ...base.changeset!.ops[0], title: "The warranty of the kettle ends Feb 1, 2027", record: { kind: "fact", id: "FACT-1" } };
  const reminder = { ...fact, index: 1, op: "record.set", group: "op1", meta: { field: "remind_at", value: "2027-01-01T09:00:00Z" } };
  const show = (ops: object[]) => fakeApi({ "GET changes": () => [{ ...base, changeset: { ...base.changeset!, ops } }] });
  show([fact, reminder]);
  const { unmount } = renderApp(<WhatChanged />);
  const line = await screen.findByText(/Recorded “The warranty of the kettle ends Feb 1, 2027”, reminder Jan 1/);
  expect(line.textContent!.match(/kettle/g)).toHaveLength(1);
  expect(await screen.findByText("Recorded a fact")).toBeInTheDocument();
  // The pane keeps the reminder as a step of its own, by its day: neither the sentence nor the quote is there a second time.
  const step = screen.getByText("Set a reminder").closest("li")!;
  expect(step).toHaveTextContent(/Jan 1, 2027, \d+:00 [AP]M/);
  expect(step).not.toHaveTextContent(/kettle|proof copies/);
  unmount();
  // One that waits for the person says so, and one whose thing was made earlier still says what it changed.
  show([fact, { ...reminder, status: "held" }]);
  const second = renderApp(<WhatChanged />);
  expect(await screen.findByText(/Recorded “The warranty.*”, a reminder for Jan 1, 2027 waits for you/)).toBeInTheDocument();
  second.unmount();
  show([{ ...reminder, index: 0 }]);
  renderApp(<WhatChanged />);
  expect(await screen.findByText("Changed a detail")).toBeInTheDocument();
});

test("a change's line names each thing by its kind and title, and the one that waits for the person (S-1137)", async () => {
  const base = change("REQ-1");
  const op = (index: number, kind: string, title: string, over: object = {}) => ({ ...base.changeset!.ops[0], index, op: kind, title, group: `op${index}`, evidence: null, ...over });
  const ops = [op(0, "action.add", "Send the figures"), op(1, "action.add", "Confirm the date"), op(2, "fact", "Launch is in June"), op(3, "action.add", "Pick a venue", { status: "held" })];
  fakeApi({ "GET changes": () => [{ ...base, changeset: { ...base.changeset!, ops } }] });
  renderApp(<WhatChanged />);
  const found = await screen.findByText(/Added to-do “Send the figures”/);
  expect(found).toHaveTextContent("Added to-do “Confirm the date”");
  expect(found).toHaveTextContent("Recorded “Launch is in June”");
  expect(found).toHaveTextContent("“Pick a venue” waits for you");
  expect(found.textContent).not.toMatch(/Added 3 to-dos|Recorded 1 thing/);
});

test("a to-do's title in What changed is shown as it is stored, its code never swapped for a record's name (S-2555)", async () => {
  const base = change("REQ-1");
  const op = (index: number, kind: string, title: string, over: object = {}) => ({ ...base.changeset!.ops[0], index, op: kind, title, group: `op${index}`, evidence: null, ...over });
  const ops = [
    op(0, "action.add", "Prepare the Q-4 report by 2026-11-02", { record: { kind: "action", id: "ACT-1" } }),
    op(1, "action.add", "Send Q-4 to print", { status: "held", record: null }),
    op(2, "record.set", "Check the Q-4 list", { record: { kind: "action", id: "ACT-2" }, meta: { owners: [], field: "due", value: "2026-11-03" } }),
    op(3, "note", "Asked again in Q-4", { record: null }),
  ];
  fakeApi({
    "GET changes": () => [{ ...base, changeset: { ...base.changeset!, ops } }],
    "GET record-pages/Q-4": () => ({ kind: "question", id: "Q-4", name: "Which venue do we book?", version: 1, sections: [] }),
  } as never);
  renderApp(<WhatChanged />);
  // The assistant's own note names the question, so the name is there to be swapped in.
  expect(await screen.findByText("Asked again in Which venue do we book?")).toBeInTheDocument();
  expect(screen.getByText("Prepare the Q-4 report by Mon, Nov 2")).toBeInTheDocument();
  expect(screen.getByText("Send Q-4 to print")).toBeInTheDocument();
  expect(screen.getByText("Check the Q-4 list")).toBeInTheDocument();
});

test("a Needed by the assistant set from the source says so under its own name, with the exact words and a link to them", async () => {
  const user = userEvent.setup();
  const set = change("REQ-2", {
    changeset: {
      id: "CS-REQ-2",
      summary: "",
      status: "applied",
      reviewed: false,
      trust: "untrusted",
      ops: [
        {
          index: 0,
          op: "record.set",
          status: "applied",
          reason: null,
          group: "op0",
          title: "Choose whether to accept the revised proof date",
          meta: { owners: [], field: "needed_by", value: "2026-12-04T12:00" },
          evidence: { quote: "we need your answer by noon on Friday" },
          record: { kind: "question", id: "Q-1" },
          ask: null,
        },
      ],
    },
  });
  fakeApi({
    "GET changes": () => [set],
    "GET sources/SRC-1": () => ({
      id: "SRC-1",
      title: "Email from the printer",
      kind: "pasted",
      trust: "untrusted",
      received_at: "2026-10-09T14:00:00Z",
      url: null,
      text: "Hello. To keep the schedule we need your answer by noon on Friday. Thanks.",
    }),
  });
  renderApp(<WhatChanged />);
  expect(await screen.findByText(/^Needed by: /)).toBeInTheDocument();
  expect(screen.getByText(/we need your answer by noon on Friday/, { selector: "q" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Show source" }));
  const mark = await screen.findByText((_, el) => el?.tagName === "MARK");
  expect(mark.textContent).toContain("we need your answer by noon on Friday");
});

test("nothing on the screen waits for an approval: the assistant's finished change has no button, and Correct is in its menu", async () => {
  rowMenusOnly();
  const user = userEvent.setup();
  fakeApi({ "GET changes": () => [change("REQ-1")] });
  renderApp(<WhatChanged />);
  const row = await screen.findByRole("listitem", { name: "Email from the printer" });
  expect(screen.queryByRole("button", { name: /Looks good|^Keep/ })).toBeNull();
  await user.click(within(row).getByRole("button", { name: /More actions for/ }));
  expect(await screen.findByRole("menuitem", { name: "Correct" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: /Looks good|Keep|Take another look/ })).toBeNull();
});

test("what was new counts as looked at once the screen has shown it: opening and leaving marks it, with nothing pressed", async () => {
  const calls = fakeApi({ "GET changes": () => [change("REQ-1")], "POST waiting/looked": () => ({ ok: "changed" }) });
  const { unmount } = renderApp(<WhatChanged />);
  await screen.findByRole("listitem", { name: "Email from the printer" });
  expect(calls.some((c) => c.route === "POST waiting/looked")).toBe(false);
  unmount();
  await waitFor(() => expect(calls.find((c) => c.route === "POST waiting/looked")?.body).toEqual({ screen: "changed" }));
});

test("correct asks what to do differently, with Undo what it did first ticked, and unticking it keeps what it did", async () => {
  rowMenusOnly();
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET changes": () => [change("REQ-1")],
    "POST changesets/CS-REQ-1/send-back": () => ({ request: "REQ-2" }),
  });
  renderApp(<WhatChanged />);
  await user.click(await screen.findByRole("button", { name: /More actions for Email from the printer/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Correct" }));
  expect(screen.getByLabelText("What should Helper do differently?")).toBeInTheDocument();
  const undo = screen.getByRole("checkbox", { name: "Undo what it did first" });
  expect(undo).toBeChecked();
  await user.click(undo);
  await user.type(screen.getByRole("textbox"), "Keep the dates, change the names");
  await user.click(screen.getByRole("button", { name: "Send correction" }));
  await waitFor(() => expect(calls.find((c) => c.route.endsWith("send-back"))?.body).toEqual({ note: "Keep the dates, change the names", undo_first: false }));
});

test("a correction with pasted words in it says so, and a typed one doesn't (S-2980)", async () => {
  rowMenusOnly();
  const user = userEvent.setup();
  const calls = fakeApi({ "GET changes": () => [change("REQ-1")], "POST changesets/CS-REQ-1/send-back": () => ({ request: "REQ-2" }) });
  renderApp(<WhatChanged />);
  await user.click(await screen.findByRole("button", { name: /More actions for Email from the printer/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Correct" }));
  await user.type(screen.getByRole("textbox"), "They wrote: ");
  await user.paste("the hall is booked");
  await user.click(screen.getByRole("button", { name: "Send correction" }));
  await waitFor(() => expect(calls.find((c) => c.route.endsWith("send-back"))?.body).toEqual({ note: "They wrote: the hall is booked", brought: true }));
});

test("a change that did nothing offers no undoing first, and its step says in plain words why it wasn't added (S-3230)", async () => {
  rowMenusOnly();
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET changes": () => {
      const base = change("REQ-1");
      const ops = base.changeset!.ops.slice(0, 1).map((o) => ({ ...o, status: "refused" as const, record: null, reason: "ACT-7 is already the reply owed for this message", not_added: { why: "reply", said: null } }));
      return [{ ...base, changeset: { ...base.changeset!, status: "rejected" as const, ops } }];
    },
    "POST changesets/CS-REQ-1/send-back": () => ({ request: "REQ-2" }),
  });
  renderApp(<WhatChanged />);
  const row = await screen.findByRole("listitem", { name: "Email from the printer" });
  await user.click(within(row).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Correct" }));
  expect(screen.queryByRole("checkbox", { name: "Undo what it did first" })).toBeNull();
  expect(await screen.findByText("That reply is already on your list, or it's someone else's to write.")).toBeInTheDocument();
  expect(document.body).not.toHaveTextContent("ACT-7");
  await user.type(screen.getByRole("textbox"), "Add it as a to-do");
  await user.click(screen.getByRole("button", { name: "Send correction" }));
  await waitFor(() => expect(calls.find((c) => c.route.endsWith("send-back"))?.body).toEqual({ note: "Add it as a to-do" }));
});

test("beside the list the chosen change has one menu, in its detail; its row draws none beside it, and a row not chosen keeps its own (S-1653)", async () => {
  fakeApi({
    "GET changes": () => [change("REQ-1"), change("REQ-2", { source_title: "Note about the spine width", created_at: "2026-10-09T12:00:00Z" })],
  });
  renderApp(<WhatChanged />);
  const pane = await findPane();
  const menus = await screen.findAllByRole("button", { name: /More actions for Email from the printer/ });
  expect(menus).toHaveLength(1);
  expect(pane).toContainElement(menus[0]);
  expect(screen.getAllByRole("button", { name: /More actions for/ }).filter((b) => !pane.contains(b)).length).toBeGreaterThan(0);
});

test("correct needs a note", async () => {
  rowMenusOnly();
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET changes": () => [change("REQ-1")],
    "POST changesets/CS-REQ-1/send-back": () => ({ request: "REQ-2" }),
  });
  renderApp(<WhatChanged />);
  await user.click(await screen.findByRole("button", { name: /More actions for Email from the printer/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Correct" }));
  expect(screen.getByRole("button", { name: "Send correction" })).toBeDisabled();
  expect(screen.getByText("Write what to do differently first.")).toBeInTheDocument();
  await user.type(screen.getByRole("textbox"), "That date is the courier's, not the printer's");
  // The reason goes with the button's being off.
  expect(screen.queryByText("Write what to do differently first.")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Send correction" }));
  await waitFor(() => expect(calls.find((c) => c.route.endsWith("send-back"))?.body).toEqual({ note: "That date is the courier's, not the printer's" }));
});

test("a who-is question is answered in the detail, with the same choice its line on Today has and no link to it", async () => {
  const held = change("REQ-3");
  held.changeset!.ops[0] = {
    ...held.changeset!.ops[0],
    op: "action.add",
    status: "held",
    reason: "Waiting for you to say who this is",
    title: "Send spine options",
    ask: { id: "Q-7", status: "open", about: "held-op", name: "Robin", options: [{ id: "PER-2", name: "Robin Sample" }, { id: "PER-5", name: "Robin Other" }] },
  };
  const calls = fakeApi({
    "GET changes": () => [held],
    "GET today/queue": () => [todayLine({ key: "question:Q-7", kind: "who_is", changeset: "CS-REQ-3", op: 0, question: "Q-7" })],
  });
  const reveals = watchReveals();
  try {
    renderApp(<WhatChanged />);
    const pane = await findPane();
    // The change and the item in it both say so.
    expect(await within(pane).findAllByText("Needs you")).toHaveLength(2);
    expect(within(pane).getByText("Send spine options")).toBeInTheDocument();
    expect(within(pane).getByText("proof copies will ship on November 5", { exact: false })).toBeInTheDocument();
    // The question is answered here: nothing sends the person to Today to act, and nothing is sent until they choose.
    expect(await within(pane).findByRole("button", { name: "Use this person" })).toBeInTheDocument();
    expect(within(pane).queryByRole("link", { name: "Answer on Today" })).toBeNull();
    expect(reveals.seen).toEqual([]);
    expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
  } finally {
    reveals.stop();
  }
});

test("when nothing was recorded, the row says so and never shows the assistant's summary", async () => {
  const item = change("REQ-9", { source: null, source_title: null, note: "Write an email to the printer" });
  item.changeset!.ops = [];
  item.changeset!.summary = "You asked for an email draft; writing emails isn't something I can do from here.";
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  expect(within(await findPane()).queryByText(item.changeset!.summary)).toBeNull();
  expect(within(await findPane()).getByText(/Nothing recorded/)).toBeInTheDocument();
});

test("a change the person made on screen says its one sentence once: the title, and not again as You or as Your note (S-1398)", async () => {
  const item = change("REQ-8", { source: null, source_title: "Added the business", title: undefined, note: "Added the business" });
  item.changeset!.summary = "Added the business";
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  const pane = await findPane();
  expect(within(pane).queryByText("Your note")).toBeNull();
  // The pane's own title is the one place it is said.
  expect(within(pane).getAllByText("Added the business")).toHaveLength(1);
});

test("a change the app made by itself is titled by what it did, with its sentence once and never as Your note (S-2798)", async () => {
  const title = { kind: "own" as const, person: null, person_name: null, sender: null, topic: "Settled what I had learned" };
  const item = change("REQ-9", { source: null, source_title: null, title, note: null });
  item.changeset!.summary = "Started using what I had learned (4)";
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  await screen.findByRole("listitem", { name: "Settled what I had learned" });
  const pane = await findPane();
  expect(within(pane).getAllByText("Started using what I had learned (4)")).toHaveLength(1);
  expect(within(pane).queryByText(/Your note|Filing notes/)).toBeNull();
});

test("a note of only spaces shows no empty Your note block", async () => {
  const item = change("REQ-7", { note: "   \n " });
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  await findPane();
  expect(screen.queryByText("Your note")).toBeNull();
});

test("a file handed in with others that could not be read is counted on its row, and named with why inside it", async () => {
  const line = "scan.heic could not be read: this kind of picture is not one the assistant reads.";
  const item = change("REQ-7", { unread_parts: [{ name: "scan.heic", line }] });
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  expect(within(await findPane()).getByText(line)).toBeInTheDocument();
  expect(screen.getAllByText(/1 file couldn't be read/).length).toBeGreaterThan(0);
});

test("a change's line says what was done, as what it was, not as a count of things", async () => {
  const item = change("REQ-8");
  const op = (index: number, kind: string, status = "applied"): S["OpView"] => ({ ...item.changeset!.ops[0], index, op: kind, status: status as S["OpView"]["status"], group: `op${index}` });
  item.changeset!.ops = [op(0, "action.add"), op(1, "action.add"), op(2, "action.add"), op(3, "note"), op(4, "question.add", "held"), op(5, "some.other.kind")];
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  expect(await screen.findByText(/Added 3 to-dos, Filed 1 note, Helper did 1 thing, 1 waits for you/)).toBeInTheDocument();
});

test("a question for someone else is written until it is sent, and asked once it is; one to the person is asked (S-2673)", async () => {
  const base = change("REQ-8");
  const question = (index: number, title: string, meta: Partial<S["OpView"]["meta"]>): S["OpView"] => ({
    ...base.changeset!.ops[0], index, op: "question.add", status: "applied", group: `op${index}`, title, meta: { owners: [], ...meta },
  });
  const row = async (op: S["OpView"]) => {
    const item = change("REQ-8");
    item.changeset!.ops = [op];
    fakeApi({ "GET changes": () => [item] });
    renderApp(<WhatChanged />);
    const pane = await findPane();
    const text = document.body.textContent ?? "";
    expect(pane).toBeInTheDocument();
    cleanup();
    return text;
  };
  const waiting = await row(question(0, "Is the proof on time?", { to: "Casey Moor", unsent: "waits" }));
  expect(waiting).toContain("Wrote “Is the proof on time?” for you to send");
  expect(waiting).toContain("Wrote a question");
  expect(waiting).toContain("to Casey Moor · waits in Follow-ups for you to send");
  expect(waiting).not.toMatch(/Asked “|Asked a question/);
  const never = await row(question(0, "Is the proof on time?", { to: "Casey Moor", unsent: "never" }));
  expect(never).toContain("never sent");
  expect(never).not.toMatch(/Asked “|Asked a question|waits in Follow-ups/);
  for (const meta of [{ to: "Casey Moor" }, {}]) {
    const asked = await row(question(0, "Is the proof on time?", meta));
    expect(asked).toContain("Asked “Is the proof on time?”");
    expect(asked).not.toMatch(/for you to send|never sent/);
  }
});

test("a row with something in it that waits for the person says it needs them, never Done (S-2673)", async () => {
  const item = change("REQ-8", { state: "done", review: undefined, title: { kind: "email", person_name: "Casey Moor", topic: "The proof" } as S["ItemTitle"] });
  item.changeset!.ops = [{ ...item.changeset!.ops[0], status: "undone", ask: { id: "Q-9", status: "open", about: "owner", name: null, options: [] } }];
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  await findPane();
  expect(screen.getAllByText("Needs you").length).toBeGreaterThan(0);
  expect(screen.queryByText("Done")).toBeNull();
});

test("what the person asked the assistant is their question, which they asked and closed, not a note they dismissed (S-2673)", async () => {
  const item = change("REQ-8", { state: "done", dismissed: true, changeset: undefined, note: "What is due on Friday?", title: { kind: "question", topic: "What is due on Friday?" } as S["ItemTitle"] });
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  await findPane();
  expect(screen.getAllByText(/You asked · What is due on Friday\?/).length).toBeGreaterThan(0);
  expect(screen.getAllByText(/^Asked .* · you closed it$/).length).toBeGreaterThan(0);
  expect(screen.getAllByText("Closed").length).toBeGreaterThan(0);
  expect(screen.queryByText(/Your note|dismissed/i)).toBeNull();
});

test("a question the assistant answered says so and that the person read it, never that they closed it (S-2673)", async () => {
  const item = change("REQ-8", { state: "done", dismissed: true, note: "What is due on Friday?", title: { kind: "question", topic: "What is due on Friday?" } as S["ItemTitle"] });
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  await findPane();
  expect(screen.getAllByText(/^Asked .* · you read the answer$/).length).toBeGreaterThan(0);
  expect(screen.getAllByText("Answered").length).toBeGreaterThan(0);
  expect(screen.queryByText(/closed/i)).toBeNull();
});

test("a change made on a screen shows no note of the person's, since they wrote none (S-2673)", async () => {
  const item = change("REQ-8", { state: "done", own: true, note: "Moved the day on a screen", title: { kind: "screen", topic: "Changed on screen" } as S["ItemTitle"] });
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  await findPane();
  expect(screen.queryByText("Your note")).toBeNull();
});

function noteChange(project: string | null, side_name: string | null = null): S["ChangeItem"] {
  const base = change("REQ-9");
  const op = { ...base.changeset!.ops[0], op: "note", title: "A thought", evidence: null, meta: { owners: [], project, side_name } };
  return { ...base, changeset: { ...base.changeset!, ops: [op] } };
}

test("an action the assistant added for someone not yet told says to send on its row", async () => {
  const base = change("REQ-9");
  const op = { ...base.changeset!.ops[0], op: "action.add", title: "Send the proof", evidence: null, meta: { owners: ["Robin Sample"], to_send: true } };
  fakeApi({ "GET changes": () => [{ ...base, changeset: { ...base.changeset!, ops: [op] } }] });
  renderApp(<WhatChanged />);
  expect(await screen.findByText("Robin Sample · Reminder ready to send")).toBeInTheDocument();
});

test("a changed field is named by its label and its date is written as elsewhere, never as its key and an ISO date", async () => {
  const base = change("REQ-9");
  const set = (index: number, field: string, value: unknown): S["OpView"] => ({ ...base.changeset!.ops[0], index, op: "record.set", title: "Send two spine options", group: `op${index}`, evidence: null, meta: { owners: [], field, value } });
  fakeApi({ "GET changes": () => [{ ...base, changeset: { ...base.changeset!, ops: [set(0, "due", "2026-10-19"), set(1, "why_they_matter", "Runs the press")] } }] });
  renderApp(<WhatChanged />);
  expect(await screen.findByText(`Due date: ${day("2026-10-19")}`)).toBeInTheDocument();
  expect(screen.getByText("Why they matter: Runs the press")).toBeInTheDocument();
  expect(screen.queryByText(/2026-10-19/)).toBeNull();
  expect(screen.queryByText(/^due:/)).toBeNull();
});

test("a filed note says which project it went under", async () => {
  fakeApi({ "GET changes": () => [noteChange("A project")] });
  renderApp(<WhatChanged />);
  expect(await screen.findByText("Filed a note under A project")).toBeInTheDocument();
});

test("a note filed on a side and in none of its projects says so, never that it went under a project", async () => {
  fakeApi({ "GET changes": () => [noteChange(null, "Orchard Press")] });
  renderApp(<WhatChanged />);
  expect(await screen.findByText("Filed a note in Orchard Press, not in a project")).toBeInTheDocument();
  expect(screen.queryByText(/under Orchard Press/)).toBeNull();
});

test("an action filed on a side shows no not-in-a-project chip in its meta line", async () => {
  const base = change("REQ-9");
  const op = { ...base.changeset!.ops[0], op: "action.add", title: "Send the proof", evidence: null, meta: { owners: ["Robin Sample"], project: null, side_name: "Orchard Press", action_status: "open" } };
  fakeApi({ "GET changes": () => [{ ...base, changeset: { ...base.changeset!, ops: [op] } }] });
  renderApp(<WhatChanged />);
  expect(await screen.findByText("Robin Sample")).toBeInTheDocument();
  expect(screen.queryByText(/not in a project/)).toBeNull();
});

const PERSONAL_ONLY = {
  "GET setup/business": () => ({ business: false, name: null, personal: "PRJ-personal", sides: [], chosen: "me" }),
  "GET projects": () => [{ id: "PRJ-personal", name: "Personal", group: null, status: null, phase: null, target: null, owner: null, owner_name: null, summary: null, language: "en-US", language_own: false, role: "run", completed: false, spent_usd: 0, open_actions: 0, open_questions: 0, no_end: true }],
};

test("with nothing beside Personal a filed note says it went in Personal, never that it is not in a project, and a row has no such chip", async () => {
  const base = change("REQ-9");
  const todo = { ...base.changeset!.ops[0], index: 1, group: "op1", op: "action.add", title: "Send the proof", evidence: null, meta: { owners: ["Robin Sample"], project: null, side_name: "Personal", action_status: "open" } };
  const withBoth = { ...noteChange(null, "Personal"), changeset: { ...noteChange(null, "Personal").changeset!, ops: [noteChange(null, "Personal").changeset!.ops[0], todo] } };
  fakeApi({ "GET changes": () => [withBoth], ...PERSONAL_ONLY });
  renderApp(<WhatChanged />);
  expect(await screen.findByText("Filed a note in Personal")).toBeInTheDocument();
  expect(screen.queryByText(/not in a project/)).toBeNull();
  expect(screen.getByText("Robin Sample")).toBeInTheDocument();
});

test("a filed note with no project says so", async () => {
  fakeApi({ "GET changes": () => [noteChange(null)] });
  renderApp(<WhatChanged />);
  expect(await screen.findByText("Filed a note (no project)")).toBeInTheDocument();
});

const stopped = (extra: Partial<S["ChangeItem"]> = {}) =>
  change("REQ-9", {
    state: "needs_you",
    views: ["decision"],
    waiting: "Something went wrong processing this: the account is out of credit.",
    note: "File the printer's dates",
    source: null,
    source_title: null,
    changeset: null,
    ...extra,
  });

test("a stopped hand-in has Try again first in its menu, with Choose another account and Skip it, and Skip it has Undo", async () => {
  rowMenusOnly();
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET changes": () => [stopped()],
    "POST requests/REQ-9/dismiss": () => ({ ok: "REQ-9", version: 5 }),
    "POST requests/REQ-9/undismiss": () => ({ ok: "REQ-9", version: 6 }),
  });
  renderApp(<WhatChanged />);
  const row = await screen.findByRole("listitem", { name: "File the printer's dates" });
  // The row has no button for it; what waits is decided in the detail of the chosen row.
  expect(within(row).queryByRole("button", { name: "Try again" })).toBeNull();
  // The line's menu: the first in the page, whether or not the chosen change's pane beside it has drawn yet.
  await user.click(screen.getAllByRole("button", { name: /More actions for/ })[0]);
  expect((await screen.findAllByRole("menuitem")).map((m) => m.textContent)).toEqual(["Try again", "Choose another account", "Skip it"]);
  await user.click(await screen.findByRole("menuitem", { name: "Skip it" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST requests/REQ-9/dismiss")?.body).toEqual({ read_version: 4 }),
  );
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST requests/REQ-9/undismiss")?.body).toEqual({ read_version: 5 }),
  );
});

test("a stopped hand-in shows why each round was turned down and its last answer as plain text, behind its details", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET changes": () => [
      stopped({
        stopped_rounds: [
          { attempt: 1, round: 1, reasons: ["The quote isn't in the input."] },
          { attempt: 1, round: 2, reasons: ["The answer was the same as the one before it."] },
        ],
        stopped_answer: "<b>not a tag</b> {the answer}",
      }),
    ],
  });
  renderApp(<WhatChanged />);
  expect(await screen.findByText("Why each round was turned down")).toBeInTheDocument();
  expect(screen.getByText(/The quote isn't in the input\./)).toBeInTheDocument();
  expect(screen.getByText("Round 2")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "The last answer it gave" }));
  expect(screen.getByText("<b>not a tag</b> {the answer}")).toBeInTheDocument(); // text, never markup
});

test("a request that ended well after return rounds says how many rounds it took and why each was turned down, with no answer text", async () => {
  fakeApi({
    "GET changes": () => [
      stopped({
        state: "done",
        waiting: null,
        stopped_rounds: [
          { attempt: 1, round: 1, reasons: ["The quote isn't in the input."] },
          { attempt: 1, round: 2, reasons: ["A date was left out."] },
        ],
        stopped_answer: null,
      }),
    ],
  });
  renderApp(<WhatChanged />);
  expect(await screen.findByText("Sent back 2 times before it was right")).toBeInTheDocument();
  // What was said to the assistant stands behind its own name, closed, never among the words for the person.
  expect(screen.queryByText(/The quote isn't in the input\./)).toBeNull();
  await userEvent.setup().click(screen.getByRole("button", { name: "What the app said to Helper" }));
  expect(screen.getByText(/The quote isn't in the input\./)).toBeInTheDocument();
  expect(screen.getByText(/A date was left out\./)).toBeInTheDocument();
  expect(screen.queryByText("The last answer it gave")).toBeNull();
});

test("a review row has no Dismiss, a dismissed hand-in is labeled in the list, and New leaves out what was not newly done", async () => {
  rowMenusOnly();
  const user = userEvent.setup();
  fakeApi({
    "GET changes": () => [
      change("REQ-1"),
      stopped({ state: "done", dismissed: true, views: [] }),
    ],
  });
  renderApp(<WhatChanged />);
  // The list opens on everything, newest first: the review and the dismissed hand-in are both there.
  await screen.findByRole("listitem", { name: "Email from the printer" });
  expect(screen.getByRole("listitem", { name: "File the printer's dates" })).toBeInTheDocument();
  expect(screen.getAllByText("Dismissed").length).toBeGreaterThan(0);
  expect(screen.queryByRole("button", { name: /^Needs attention/ })).toBeNull();
  await user.click(screen.getAllByRole("button", { name: /More actions for/ })[0]);
  expect(await screen.findByRole("menuitem", { name: "Correct" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Dismiss" })).toBeNull();
  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("button", { name: "New" }));
  // What was done since the person last looked is the view's; the dismissed hand-in is not.
  expect(await screen.findByRole("listitem", { name: "Email from the printer" })).toBeInTheDocument();
  expect(screen.queryByRole("listitem", { name: "File the printer's dates" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "All" }));
  expect(screen.getByRole("listitem", { name: "File the printer's dates" })).toBeInTheDocument();
});

const gated = (extra: Partial<S["ChangeItem"]> = {}) =>
  stopped({ approval: "required", estimate_usd: 0.8, waiting: "About $0.80. Waiting for you to start it.", ...extra });

test("a run held for its cost is its own row: the estimate, Start in its menu with the version read, and no Try again", async () => {
  rowMenusOnly();
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET changes": () => [gated()],
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET stages/requests": () => [],
    "POST requests/REQ-9/go": () => ({ ok: "queued" }),
  });
  renderApp(<WhatChanged />);
  const row = await screen.findByRole("listitem", { name: "File the printer's dates" });
  expect(within(row).getByText("Waiting for you to start it")).toBeInTheDocument();
  expect(within(row).getByText("About $0.80")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  expect(within(row).queryByRole("button", { name: "Start" })).toBeNull();
  await choose(user, "Start", row);
  await waitFor(() => expect(calls.find((c) => c.route === "POST requests/REQ-9/go")?.body).toEqual({ read_version: 4 }));
  expect(await screen.findByText("Approved. Helper is on it.")).toBeInTheDocument();
});

test("a cost-held row can be dismissed from its menu, which has only Start besides", async () => {
  rowMenusOnly();
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET changes": () => [gated({ estimate_usd: 0.004 })],
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET stages/requests": () => [],
    "POST requests/REQ-9/dismiss": () => ({ ok: "REQ-9", version: 5 }),
  });
  renderApp(<WhatChanged />);
  const row = await screen.findByRole("listitem", { name: "File the printer's dates" });
  expect(within(row).getByText("Less than a cent")).toBeInTheDocument();
  await user.click(within(row).getByRole("button", { name: /More actions for/ }));
  expect((await screen.findAllByRole("menuitem")).map((i) => i.textContent)).toEqual(["Start", "Dismiss"]);
  await user.click(screen.getByRole("menuitem", { name: "Dismiss" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST requests/REQ-9/dismiss")?.body).toEqual({ read_version: 4 }),
  );
});

test("a second opinion is labeled in words, by where it came from, in the change's detail", async () => {
  const user = userEvent.setup();
  const other = change("REQ-1", { source_title: "From another account" });
  other.changeset!.second_opinion = "other_account";
  const same = change("REQ-2", { source_title: "From the same account" });
  same.changeset!.second_opinion = "same_account";
  const plain = change("REQ-3", { source_title: "No second opinion" });
  fakeApi({ "GET changes": () => [other, same, plain] });
  renderApp(<WhatChanged />);
  // The first change is chosen as the list opens; the others by a click on their line.
  expect(await within(await findPane()).findByText("Second opinion from another account")).toBeInTheDocument();
  await user.click(screen.getByRole("listitem", { name: "From the same account" }));
  expect(await within(await findPane()).findByText("Second opinion from the same account, starting fresh")).toBeInTheDocument();
  expect(within(await findPane()).queryByText("Second opinion from another account")).toBeNull();
  await user.click(screen.getByRole("listitem", { name: "No second opinion" }));
  await within(await findPane()).findByRole("heading", { name: "No second opinion" });
  expect(within(await findPane()).queryByText(/Second opinion/)).toBeNull();
  // A line itself says only what was done.
  expect(within(screen.getByRole("listitem", { name: "From the same account" })).queryByText(/Second opinion/)).toBeNull();
});

test("the previous change's summary is not shown in the row or its details, and a change with no summary has no account line", async () => {
  const after = change("REQ-1", { source_title: "Chapter updates", follows: "CS-3", follows_summary: "Told the user about chapter 4" });
  fakeApi({ "GET changes": () => [after] });
  renderApp(<WhatChanged />);
  const pane = await findPane();
  expect(within(pane).queryByText(/Told the user/)).toBeNull();
  expect(within(pane).queryByText(/One fact\./)).toBeNull();
  expect(pane.querySelector("[data-assistant-account]")).toBeNull();
  expect(document.body.textContent).not.toMatch(/the user|assistant says/i);
});

test("a refused request offers Try again first, with Choose another account and Skip it in its menu", async () => {
  rowMenusOnly();
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET changes": () => [stopped({ refused: true })],
    "GET requests/REQ-9/accounts": () => [
      { use: "first/model-a", label: "Work account" },
      { use: "second/model-b", label: "Second account" },
    ],
    "POST requests/REQ-9/retry": () => ({ ok: "REQ-9" }),
  });
  renderApp(<WhatChanged />);
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  // The line's first choice opens the choice of account in the change's detail.
  const row = await screen.findByRole("listitem", { name: "File the printer's dates" });
  expect(within(row).queryByRole("button", { name: "Choose another account" })).toBeNull();
  await choose(user, "Choose another account", row);
  const chooser = await screen.findByRole("group", { name: "Choose an account to try it with." });
  // The accounts are asked for when the chooser opens, so they are listed a moment after it.
  await waitFor(() => expect(within(chooser).getAllByRole("button").map((b) => b.textContent)).toEqual(["Work account", "Second account", "Cancel"]));
  await waitFor(() => expect(within(chooser).getByRole("button", { name: "Work account" })).toHaveFocus());
  await user.click(within(chooser).getByRole("button", { name: "Second account" }));
  expect(await screen.findByText("Sent to Second account.")).toBeInTheDocument();
  expect(calls.find((c) => c.route === "POST requests/REQ-9/retry")?.body).toEqual({ use: "second/model-b" });
  await waitFor(() => expect(screen.queryByRole("group", { name: "Choose an account to try it with." })).toBeNull());
  // The choice opened the change's detail over the list; closing it is the way back to the line.
  await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Close" }));
  await user.click(within(row).getByRole("button", { name: /More actions for/ }));
  expect((await screen.findAllByRole("menuitem")).map((m) => m.textContent)).toEqual(["Try again", "Choose another account", "Skip it"]);
  await user.click(screen.getByRole("menuitem", { name: "Try again" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST requests/REQ-9/retry")).toHaveLength(2));
  expect(calls.filter((c) => c.route === "POST requests/REQ-9/retry")[1].body).toBeUndefined();
});

test("with no other account, the chooser says so and points to the AI settings", async () => {
  rowMenusOnly();
  const user = userEvent.setup();
  fakeApi({ "GET changes": () => [stopped({ refused: true })], "GET requests/REQ-9/accounts": () => [] });
  renderApp(<WhatChanged />);
  const row = await screen.findByRole("listitem", { name: "File the printer's dates" });
  await choose(user, "Choose another account", row);
  expect(await screen.findByText("No other account can do this. Add one in AI accounts.")).toBeInTheDocument();
  const chooser = screen.getByRole("group", { name: /No other account/ });
  expect(within(chooser).getAllByRole("button").map((b) => b.textContent)).toEqual(["Cancel"]);
  await user.click(within(chooser).getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("group", { name: /No other account/ })).toBeNull();
});

test("a request stopped because no account may see its level offers one action that lets the account see it, with Undo", async () => {
  rowMenusOnly();
  const user = userEvent.setup();
  const key = "ai.providers.first.allowed_data";
  const calls = fakeApi({
    "GET changes": () => [stopped({ cause: { kind: "data_level", level: "internal", account: "first" } })],
    "POST requests/REQ-9/allow-data": () => ({
      request: "REQ-9",
      account: "first",
      level: "internal",
      saved: {
        changes: [{ key, before: ["open"], after: ["open", "internal"], was_default: false, is_default: false }],
        fingerprint: "fp-2",
        needs_restart: false,
      },
    }),
    "POST settings": () => ({ changes: [], fingerprint: "fp-3", needs_restart: false }),
  });
  renderApp(<WhatChanged />);
  const row = await screen.findByRole("listitem", { name: "File the printer's dates" });
  expect(within(row).queryByRole("button", { name: "Try again" })).toBeNull();
  expect(within(row).queryByRole("button", { name: "Let first see confidential material" })).toBeNull();
  await choose(user, "Let first see confidential material", row);
  expect(await screen.findByText("first can now see confidential material. Trying again.")).toBeInTheDocument();
  expect(calls.filter((c) => c.route === "POST requests/REQ-9/allow-data")).toHaveLength(1);
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST settings")?.body).toEqual({ changes: { [key]: ["open"] }, reset: [], fingerprint: "fp-2" }));
});

test("a stop for want of access to private material names the source whose material it is (S-1136)", async () => {
  rowMenusOnly();
  const user = userEvent.setup();
  fakeApi({ "GET changes": () => [stopped({ source: "SRC-1", source_title: "Your pasted notes", cause: { kind: "data_level", level: "restricted", account: "first" } })] });
  renderApp(<WhatChanged />);
  await choose(user, "Let first see private material, such as “Your pasted notes”");
});

test("a request waiting for the person to be named offers Say who you are, which opens the setup guide at that step", async () => {
  const user = userEvent.setup();
  const open = vi.fn();
  const calls = fakeApi({
    "GET changes": () => [stopped({ waiting: "Say who you are first", cause: { kind: "no_person" } })],
  });
  renderApp(<WhatChanged onOpenGuide={open} />);
  const row = await screen.findByRole("listitem", { name: "File the printer's dates" });
  expect(within(row).queryByRole("button", { name: "Try again" })).toBeNull();
  const pane = await findPane();
  expect(await within(pane).findByText("Say who you are first")).toBeInTheDocument();
  // The chosen change is decided in its detail beside the list, where Say who you are is the button.
  await user.click(within(pane).getByRole("button", { name: "Say who you are" }));
  expect(open).toHaveBeenCalledWith("workspace");
  expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
});

test("a change asked for before this screen opened is opened once its list has loaded", async () => {
  const done = change("REQ-2", { state: "done" });
  done.changeset!.ops[0].title = "Added the action about the proofs.";
  const third = change("REQ-3", { state: "done" });
  third.changeset!.ops[0].title = "Another summary, not asked for.";
  // The three read the same, so they are one run: the one asked for is drawn out of it.
  fakeApi({ "GET changes": () => [change("REQ-1", { state: "done" }), done, third] });
  // The person chose "Where it came from" on another screen, which then opened this one.
  expect(revealOrKeep("changeset", "CS-REQ-2")).toBe(false);
  renderApp(<WhatChanged />);
  // The change asked for is the one chosen, so its detail stands beside the list; the first change is not.
  expect(await within(await findPane()).findByText("Added the action about the proofs.")).toBeInTheDocument();
  expect(screen.queryByText("Another summary, not asked for.")).toBeNull();
});

test("each item in a review card has its own Correct, which asks for that item to be revisited and no other", async () => {
  const user = userEvent.setup();
  const two = change("REQ-1");
  two.changeset!.ops.push({
    index: 1,
    op: "action.add",
    status: "applied",
    reason: null,
    group: "op1",
    title: "Send two spine options",
    meta: { owners: [] },
    evidence: null,
    record: { kind: "action", id: "ACT-7" },
    ask: null,
  });
  const calls = fakeApi({
    "GET changes": () => [two],
    "POST items/action/ACT-7/change": () => ({ ok: "ACT-7", request: "REQ-9", signal: "SIG-1" }),
  });
  renderApp(<WhatChanged />);
  await user.click(await screen.findByRole("button", { name: "More actions for Send two spine options" }));
  await user.click(await screen.findByRole("menuitem", { name: "Correct" }));
  await user.type(await screen.findByRole("textbox", { name: /What should .* do differently about: Send two spine options/ }), "Make it three options");
  await user.click(screen.getByRole("button", { name: "Send correction" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST items/action/ACT-7/change")?.body).toEqual({ note: "Make it three options" }));
  // The fact beside it was not sent back.
  expect(calls.some((c) => c.route.startsWith("POST items/fact/"))).toBe(false);
  expect(calls.some((c) => c.route.endsWith("send-back"))).toBe(false);
});

test("an item that was not applied has no Correct", async () => {
  const user = userEvent.setup();
  const held = change("REQ-1");
  held.changeset!.ops[0] = { ...held.changeset!.ops[0], status: "refused", reason: "No such person" };
  fakeApi({ "GET changes": () => [held] });
  renderApp(<WhatChanged />);
  await user.click(await screen.findByRole("button", { name: "More actions for Proof copies ship Nov 5" }));
  expect(await screen.findByRole("menuitem", { name: "Show source" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Correct" })).toBeNull();
});

test("a finished item shows what it cost beside its estimate", async () => {
  fakeApi({});
  const item = change("REQ-1", { state: "done", spent_usd: 0.03, range_usd: [0.02, 0.08] });
  renderApp(
    <ol>
      <ChangeRow item={item} reveal={0} open />
    </ol>,
  );
  expect(await screen.findByText("Cost $0.03, estimated at $0.02 to $0.08")).toBeInTheDocument();
});

test("a Today line for a new source's intake narrows the list to what that intake found, until it is cleared", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET changes": () => [
      change("REQ-1", { intake: "m", source_title: "What the inbox found" }),
      change("REQ-2", { intake: "other", source_title: "Another source's thing" }),
      change("REQ-3", { source_title: "A pasted note's thing" }),
    ],
    "GET watch": () => [{ id: "m", label: "Inbox", connector: "kind-a", connector_label: "A kind", enabled: true, every_minutes: 15, items: 0, last: null, read_at: null, failures: 0, problem: null }],
  });
  renderApp(<WhatChanged />);
  expect(await screen.findByText("Another source's thing")).toBeInTheDocument();
  revealOrKeep("intake", "m");
  await waitFor(() => expect(screen.queryByText("Another source's thing")).toBeNull());
  expect(screen.getByRole("listitem", { name: "What the inbox found" })).toBeInTheDocument();
  expect(screen.queryByText("A pasted note's thing")).toBeNull();
  expect(await screen.findByText("Found in Inbox")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Show everything" }));
  expect(await screen.findByText("A pasted note's thing")).toBeInTheDocument();
  expect(screen.getByText("Another source's thing")).toBeInTheDocument();
});

// ---- the first results are one clear list ----------------------------------------------------------------------------

function asking(id: string, who: string): S["ChangeItem"] {
  const item = change(id, { state: "done", source_title: `Question from ${who}` });
  item.changeset!.ops[0] = {
    ...item.changeset!.ops[0],
    op: "action.add",
    status: "held",
    reason: "Waiting for you to say who this is",
    title: `Send spine options (${who})`,
    ask: { id: `Q-${id}`, status: "open", about: "held-op", name: who, options: [{ id: "PER-2", name: "Robin Sample" }] },
  };
  return item;
}

test("rows that arrive while the list shows nothing appear at once, never as N new over an empty list", async () => {
  let rows: S["ChangeItem"][] = [];
  fakeApi({ "GET changes": () => rows, "GET people": () => [] });
  const { client } = renderApp(<WhatChanged />);
  expect(await screen.findByText(/Nothing here yet/i)).toBeInTheDocument();
  rows = [change("REQ-1", { source_title: "Email one" }), change("REQ-2", { source_title: "Email two" }), change("REQ-3", { source_title: "Email three" })];
  await client.invalidateQueries();
  // Three rows at once (the first open, the others one line each), never "3 new" over nothing.
  expect(await screen.findByText("Email one")).toBeInTheDocument();
  expect(screen.getByText("Email two")).toBeInTheDocument();
  expect(screen.getByText("Email three")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Show \d+ new items?/ })).toBeNull();
});

test("rows that arrive while the list shows others still wait behind N new", async () => {
  let rows = [change("REQ-1")];
  fakeApi({ "GET changes": () => rows });
  const { client } = renderApp(<WhatChanged />);
  expect(await screen.findAllByText("Proof copies ship Nov 5")).toHaveLength(1);
  rows = [change("REQ-1"), change("REQ-2")];
  await client.invalidateQueries();
  expect(await screen.findByRole("button", { name: /Show \d+ new items?/ })).toBeInTheDocument();
  expect(screen.getAllByText("Proof copies ship Nov 5")).toHaveLength(1);
});

test("the newest change is the one chosen first, and a change that holds a question is answered in its detail", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET changes": () => [change("REQ-0", { source_title: "Nothing asked here" }), asking("REQ-1", "Robin"), asking("REQ-2", "Sam")],
    "GET today/queue": () => [todayLine({ key: "question:Q-REQ-1", kind: "who_is", changeset: "CS-REQ-1", op: 0, question: "Q-REQ-1" })],
  });
  renderApp(<WhatChanged />);
  // The first change in the list is chosen, whether or not a later one holds a question.
  await within(await findPane()).findByRole("heading", { name: "Nothing asked here" });
  expect(document.querySelector("[aria-current]")?.getAttribute("data-choice")).toBe("REQ-0");
  await user.click(screen.getByRole("listitem", { name: "Question from Robin" }));
  const pane = await findPane();
  expect(await within(pane).findByRole("button", { name: "Use this person" })).toBeInTheDocument();
  expect(within(pane).queryByRole("link", { name: "Answer on Today" })).toBeNull();
});

// What changed is the history (design 7.3, 7.7): the review is on Today's review line, so a phone has no one-at-a-time review here.
test("on a phone there is no review mode: What changed is the history, and the review is on Today", async () => {
  document.documentElement.setAttribute("data-narrow", "");
  try {
    fakeApi({ "GET changes": () => [change("A", { source_title: "First thing" })], "GET stages/requests": () => [], "GET stages/records": () => [] });
    renderApp(<WhatChanged />);
    await screen.findByText("First thing");
    expect(screen.queryByRole("button", { name: "Review one at a time" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Looks good" })).toBeNull();
  } finally {
    document.documentElement.removeAttribute("data-narrow");
  }
});

describe("the history: rows are past tense, and every choice is in the menu", () => {
  const done = (id: string, extra: Partial<S["ChangeItem"]> = {}) => change(id, { state: "done", source_title: `Email ${id}`, ...extra });

  test("no row of the list has a button for the work, whatever state the change is in", async () => {
    fakeApi({
      "GET changes": () => [
        change("REQ-1"),
        done("REQ-2"),
        stopped({ id: "REQ-3" }),
        stopped({ id: "REQ-4", refused: true }),
        stopped({ id: "REQ-5", waiting: "Say who you are first", cause: { kind: "no_person" } }),
      ],
      "GET stages/requests": () => [],
      "GET stages/records": () => [],
    });
    renderApp(<WhatChanged onOpenGuide={() => undefined} />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "All" }));
    await screen.findByRole("listitem", { name: "Email REQ-2" });
    // No list row has a button for the work: what waits is decided in the detail of the row chosen.
    const rows = screen.getAllByRole("listitem").filter((li) => li.hasAttribute("data-choice"));
    for (const name of ["Try again", "Choose another account", "Say who you are", "Start", "Dismiss", "Skip it", "Correct"]) {
      for (const row of rows) expect(within(row).queryByRole("button", { name }), name).toBeNull();
    }
    // Every row has a menu, and nothing else in its line is a button but the title that chooses it.
    const list = screen.getAllByRole("listitem").filter((li) => li.hasAttribute("data-choice"));
    expect(list.length).toBeGreaterThan(0);
    for (const row of list) {
      const names = within(row).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent);
      expect(names.filter((n) => !/^More actions for /.test(n ?? "") && !/Email|File the printer/.test(n ?? "")), row.textContent ?? "").toEqual([]);
    }
  });

  test("Undo is in the row's menu, and says it is done once it is", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      "GET changes": () => [done("REQ-2")],
      "POST changesets/CS-REQ-2/undo": () => ({ restored: [0], skipped: [] }),
    });
    renderApp(<WhatChanged />);
    await user.click(await screen.findByRole("button", { name: "All" }));
    await choose(user, "Undo everything it did");
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Undo everything" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-REQ-2/undo")).toBe(true));
  });

  test("a change the assistant finished since the person last looked reads New, and its line says what was done", async () => {
    fakeApi({ "GET changes": () => [change("REQ-1", { review: "new" })] });
    renderApp(<WhatChanged />);
    const row = await screen.findByRole("listitem", { name: "Email from the printer" });
    expect(within(row).getByText("New")).toBeInTheDocument();
    expect(within(row).getByText(/Recorded “Proof copies ship Nov 5”/)).toBeInTheDocument();
  });

  test("what needed no look reads Saved, and what the person was shown reads Done", async () => {
    fakeApi({
      "GET changes": () => [
        change("REQ-1", { review: "filed", state: "done", source_title: "Email from the printer" }),
        change("REQ-2", { review: "seen", state: "done", source_title: "Email from the framer" }),
      ],
    });
    renderApp(<WhatChanged />);
    expect(within(await screen.findByRole("listitem", { name: "Email from the printer" })).getByText("Saved")).toBeInTheDocument();
    expect(within(await screen.findByRole("listitem", { name: "Email from the framer" })).getByText("Done")).toBeInTheDocument();
    expect(screen.queryByText("New", { selector: "li *" })).toBeNull();
  });

  test("a change whose every item was refused leads with Not done, and a mixed one says how many of each", async () => {
    const refusedOp = (index: number): S["OpView"] => ({ ...change("x").changeset!.ops[0], index, status: "refused", group: `op${index}` });
    const doneOp = (index: number): S["OpView"] => ({ ...change("x").changeset!.ops[0], index, status: "applied", group: `op${index}` });
    const withOps = (ops: S["OpView"][]) => ({ ...change("x").changeset!, ops });
    fakeApi({
      "GET changes": () => [
        change("REQ-1", { review: "not_done", source_title: "Email from the printer", changeset: withOps([refusedOp(0), refusedOp(1)]) }),
        change("REQ-2", { review: "new", source_title: "Email from the framer", changeset: withOps([doneOp(0), refusedOp(1), refusedOp(2)]) }),
      ],
    });
    renderApp(<WhatChanged />);
    const none = await screen.findByRole("listitem", { name: "Email from the printer" });
    expect(within(none).getByText("Not done")).toBeInTheDocument();
    expect(within(none).queryByText("New")).toBeNull();
    expect(within(none).getByText(/2 not done/)).toBeInTheDocument();
    const mixed = await screen.findByRole("listitem", { name: "Email from the framer" });
    expect(within(mixed).getByText("New")).toBeInTheDocument();
    expect(within(mixed).getByText(/1 done, 2 not done/)).toBeInTheDocument();
  });

  test("the quiet count of what was handled follows the side choice, as the Handled list does", async () => {
    const business = {
      "GET setup/business": () => ({
        business: true,
        name: "Example Works",
        personal: "PRJ-personal",
        sides: [{ project: "PRJ-shop", kind: "business", name: "Example Works" }],
      }),
    };
    setSideChoice("PRJ-shop");
    try {
      const calls = fakeApi({ ...business, "GET changes": () => [], "GET handled/counts?side=PRJ-shop": () => ({ set_aside: 1, read: 0, today: 0 }) });
      renderApp(<WhatChanged />);
      expect(await screen.findByRole("link", { name: /1 taken care of/i })).toBeInTheDocument();
      expect(calls.some((c) => c.route === "GET handled/counts?side=PRJ-shop")).toBe(true);
    } finally {
      setSideChoice("all");
    }
  });

    test("a correction the menu makes still records its signal: Correct goes through the same route with its note", async () => {
    rowMenusOnly();
    const user = userEvent.setup();
    const calls = fakeApi({ "GET changes": () => [change("REQ-1")], "POST changesets/CS-REQ-1/send-back": () => ({ request: "REQ-2" }) });
    renderApp(<WhatChanged />);
    await choose(user, "Correct");
    await user.type(await screen.findByRole("textbox"), "Use the courier's date");
    await user.click(screen.getByRole("button", { name: "Send correction" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/CS-REQ-1/send-back")?.body).toEqual({ note: "Use the courier's date" }));
  });
});

// ---- a held change the line on Today asks as a question ---------------------------------------------------------------

function heldDrop(): S["ChangeItem"] {
  const item = change("REQ-5");
  item.changeset!.ops = [
    {
      index: 0,
      op: "action.drop",
      status: "held",
      reason: "Someone has already been sent this: look at it before dropping it.",
      group: "op0",
      title: "Confirm the seating plan",
      meta: { owners: ["Robin Sample"], action_status: "open" },
      evidence: { quote: "the seating plan is no longer needed" },
      record: { kind: "action", id: "ACT-5" },
      ask: null,
      held: { ask: "drop", item: "Confirm the seating plan", record: "ACT-5", owners: ["Robin Sample"], told: ["Casey Moor", "Robin Sample"], drop_notes: { to: ["Casey Moor", "Robin Sample"], no_address: [] }, told_on: "2026-10-10", quote: "the seating plan is no longer needed" },
    },
  ];
  return item;
}

test("a held drop is decided in the detail, with who was told, the quote and the same answers its line on Today has", async () => {
  const calls = fakeApi({
    "GET changes": () => [heldDrop()],
    "GET today/queue": () => [todayLine({ key: "held:CS-REQ-5:0", kind: "held", changeset: "CS-REQ-5", op: 0 })],
    "GET sources/SRC-1": () => ({ id: "SRC-1", title: "Email from the printer", kind: "pasted", trust: "untrusted", received_at: "2026-10-09T14:00:00Z", url: null, text: "Note: the seating plan is no longer needed." }),
  });
  const reveals = watchReveals();
  try {
    renderApp(<WhatChanged />);
    const pane = await findPane();
    const op = (await within(pane).findByText("Confirm the seating plan")).closest("li") as HTMLElement;
    expect(within(op).getByText("Would drop a to-do")).toBeInTheDocument();
    expect(within(op).getByText("Needs you")).toBeInTheDocument();
    // The line's answers are here: the choice is made in the detail.
    for (const name of ["Drop it and draft a note to them", "Keep it"]) expect(within(pane).getByRole("button", { name }), name).toBeInTheDocument();
    // The same pattern as Today's row: one bordered button, and the answer that keeps things as they are a plain link-weight button beside it.
    expect(within(pane).getByRole("button", { name: "Keep it" })).toHaveAttribute("data-weight", "plain");
    expect(within(pane).getByRole("button", { name: "Drop it and draft a note to them" })).toHaveAttribute("data-weight", "outline");
    // Who was told is the reason it is held, so it comes first.
    const told = within(op).getByText(`Casey Moor, Robin Sample were told on ${day("2026-10-10")}`);
    expect(told.tagName).toBe("STRONG");
    expect(op.firstElementChild!.firstElementChild).toContainElement(told);
    expect(within(op).getByText("the seating plan is no longer needed")).toBeInTheDocument();
    expect(within(op).getByRole("button", { name: "Show source" })).toBeInTheDocument();
    // No link to another screen: the answers above are the way on.
    expect(within(op).queryByRole("link", { name: "Answer on Today" })).toBeNull();
    expect(reveals.seen).toEqual([]);
    expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
  } finally {
    reveals.stop();
  }
});

test("a held change the engine doesn't ask as a question shows its reason and one button, Do it anyway", async () => {
  const item = heldDrop();
  item.changeset!.ops[0].held = null;
  item.changeset!.ops[0].reason = "A way to reach someone waits for your confirmation.";
  fakeApi({ "GET changes": () => [item], "GET today/queue": () => [todayLine({ key: "held:CS-REQ-5:0", changeset: "CS-REQ-5", op: 0 })] });
  renderApp(<WhatChanged />);
  const op = (await screen.findByText("Confirm the seating plan")).closest("li") as HTMLElement;
  expect(within(op).getByRole("button", { name: "Do it anyway" })).toBeInTheDocument();
  expect(within(op).getByText("A way to reach someone waits for your confirmation.")).toBeInTheDocument();
  expect(within(op).queryByRole("link", { name: "Answer on Today" })).toBeNull();
});

test("a held item with no line on Today (its change was dismissed) is information only, with no link", async () => {
  const item = heldDrop();
  fakeApi({ "GET changes": () => [item], "GET today/queue": () => [] });
  renderApp(<WhatChanged />);
  const op = (await screen.findByText("Confirm the seating plan")).closest("li") as HTMLElement;
  expect(within(op).getByText("Needs you")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("link", { name: "Answer on Today" })).toBeNull());
});

test("a change made from what the person typed is titled Your note, with their words under it", async () => {
  const item = change("REQ-6", { source: null, source_title: null, note: "Mark 'Settle the endpaper color' closed; the Print sync will cover it." });
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  // The line is titled Your note; their words are under it in the change's detail.
  await screen.findByRole("listitem", { name: "Your note" });
  expect(await within(await findPane()).findByText("Mark 'Settle the endpaper color' closed; the Print sync will cover it.")).toBeInTheDocument();
  expect(within(await findPane()).getByText("Your note", { selector: ".what" })).toBeInTheDocument();
});

test("words typed to answer a question are titled You answered, not Your note (sweep X22)", async () => {
  const item = change("REQ-6", { source: null, source_title: null, title: { kind: "answer", topic: "" }, note: "Soft-touch, please." });
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  await screen.findByRole("listitem", { name: "You answered" });
  expect(within(await findPane()).getByText("You answered", { selector: ".what" })).toBeInTheDocument();
  expect(screen.queryByText("Your note")).toBeNull();
});

test("a change the person undid says Undone, not Done (sweep X29)", async () => {
  const base = change("REQ-8", { state: "done" });
  const undone = { ...base, changeset: { ...base.changeset!, status: "undone", ops: base.changeset!.ops.map((o) => ({ ...o, status: "undone" as const })) } };
  fakeApi({ "GET changes": () => [undone] });
  renderApp(<WhatChanged />);
  const row = await screen.findByRole("listitem", { name: /Email from the printer/ });
  expect(within(row).getByText("Undone")).toBeInTheDocument();
  expect(within(row).queryByText("Done")).toBeNull();
});

test("a change from an email is titled by Today's rule, never by the first line of what came in", async () => {
  const item = change("REQ-7", {
    source_title: "From: Casey Moor",
    title: { kind: "email", person: "PER-2", person_name: "Casey Moor", sender: null, topic: "proof copies" },
  });
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  expect(await screen.findByText("Email from Casey Moor · proof copies")).toBeInTheDocument();
  expect(screen.queryByText("From: Casey Moor")).toBeNull();
});

test("a list row leads with what is distinct, the subject, and puts the kind and the sender in its meta", async () => {
  const item = change("REQ-7", { source_title: null, title: { kind: "email", person: "PER-2", person_name: "Casey Moor", sender: null, topic: "proof copies" } });
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  await findPane();
  const title = document.querySelector<HTMLElement>("#t-REQ-7")!;
  expect(title).toHaveTextContent(/^proof copies$/);
  expect(title.closest("[data-row]")).toHaveTextContent("Email from Casey Moor");
});

test("a change that waits for the person has its decision in its pane, never a link to another screen", async () => {
  const waiting = change("REQ-9", { state: "needs_you", waiting: "Say who you are first", source_title: "Order" });
  fakeApi({ "GET changes": () => [waiting], "GET today/queue": () => [todayLine({ key: "held:1", changeset: "CS-REQ-9" })] });
  renderApp(<WhatChanged />);
  const pane = await findPane();
  expect(await within(pane).findByRole("button", { name: "Try again" })).toBeInTheDocument();
  expect(within(pane).queryByRole("link", { name: "Answer on Today" })).toBeNull();
});

test("a change from a note with a topic is titled Your note and the topic, as on Today", async () => {
  const item = change("REQ-8", { source: null, source_title: null, note: "Put on the agenda", title: { kind: "note", person: null, person_name: null, sender: null, topic: "Put on the agenda" } });
  fakeApi({ "GET changes": () => [item] });
  renderApp(<WhatChanged />);
  expect(await screen.findByText("Your note · Put on the agenda")).toBeInTheDocument();
});

test("a quiet count of what was handled for the person links to Handled for you, and is left out when nothing was", async () => {
  fakeApi({ "GET changes": () => [], "GET handled/counts": () => ({ set_aside: 6, read: 5 }) });
  const view = renderApp(<WhatChanged />);
  const link = await screen.findByRole("link", { name: "11 taken care of" });
  expect(link.getAttribute("href")).toMatch(/#work\/handled$/);
  view.unmount();
  fakeApi({ "GET changes": () => [], "GET handled/counts": () => ({ set_aside: 0, read: 0 }) });
  renderApp(<WhatChanged />);
  await screen.findByText(/Nothing/);
  expect(screen.queryByRole("link", { name: /taken care of/ })).not.toBeInTheDocument();
});

// ---- the history opens on everything, and what waits is counted once, with a link to Today --------------------------------

const QUIET: Record<string, () => unknown> = {
  "GET plugin-today": () => [],
  "GET stages/requests": () => [],
  "GET stages/records": () => [],
  "GET stages/ready": () => [],
  "GET acts": () => ({ acts: [] }),
};

test("the list opens on All with the newest first, beside two views read from the records", async () => {
  fakeApi({
    "GET changes": () => [change("REQ-2", { source_title: "Newest thing", created_at: "2026-10-10T09:00:00Z" }), change("REQ-1", { state: "done", views: [], source_title: "Older thing" })],
    ...QUIET,
  });
  renderApp(<WhatChanged />);
  await screen.findByRole("listitem", { name: "Newest thing" });
  expect(screen.getByRole("button", { name: "All" })).toHaveAttribute("aria-pressed", "true");
  for (const name of ["Needs you", "New"]) expect(screen.getByRole("button", { name })).toHaveAttribute("aria-pressed", "false");
  expect(screen.queryByRole("button", { name: /Needs attention|^Done$/ })).toBeNull();
  const titles = screen.getAllByRole("listitem").filter((li) => li.hasAttribute("data-choice")).map((li) => li.getAttribute("aria-labelledby"));
  expect(titles).toEqual(["t-REQ-2", "t-REQ-1"]);
});

const listed = () =>
  Array.from(document.querySelectorAll("[data-choice]")).map((li) => li.getAttribute("aria-labelledby")?.replace("t-", ""));

test("each view lists the rows the records put in it, and says so when it has none", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET changes": () => [
      change("REQ-1", { source_title: "New one" }),
      change("REQ-2", { state: "done", views: [], source_title: "Seen one" }),
      change("REQ-3", { state: "done", views: [], source_title: "Filed quietly" }),
      stopped({ id: "REQ-4", note: "A stopped hand-in" }),
    ],
    ...QUIET,
  });
  renderApp(<WhatChanged />);
  await screen.findByRole("listitem", { name: "New one" });
  expect(listed().sort()).toEqual(["REQ-1", "REQ-2", "REQ-3", "REQ-4"]);
  await user.click(screen.getByRole("button", { name: "Needs you" }));
  expect(listed()).toEqual(["REQ-4"]);
  await user.click(screen.getByRole("button", { name: "New" }));
  expect(listed()).toEqual(["REQ-1"]);
});

test("a view with nothing in it says so in its own words, not that nothing was handed in", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET changes": () => [change("REQ-3", { state: "done", views: [] })], ...QUIET });
  renderApp(<WhatChanged />);
  await screen.findByRole("listitem", { name: "Email from the printer" });
  await user.click(screen.getByRole("button", { name: "Needs you" }));
  expect(await screen.findByText("Nothing here needs a decision.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "New" }));
  expect(await screen.findByText("Nothing new since you last looked.")).toBeInTheDocument();
  expect(screen.queryByText(/Hand something in/)).toBeNull();
});

test("every row says its state in a word, Done and Needs you among them", async () => {
  fakeApi({
    "GET changes": () => [
      change("REQ-1", { source_title: "Just done", state: "done", views: ["new"], review: "new" }),
      change("REQ-2", { source_title: "Plain done", state: "done", views: [], review: null }),
      stopped({ id: "REQ-3", note: "Stopped one" }),
    ],
    ...QUIET,
  });
  renderApp(<WhatChanged />);
  await screen.findByRole("listitem", { name: "Plain done" });
  const words = (name: string) => within(screen.getByRole("listitem", { name })).getAllByText(/^(Done|Needs you|New)$/)[0].textContent;
  expect(words("Plain done")).toBe("Done");
  expect(words("Stopped one")).toBe("Needs you");
  expect(words("Just done")).toBe("New");
});

test("the line at the top gives the number Today gives, the lines to look over among them, and nothing when nothing waits (S-2028)", async () => {
  const lines = [todayLine({ key: "held:CS-1:0" }), todayLine({ key: "review:REQ-1", group: "review", kind: "review" })];
  fakeApi({ "GET changes": () => [change("REQ-1")], "GET today/queue": () => lines, ...QUIET });
  const view = renderApp(<WhatChanged />);
  const line = await screen.findByText(/2 things wait for you on Today/);
  expect(line.closest("p")).toHaveTextContent("2 things wait for you on Today Open Today");
  expect(within(line.closest("p") as HTMLElement).getByRole("link", { name: "Open Today" }).getAttribute("href")).toMatch(/#today$/);
  view.unmount();
  fakeApi({ "GET changes": () => [change("REQ-1")], "GET today/queue": () => [lines[1]], ...QUIET });
  const two = renderApp(<WhatChanged />);
  expect(await screen.findByText(/1 thing waits for you on Today/)).toBeInTheDocument();
  two.unmount();
  fakeApi({ "GET changes": () => [change("REQ-1")], "GET today/queue": () => [], ...QUIET });
  renderApp(<WhatChanged />);
  await screen.findByRole("listitem", { name: "Email from the printer" });
  expect(screen.queryByText(/wait for you on Today|waits for you on Today/)).toBeNull();
});

test("the first go and a stage's go are not rows of the history: runs waiting for them are counted in the line, not listed", async () => {
  fakeApi({
    "GET changes": () => [
      change("REQ-1"),
      stopped({ id: "REQ-8", first_go: true, approval: "required", estimate_usd: 0.3, source_title: "Waiting for the first go", waiting: "About $0.30" }),
    ],
    "GET today/queue": () => [todayLine({ key: "first_go", kind: "first_go" })],
    ...QUIET,
  });
  renderApp(<WhatChanged />);
  await screen.findByRole("listitem", { name: "Email from the printer" });
  expect(screen.queryByText(/Start the assistant/)).toBeNull();
  expect(screen.queryByRole("listitem", { name: "Waiting for the first go" })).toBeNull();
  expect(screen.queryByRole("button", { name: /Give the go|^Start$/ })).toBeNull();
  expect(await screen.findByText(/1 thing waits for you on Today/)).toBeInTheDocument();
});

test("a to-do's title in the history never shows a raw date, and drops the phrase its meta line already says", async () => {
  const item = change("REQ-1");
  item.changeset!.ops = [
    { ...item.changeset!.ops[0], op: "action.add", title: "Send the venue list by 2026-11-02.", meta: { owners: [], due: "2026-11-02" }, evidence: null },
    { ...item.changeset!.ops[0], index: 1, op: "action.add", title: "Plan the move, done on 2026-11-04", meta: { owners: [] }, evidence: null },
  ];
  fakeApi({ "GET changes": () => [item], ...QUIET });
  renderApp(<WhatChanged />);
  const pane = await findPane();
  expect(await within(pane).findByText("Send the venue list.")).toBeInTheDocument();
  expect(within(pane).getByText(`Plan the move, done on ${day("2026-11-04")}`)).toBeInTheDocument();
  expect(pane.textContent).not.toMatch(/2026-11/);
});

test("an item the assistant added that waits only for an owner is answered in its detail", async () => {
  const item = change("REQ-4");
  item.changeset!.ops[0] = {
    ...item.changeset!.ops[0],
    op: "action.add",
    status: "applied",
    title: "Print the agenda.",
    meta: { owners: [], action_status: "held" },
    ask: { id: "Q-9", status: "open", about: "owner", name: null, options: [] },
  };
  fakeApi({
    "GET changes": () => [item],
    "GET today/queue": () => [todayLine({ key: "question:Q-9", kind: "owner", question: "Q-9" })],
  });
  renderApp(<WhatChanged />);
  const pane = await findPane();
  expect(await within(pane).findByText("Needs an owner")).toBeInTheDocument();
  expect(await within(pane).findByRole("button", { name: "Add the to-do" })).toBeInTheDocument();
  expect(within(pane).queryByRole("link", { name: "Answer on Today" })).toBeNull();
});

test("Undo this on one item acts at once with the Undo toast and no confirm", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET changes": () => [change("REQ-1")],
    "POST changesets/CS-REQ-1/undo": () => ({ restored: [0], skipped: [] }),
  });
  renderApp(<WhatChanged />);
  await user.click(await screen.findByRole("button", { name: /More actions for Proof copies ship Nov 5/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Undo this" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/CS-REQ-1/undo")?.body).toEqual({ ops: [0] }));
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("Undo everything asks first, and only the confirm undoes the change", async () => {
  rowMenusOnly();
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET changes": () => [change("REQ-1")],
    "POST changesets/CS-REQ-1/undo": () => ({ restored: [0], skipped: [] }),
  });
  renderApp(<WhatChanged />);
  await choose(user, "Undo everything it did");
  const dialog = await screen.findByRole("dialog");
  expect(calls.some((c) => c.route === "POST changesets/CS-REQ-1/undo")).toBe(false);
  await user.click(within(dialog).getByRole("button", { name: "Undo everything" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-REQ-1/undo")).toBe(true));
});

test("an email's row and a calendar entry's row have different glyphs in their leading slot", async () => {
  const email = change("REQ-10", { source_title: null, title: { kind: "email", person: "PER-2", person_name: "Casey Moor", sender: null, topic: "proof copies" } });
  const entry = change("REQ-11", { source_title: null, title: { kind: "calendar", person: "PER-2", person_name: "Casey Moor", sender: null, topic: "Budget review" } });
  fakeApi({ "GET changes": () => [email, entry] });
  renderApp(<WhatChanged />);
  await findPane();
  const glyph = (id: string) => document.querySelector(`#t-${id}`)!.closest("[data-row]")!.querySelector("[data-row-lead] svg")?.innerHTML;
  expect(glyph("REQ-10")).toBeTruthy();
  expect(glyph("REQ-11")).toBeTruthy();
  expect(glyph("REQ-10")).not.toBe(glyph("REQ-11"));
});

// H2-08: under a side's filter, a change on no side stays listed and says "Every side", so it is never read as that side's own.
test("under a side's filter a change on no side says Every side, and the side's own change does not", async () => {
  const WORK = "PRJ-work";
  setSideChoice(WORK);
  const own = { ...change("REQ-1", { source_title: "Email from the printer" }), project: WORK };
  const loose = { ...change("REQ-2", { source_title: "Email from the bank" }), project: null };
  fakeApi({
    "GET changes": () => [own, loose],
    "GET setup/business": () => ({ business: true, name: "Orchard Press", personal: "PRJ-personal", sides: [{ project: WORK, kind: "business", name: "Orchard Press" }], chosen: null }),
    "GET projects": () => [{ id: WORK, name: "Orchard Press", group: null, status: null, phase: null, target: null, owner: null, owner_name: null, summary: null, language: "en-US", language_own: false, role: "run", completed: false, spent_usd: 0, open_actions: 0, open_questions: 0, no_end: true }],
    "GET views": () => [],
    ...QUIET,
  });
  renderApp(<WhatChanged />);
  const row = await screen.findByRole("listitem", { name: "Email from the bank" });
  expect(within(row).getByText(/Every side/)).toBeInTheDocument();
  expect(within(screen.getByRole("listitem", { name: "Email from the printer" })).queryByText(/Every side/)).toBeNull();
  setSideChoice("all");
});

// A message two of the person's mailboxes hold shows on the side of each, and on no other.
test("what came of a message both my mailboxes hold shows on each mailbox's side and on no other", async () => {
  const [HOME, WORK, CLUB] = ["PRJ-personal", "PRJ-work", "PRJ-club"];
  const named = [
    { id: HOME, name: "Personal" },
    { id: WORK, name: "Orchard Press" },
    { id: CLUB, name: "Rowing Club" },
  ];
  const both = { ...change("REQ-1", { source_title: "Email about the signed copies" }), project: WORK, also_on: [HOME] };
  fakeApi({
    "GET changes": () => [both],
    "GET setup/business": () => ({ business: true, name: "Orchard Press", personal: HOME, sides: named.slice(1).map((s) => ({ project: s.id, kind: "business", name: s.name })), chosen: null }),
    "GET projects": () => named.map((s) => ({ ...s, group: null, status: null, phase: null, target: null, owner: null, owner_name: null, summary: null, language: "en-US", language_own: false, role: "run", completed: false, spent_usd: 0, open_actions: 0, side: s.id })),
    "GET views": () => [],
    ...QUIET,
  });
  try {
    for (const [side, shown] of [[WORK, true], [HOME, true], [CLUB, false]] as const) {
      setSideChoice(side);
      const { unmount } = renderApp(<WhatChanged />);
      if (shown) expect(await screen.findByRole("listitem", { name: "Email about the signed copies" })).toBeInTheDocument();
      else await waitFor(() => expect(screen.queryByRole("listitem", { name: "Email about the signed copies" })).toBeNull());
      unmount();
    }
  } finally {
    setSideChoice("all");
  }
});

// H2-11: the number on the side menu's entry is a number the screen names in the same words.
test("the count the side menu shows for What changed is said on the screen in the same words", async () => {
  fakeApi({
    "GET changes": () => [change("REQ-1")],
    "GET waiting": () => ({ changed: { total: 5, new: 0 }, handled: { total: 0, new: 0 }, followups: { total: 0, new: 0 }, open: { total: 0, new: 0 } }),
    ...QUIET,
  });
  renderApp(<WhatChanged />);
  expect(await screen.findByText("5 new changes")).toBeInTheDocument();
});
