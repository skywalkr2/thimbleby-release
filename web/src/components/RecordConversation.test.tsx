import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, renderApp, type Routes } from "../test-utils";
import { RecordConversation } from "./RecordConversation";

// A conversation on a record (design 6.25, 6.32): what was said is kept on the record, an answer shows the words it rests
// on, each change it proposes is kept or dropped here, and work above the asked-about amount waits for the go.

type Turn = S["AskView"];

const turn = (id: string, over: Partial<Turn> = {}): Turn => ({
  id,
  version: 3,
  question: `Question ${id}`,
  state: "done",
  waiting: null,
  created_at: "2026-10-20T10:00:00+00:00",
  changeset: null,
  answer: null,
  proposals: [],
  reports: [],
  about: { kind: "action", id: "ACT-1" },
  waiting_for_go: false,
  estimate_usd: null,
  reviewed: false,
  ops: [],
  ...over,
});

const op = (index: number, title: string, status: "applied" | "held" | "refused" | "undone"): S["OpView"] =>
  ({ index, op: "action.add", status, reason: null, group: "g", title, meta: { owners: [] } }) as S["OpView"];

function show(turns: Turn[], routes: Routes = {}) {
  const calls = fakeApi({ "GET records/action/ACT-1/conversation": () => ({ kind: "action", id: "ACT-1", turns }), ...routes });
  renderApp(<RecordConversation kind="action" id="ACT-1" />);
  return calls;
}

test("a record with nothing said says so and has the box for the first message", async () => {
  show([]);
  // With nothing said yet the box is one line, with no sentence saying so.
  expect(await screen.findByRole("textbox")).toBeInTheDocument();
  expect(screen.queryByText("Nothing has been said about this yet.")).toBeNull();
  expect(screen.getByRole("heading", { name: "Ask Helper about this to-do" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
});

test("sending a message posts it to the record and says it was sent", async () => {
  const user = userEvent.setup();
  const calls = show([], { "POST records/action/ACT-1/conversation": () => ({ id: "REQ-5" }) });
  await user.type(await screen.findByLabelText("What do you want to know, or have done?"), "What is this waiting on?");
  await user.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/action/ACT-1/conversation")?.body).toEqual({ message: "What is this waiting on?" }));
  expect(await screen.findByText("Sent")).toBeInTheDocument();
});

test("the conversation is shown oldest first with each answer and the words it rests on", async () => {
  show([
    turn("REQ-1", { question: "What is this waiting on?", answer: { text: "The printer.", cites: [{ quote: "waiting on the printer", source: "help" }] } }),
    turn("REQ-2", { question: "Who owns it?", state: "running", waiting: "With the assistant, starting now" }),
  ]);
  await screen.findByText("The printer.");
  const items = Array.from(document.querySelectorAll<HTMLElement>("[data-conversation] [data-row-list] > li"));
  expect(items[0]).toHaveTextContent("What is this waiting on?");
  expect(within(items[0]!).getByText("The printer.")).toBeInTheDocument();
  expect(within(items[0]!).getByText("“waiting on the printer”")).toBeInTheDocument();
  expect(items[1]).toHaveTextContent("Who owns it?");
  expect(items[1]).toHaveTextContent("Working on it");
});

test("each change the assistant proposes is listed; an applied one is dropped with Undo of only that op", async () => {
  const user = userEvent.setup();
  const calls = show(
    [turn("REQ-1", { question: "Add two to-dos", changeset: "CS-7", answer: { text: "Done.", cites: [] }, ops: [op(1, "Confirm the print date", "applied"), op(2, "Check the proof", "applied")] })],
    { "POST changesets/CS-7/undo": () => ({ restored: [2], skipped: [] }) },
  );
  expect(await screen.findByText("Changes it suggests")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Drop: Check the proof" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/CS-7/undo")?.body).toEqual({ ops: [2] }));
  // What was done asks for no approval.
  expect(screen.queryByRole("button", { name: "Mark these as right" })).toBeNull();
});

test("a change held for the person is kept or dropped, and a dropped one has no buttons left", async () => {
  const user = userEvent.setup();
  const calls = show(
    [turn("REQ-1", { changeset: "CS-8", ops: [op(0, "Close the old to-do", "held"), op(1, "Already dropped", "undone")] })],
    { "POST changesets/CS-8/ops/0/release": () => ({ ok: "CS-8" }), "POST changesets/CS-8/ops/0/decline": () => ({ ok: "CS-8" }) },
  );
  await user.click(await screen.findByRole("button", { name: "Make this change: Close the old to-do" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-8/ops/0/release")).toBe(true));
  await user.click(screen.getByRole("button", { name: "Drop: Close the old to-do" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-8/ops/0/decline")).toBe(true));
  expect(screen.queryByRole("button", { name: "Drop: Already dropped" })).toBeNull();
});

test("a change that waits is asked as its question, with its value now and the new one and answers that name the result", async () => {
  const user = userEvent.setup();
  const due = { ...op(0, "Book the hall", "held"), held: { ask: "step", step: "event_move", item: "Hall visit", value: "2026-10-23", from_value: "2026-10-22", quote: "Friday instead" } } as S["OpView"];
  const rule = { ...op(1, "Send the proof without me", "held"), held: { ask: "typed_rule", item: "Send the proof without me", typed: "Never send the proof without me", added: [], left_out: ["Never"] } } as S["OpView"];
  const calls = show([turn("REQ-1", { changeset: "CS-8", ops: [due, rule] })], { "POST changesets/CS-8/ops/0/decline": () => ({ ok: "CS-8" }) });
  const move = await screen.findByRole("region", { name: "Move 'Hall visit' to Fri, Oct 23?" });
  expect(within(move).getAllByRole("button").map((b) => b.textContent)).toEqual(["Leave it on Thu, Oct 22", "Move it to Fri, Oct 23"]);
  const saved = screen.getByRole("region", { name: "Save this rule: 'Send the proof without me'?" });
  expect(saved.querySelector("[data-typed]")).toHaveTextContent("Never send the proof without me");
  expect(within(saved).getAllByRole("button").map((b) => b.textContent)).toEqual(["Don't save", "Save", "Change"]);
  expect(screen.queryByRole("button", { name: /^Make this change/ })).toBeNull();
  await user.click(within(move).getByRole("button", { name: "Leave it on Thu, Oct 22" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-8/ops/0/decline")).toBe(true));
});

test("an answer that says it is done is followed by what still waits, from the state of the changes, until none does", async () => {
  const answer = { text: "Added the rule and closed this to-do.", cites: [] };
  show([
    turn("REQ-1", { answer, changeset: "CS-1", ops: [op(0, "Add the rule: Acme Pay mail is paid by itself", "held"), op(1, "Close the to-do", "applied"), op(2, "Move the hall visit", "held")] }),
    turn("REQ-2", { answer, changeset: "CS-2", ops: [op(0, "Add the rule: Acme Pay mail is paid by itself", "applied"), op(1, "Close the to-do", "undone")] }),
  ]);
  expect((await screen.findAllByText("Added the rule and closed this to-do.")).length).toBe(2);
  const lines = document.querySelectorAll("[data-still-waiting]");
  expect(lines).toHaveLength(1);
  expect(lines[0]).toHaveTextContent("Not done yet, waiting for your answer: Add the rule: Acme Pay mail is paid by itself; Move the hall visit.");
});

test("work that waits for the go shows its estimate and a Go ahead button", async () => {
  const user = userEvent.setup();
  const calls = show([turn("REQ-1", { state: "needs_you", waiting_for_go: true, estimate_usd: 0.4 })], { "POST requests/REQ-1/go": () => ({ ok: "REQ-1" }) });
  expect(await screen.findByText("This waits for your go. It would cost about $0.40.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Go ahead" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST requests/REQ-1/go")?.body).toEqual({ read_version: 3 }));
});

test("a message typed while the last one is still being sent stays in the box", async () => {
  const user = userEvent.setup();
  let answer: (value: unknown) => void = () => undefined;
  const held = new Promise((resolve) => (answer = resolve));
  show([], { "POST records/action/ACT-1/conversation": () => held });
  const box = await screen.findByLabelText("What do you want to know, or have done?");
  await user.type(box, "First");
  await user.click(screen.getByRole("button", { name: "Send" }));
  await user.type(box, " and more");
  answer({ id: "REQ-5" });
  expect(await screen.findByText("Sent")).toBeInTheDocument();
  expect(box).toHaveValue("First and more");
});

test("a conversation's quoted line opens the saved input at its quote, read-only, and Close puts the cursor back on that line", async () => {
  const user = userEvent.setup();
  const text = "The loading dock closes at four. Send two spine options by Friday.";
  const quote = "Send two spine options by Friday";
  show([turn("t1", { answer: { text: "Two options by Friday.", cites: [{ quote, source: "SRC-2" }] } })], {
    "GET sources/SRC-2": () => ({ id: "SRC-2", title: "Printer mail", kind: "pasted", trust: "untrusted", received_at: "2026-10-09T14:00:00Z", url: null, text }),
  });
  const line = await screen.findByRole("button", { name: `“${quote}”` });
  await user.click(line);
  const dialog = await screen.findByRole("dialog", { name: "Where it came from" });
  expect(await within(dialog).findByText(/Quoted at line 1 of 1/)).toBeInTheDocument();
  expect(dialog.querySelector("mark")).toHaveTextContent(quote);
  expect(dialog.querySelector("textarea, input")).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Where it came from" })).toBeNull());
  await waitFor(() => expect(line).toHaveFocus());
});

test("the line before sending names the record's side, what goes and where it goes, and reading it sends nothing", async () => {
  const calls = show([], {
    "GET disclosure": () => ({
      kind: "conversation",
      side: "PRJ-shop",
      side_name: "Example Works",
      spans_every_side: false,
      record: { kind: "action", id: "ACT-1" },
      account: "main",
      data_path: "local",
      price_state: "flat",
      confirm_above_usd: 0.5,
      go_needed: false,
      history_results: 3,
    }),
  });
  const line = await screen.findByRole("region", { name: "Before you send" });
  expect(within(line).getByText("Example Works")).toBeInTheDocument();
  expect(within(line).getByText("Your message, this page's text and what was said here before")).toBeInTheDocument();
  expect(within(line).getByText("Up to 3 older items from your work may be added.")).toBeInTheDocument();
  expect(within(line).getByText(/stays on this computer/)).toBeInTheDocument();
  expect(within(line).getByText("A flat plan: no charge per use.")).toBeInTheDocument();
  expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
});

test("a reply to the assistant's question goes in the same thread", async () => {
  const user = userEvent.setup();
  const calls = show(
    [turn("REQ-1", { question: "Who should get the proofs?", answer: { text: "Part of it.", cites: [], asks: "Which printer is it?" } })],
    { "POST records/action/ACT-1/conversation": () => ({ id: "REQ-2" }) },
  );
  // What it asks is shown apart from the answer, and the box is now for the reply.
  const asks = (await screen.findByText("Which printer is it?")).closest("[data-ask-back]");
  expect(asks).not.toBeNull();
  expect(within(asks as HTMLElement).getByText("Helper asks you")).toBeInTheDocument();
  expect(screen.queryByLabelText("What do you want to know, or have done?")).toBeNull();
  await user.type(screen.getByLabelText("Your reply"), "The one upstairs.");
  await user.click(screen.getByRole("button", { name: "Send" }));
  // The reply is a message of the record's own conversation, not a new ask elsewhere.
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/action/ACT-1/conversation")?.body).toEqual({ message: "The one upstairs." }));
  expect(calls.some((c) => c.route === "POST ask")).toBe(false);
});

// ---- files in a conversation, its sources, and work on one side ----

const sourcesOf = (rows: S["ConversationSourceView"][]) => ({ "GET records/action/ACT-1/conversation/sources": () => ({ sources: rows }) });
const sent = (calls: ReturnType<typeof fakeApi>, route: string) => calls.find((c) => c.route === route)?.body;

test("attached files are staged and sent with the message", async () => {
  const user = userEvent.setup();
  const calls = show([], {
    "POST records/action/ACT-1/conversation/attach": (body) =>
      (body as File).name === "route.docx"
        ? { name: "route.docx", status: "read", source: "SRC-7", file: null, reason: null }
        : { name: "odd.bin", status: "kept", source: null, file: "FILE-2", reason: "No reader takes this kind of file." },
    "POST records/action/ACT-1/conversation": () => ({ id: "REQ-5" }),
  });
  const input = await screen.findByLabelText("Add a file or picture");
  await user.upload(input, [new File(["words"], "route.docx"), new File(["odd"], "odd.bin")]);
  const list = screen.getByRole("list", { name: "Files and pictures to send with your message" });
  expect(within(list).getAllByText(/Goes with your message/)).toHaveLength(2);
  // Adding only lists them: nothing was sent or saved.
  expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
  await user.type(screen.getByLabelText("What do you want to know, or have done?"), "What does it say?");
  await user.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() =>
    expect(sent(calls, "POST records/action/ACT-1/conversation")).toEqual({
      message: "What does it say?",
      attached: ["SRC-7"],
      unused: [{ name: "odd.bin", reason: "No reader takes this kind of file." }],
    }),
  );
  expect(await screen.findByText("Sent")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("list", { name: "Files and pictures to send with your message" })).toBeNull());
});

test("what came with a message is named under it, and one that couldn't be used says so", async () => {
  show([
    turn("REQ-1", {
      attachments: [
        { name: "route.docx", state: "used", source: "SRC-7" },
        { name: "odd.bin", state: "not_used", reason: "No reader takes this kind of file." },
        { name: "diagram.png", state: "reading" },
      ],
    }),
  ]);
  const shown = await screen.findByText("With this message");
  const block = shown.closest("[data-turn-attachments]") as HTMLElement;
  expect(within(block).getByText("Went with the message")).toBeInTheDocument();
  expect(within(block).getByText("Not used: No reader takes this kind of file.")).toBeInTheDocument();
  expect(within(block).getByText("Being read first")).toBeInTheDocument();
});

test("the discussion lists its sources and Inspect source opens one read-only, and closing it keeps what is staged", async () => {
  const user = userEvent.setup();
  const calls = show(
    [turn("REQ-1", { question: "What does it say?" })],
    {
      ...sourcesOf([{ source: "SRC-7", title: "route.docx", origin: "file", side: null, side_name: null, outside: true }]),
      "GET sources/SRC-7": () => ({ id: "SRC-7", title: "route.docx", kind: "pasted", trust: "untrusted", received_at: "2026-10-09T14:00:00Z", url: null, text: "A fictional route goes east." }),
    },
  );
  await user.upload(await screen.findByLabelText("Add a file or picture"), new File(["words"], "later.docx"));
  const section = await screen.findByRole("region", { name: "Sources in this discussion" });
  expect(section).toHaveTextContent("route.docx File · From outside");
  await user.click(within(section).getByRole("button", { name: "Inspect source route.docx" }));
  const dialog = await screen.findByRole("dialog", { name: "Where it came from" });
  expect(await within(dialog).findByText("A fictional route goes east.")).toBeInTheDocument();
  expect(dialog.querySelector("textarea, input")).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Where it came from" })).toBeNull());
  // What was staged is still there, and opening the source sent or saved nothing.
  expect(screen.getByRole("list", { name: "Files and pictures to send with your message" })).toHaveTextContent("later.docx");
  expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
});

test("making the discussion work on a side shows the instruction, the originals and what stays private, and sends only what was ticked", async () => {
  const user = userEvent.setup();
  const calls = show([turn("REQ-1", { question: "Plan the review" }), turn("REQ-2", { question: "Book it for Friday" })], {
    "GET setup/business": () => ({ business: true, name: "Example Works", personal: "PRJ-personal", sides: [{ project: "PRJ-shop", kind: "business", name: "Example Works" }] }),
    "GET records/action/ACT-1/conversation/work": () => ({
      side: "PRJ-shop",
      side_name: "Example Works",
      instruction: "Book it for Friday",
      goes: [
        { source: "SRC-7", title: "Pasted note", origin: "pasted", outside: true },
        { source: "SRC-8", title: "route.docx", origin: "file", outside: true },
      ],
      stays_out: [{ title: "A private picture" }, { title: null }],
      messages: 2,
      answers: 1,
    }),
    "POST records/action/ACT-1/conversation/work": () => ({ request: "REQ-9", side: "PRJ-shop", side_name: "Example Works" }),
  });
  const side = await screen.findByRole("combobox", { name: "Side for the work" });
  await user.click(side);
  await user.click(await screen.findByRole("option", { name: "Example Works" }));
  await user.click(screen.getByRole("button", { name: "Make this work on Example Works" }));
  const drawer = await screen.findByRole("dialog", { name: "Make this work on Example Works" });
  const instruction = await within(drawer).findByLabelText("What the work is");
  expect(instruction).toHaveValue("Book it for Friday");
  await waitFor(() => expect(instruction).toHaveFocus());
  // Nothing is ticked until the person ticks it; what is on another side stays out, by its title only when it has one.
  const originals = within(drawer).getByRole("group", { name: "Originals that may go with it" });
  expect(within(originals).getAllByRole("checkbox").every((box) => !(box as HTMLInputElement).checked)).toBe(true);
  expect(within(drawer).getByText("A private picture")).toBeInTheDocument();
  expect(within(drawer).getByText("An original on another side")).toBeInTheDocument();
  expect(within(drawer).getByText(/Stays private: every message and answer/)).toBeInTheDocument();
  await user.clear(instruction);
  await user.type(instruction, "Book the review for Friday");
  await user.click(within(originals).getByRole("checkbox", { name: /route\.docx/ }));
  expect(calls.some((c) => c.route === "POST records/action/ACT-1/conversation/work")).toBe(false);
  await user.click(within(drawer).getByRole("button", { name: "Make this work" }));
  await waitFor(() =>
    expect(sent(calls, "POST records/action/ACT-1/conversation/work")).toEqual({ side: "PRJ-shop", instruction: "Book the review for Friday", originals: ["SRC-8"] }),
  );
  expect(await screen.findByText("Started work on Example Works")).toBeInTheDocument();
});

// S-1325: every record's ask box has a visible heading naming what it is about, and an example that fits the kind of page.
async function heading(kind: string) {
  fakeApi({ [`GET records/${kind}/X-1/conversation`]: () => ({ kind, id: "X-1", turns: [] }) });
  renderApp(<RecordConversation kind={kind} id="X-1" />);
  return (await screen.findByRole("textbox")).getAttribute("placeholder");
}

test("the box on an organization's page has its own heading and an example that fits it", async () => {
  expect(await heading("organization")).toMatch(/what is open with them/);
  expect(screen.getByRole("heading", { name: "Ask Helper about this organization" })).toBeInTheDocument();
});

test("the box on a side's page has its own heading and an example that fits it", async () => {
  expect(await heading("project")).toMatch(/what is due here this week/);
  expect(screen.getByRole("heading", { name: "Ask Helper about this" })).toBeInTheDocument();
});

test("the box on a person's page has its own heading", async () => {
  await heading("person");
  expect(screen.getByRole("heading", { name: "Ask Helper about this person" })).toBeInTheDocument();
});

test("with no AI account the box says so and does not send", async () => {
  const user = userEvent.setup();
  const calls = show([], {
    "GET disclosure": () => ({ kind: "conversation", confirm_above_usd: 0.5, level: "internal", history_results: 0, parts: 0, spans_every_side: false, go_needed: false, blocked_accounts: [] }) as unknown as S["DisclosureView"],
  });
  expect(await screen.findByText("An answer needs an AI account, and none is set up yet.")).toBeInTheDocument();
  await user.type(screen.getByLabelText("What do you want to know, or have done?"), "Hello");
  expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  expect(calls.some((c) => c.route.startsWith("POST records"))).toBe(false);
});

test("a message on a record that ended with nothing to read says so, and sends the same words again with one press (S-3185)", async () => {
  const user = userEvent.setup();
  const calls = show([turn("1", { state: "review", unanswered: "nothing" })], { "POST records/action/ACT-1/conversation": () => ({ id: "REQ-5" }) });
  const row = await screen.findByRole("listitem", { name: "Question 1" });
  expect(within(row).getByText("No answer")).toBeInTheDocument();
  expect(within(row).getByText("Helper finished without writing an answer.")).toBeInTheDocument();
  await user.click(within(row).getByRole("button", { name: "Ask again" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/action/ACT-1/conversation")?.body).toEqual({ message: "Question 1" }));
});

test("a message asked again on a record leaves the way to ask again to the later one alone (S-3205)", async () => {
  show([turn("1", { question: "Is it paid?", state: "review", unanswered: "nothing" }), turn("2", { question: "Is it paid?", state: "queued" })]);
  expect(await screen.findByText("Helper finished without writing an answer.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Ask again" })).toBeNull();
});
