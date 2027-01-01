import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { RestartProvider } from "../lib/restart";
import { fakeApi, renderApp, statusFixture, type Routes } from "../test-utils";
import { RecordPage } from "./RecordPage";
import { Today } from "./Today";

// A reply the person owes (design 6.35, 7.7): one line, "Reply to Ana: Interior proofs", with the draft under it marked as
// a draft until it is copied or written, Copy reply as its one button, and No reply needed, I already replied and Edit in
// its menu. Each is the person's own change with Undo.

type Line = S["QueueLineView"];

const PAGE = "https" + "://mail.example.com/u/0/#inbox/abc";
const DRAFT = "The interior proofs ship on November 3.";

function reply(over: Partial<Line> = {}): Line {
  return {
    key: "reply:ACT-1",
    group: "send",
    kind: "reply",
    count: 1,
    untrusted: false,
    unpriced: 0,
    actions: ["ACT-1"],
    questions: [],
    outcome: {},
    text: "Tell the shop when the proofs ship",
    subject: "Interior proofs",
    person: "PER-2",
    person_name: "Ana Cole",
    reply: DRAFT,
    reply_reviewed: false,
    ...over,
  };
}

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
    "GET status": () => statusFixture(),
    "GET runtime-config": () => ({ instance: null }),
    ...extra,
  });
  renderApp(
    <RestartProvider hellos={1}>
      <Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={vi.fn()} />
    </RestartProvider>,
  );
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

const TITLE = "Reply to Ana Cole: Interior proofs";
const rowOf = async (title = TITLE) => (await screen.findByRole("group", { name: title })) as HTMLElement;
/** The line opened by its own words, which show the draft and what it answers. */
const opened = async (title = TITLE) => {
  const row = await rowOf(title);
  await userEvent.click(within(row).getByText(title));
  await waitFor(() => expect(row.querySelector("[data-reply-draft]")).not.toBeNull());
  return row;
};
const menuOf = async (user: ReturnType<typeof userEvent.setup>, row: HTMLElement) => user.click(within(row).getByRole("button", { name: /More actions for/ }));

test("a reply owed is one line with who it is to, the message's subject and the draft marked as a draft", async () => {
  show([reply()]);
  const row = await opened();
  expect(within(row).getByText("Reply owed")).toBeInTheDocument();
  expect(within(row).getByText("Draft, not yet reviewed. Nothing has been sent.")).toBeInTheDocument();
  expect(within(row).getByText(DRAFT)).toBeInTheDocument();
  expect(within(row).getByRole("button", { name: "Copy reply" })).toBeInTheDocument();
});

test("Today opens with a reply closed: its draft and its Copy come once the person opens it, and a second press closes it (S-3240)", async () => {
  const user = userEvent.setup();
  show([reply({ reply_message: "Can you tell me when the proofs ship?", reply_address: "front.desk@example.com" })]);
  const row = await rowOf();
  expect(row).not.toHaveTextContent(DRAFT);
  expect(row).not.toHaveTextContent("Can you tell me when the proofs ship?");
  // What could send the answer to the wrong place is said before it is opened.
  expect(within(row).getByText("Your reply goes to front.desk@example.com. The message asks for replies there.")).toBeInTheDocument();
  // Copying approves the draft, so the closed line offers to read it and not to copy it.
  expect(within(row).queryByRole("button", { name: "Copy reply" })).toBeNull();
  const read = within(row).getByRole("button", { name: "Read the reply" });
  expect(read).toHaveAttribute("aria-expanded", "false");
  await user.click(read);
  expect(within(row).getByText(DRAFT)).toBeInTheDocument();
  expect(within(row).getByRole("button", { name: "Copy reply" })).toBeInTheDocument();
  await user.click(within(row).getByRole("button", { name: "Hide details" }));
  expect(row).not.toHaveTextContent(DRAFT);
});

test("a reply line says what the message asks and links to the message showing its real domain", async () => {
  show([reply({ reply_asks: "Asks when the interior proofs ship.", origin: { kind: "link", url: PAGE, source: "SRC-1" } })]);
  const row = await opened();
  expect(within(row).getByText("Asks when the interior proofs ship.")).toBeInTheDocument();
  const link = within(row).getByRole("link", { name: "Open the message" });
  expect(link).toHaveAttribute("href", PAGE);
  expect(row).toHaveTextContent("mail.example.com");
});

test("with nothing recorded about the ask, the message's own first lines show, marked as from outside, and Write reply puts them beside the box", async () => {
  const user = userEvent.setup();
  show([reply({ reply: null, reply_message: "Can you tell me when the proofs ship?", origin: { kind: "source", source: "SRC-1" } })]);
  const row = await opened();
  expect(within(row).getByText("From the email, in its own words:")).toBeInTheDocument();
  expect(within(row).getByText("Can you tell me when the proofs ship?")).toBeInTheDocument();
  await user.click(within(row).getByRole("button", { name: "Write reply" }));
  const form = (await screen.findByLabelText("Your reply")).closest("form") as HTMLElement;
  expect(within(form).getByText("Can you tell me when the proofs ship?")).toBeInTheDocument();
});

test("a reply draft says where it came from at the step that copies or sends it", async () => {
  show([reply()]);
  const row = await opened();
  expect(within(row).getByText("From an email; check the address before you send.")).toBeInTheDocument();
});

test("a reply to someone who is nobody known is to the sender as the message writes it", async () => {
  show([reply({ person: null, person_name: null, sender: "Zed Alder" })]);
  expect(await rowOf("Reply to Zed Alder: Interior proofs")).toBeInTheDocument();
});

test("a draft the person has reviewed says it is theirs", async () => {
  show([reply({ reply_reviewed: true })]);
  const row = await opened();
  expect(within(row).getByText("Your reply")).toBeInTheDocument();
  expect(within(row).queryByText("Draft, not yet reviewed. Nothing has been sent.")).toBeNull();
});

test("Copy reply puts the draft on the clipboard and approves it as it is, and Undo takes the approval back", async () => {
  const user = userEvent.setup();
  const calls = show([reply()], { "POST actions/ACT-1/reply": () => ({ changeset: "CS-1" }), "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [] }) });
  await user.click(within(await opened()).getByRole("button", { name: "Copy reply" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/reply")?.body).toEqual({}));
  expect(await navigator.clipboard.readText()).toBe(DRAFT);
  expect(await screen.findByText("Copied. Paste it into your reply.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("copying a draft that is already reviewed approves nothing again", async () => {
  const user = userEvent.setup();
  const calls = show([reply({ reply_reviewed: true })]);
  await user.click(within(await opened()).getByRole("button", { name: "Copy reply" }));
  expect(await navigator.clipboard.readText()).toBe(DRAFT);
  expect(calls.some((c) => c.route === "POST actions/ACT-1/reply")).toBe(false);
});

test("every copy is kept as copied, a reviewed draft's included, so the message sent can be matched to it", async () => {
  const user = userEvent.setup();
  const calls = show([reply({ reply_reviewed: true })], { "POST replies/ACT-1/copied": () => ({ id: "COPY-1" }) });
  await user.click(within(await opened()).getByRole("button", { name: "Copy reply" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST replies/ACT-1/copied")).toHaveLength(1));
});

test("if the copy can't be kept the draft is still on the clipboard and nothing is shown as wrong", async () => {
  const user = userEvent.setup();
  show([reply({ reply_reviewed: true })]);
  await user.click(within(await opened()).getByRole("button", { name: "Copy reply" }));
  expect(await navigator.clipboard.readText()).toBe(DRAFT);
  expect(await screen.findByText("Copied. Paste it into your reply.")).toBeInTheDocument();
});

test("if the browser blocks copying, nothing is approved and the person is told", async () => {
  const user = userEvent.setup();
  const calls = show([reply()]);
  const row = await opened();
  vi.spyOn(navigator.clipboard, "writeText").mockRejectedValueOnce(new Error("blocked"));
  await user.click(within(row).getByRole("button", { name: "Copy reply" }));
  expect(await screen.findByText(/Copying was blocked/)).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST actions/ACT-1/reply")).toBe(false);
});

test("the menu has No reply needed, I already replied and Edit, and nothing else", async () => {
  const user = userEvent.setup();
  show([reply()]);
  await menuOf(user, await rowOf());
  expect(screen.getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Look closer", "No reply needed", "I already replied", "Edit reply"]);
});

test("No reply needed drops it with the reason at once, and Undo brings it back", async () => {
  const user = userEvent.setup();
  const calls = show([reply()], { "POST actions/ACT-1/drop": () => ({ changeset: "CS-2", drafts: [], acts: [] }), "POST changesets/CS-2/undo": () => ({ restored: [0], skipped: [] }) });
  await menuOf(user, await rowOf());
  await user.click(screen.getByRole("menuitem", { name: "No reply needed" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/drop")?.body).toEqual({ reason: "No reply needed" }));
  expect(await screen.findByText("Dropped: no reply needed.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-2/undo")).toBe(true));
});

test("I already replied opens a short form with the cursor in the words and closes it with them", async () => {
  const user = userEvent.setup();
  const calls = show([reply()], { "POST replies/ACT-1/answered": () => ({ changeset: "CS-3" }) });
  await menuOf(user, await rowOf());
  await user.click(screen.getByRole("menuitem", { name: "I already replied" }));
  const words = await screen.findByLabelText("How did you reply? (optional)");
  await waitFor(() => expect(words).toHaveFocus());
  await user.type(words, "We settled it on the phone");
  await user.click(screen.getByRole("button", { name: "Close it" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST replies/ACT-1/answered")?.body).toEqual({ note: "We settled it on the phone" }));
  expect(await screen.findByText("Closed: you already replied.")).toBeInTheDocument();
});

test("the words are optional: closing with none sends none, and Cancel sends nothing", async () => {
  const user = userEvent.setup();
  const calls = show([reply()], { "POST replies/ACT-1/answered": () => ({ changeset: "CS-4" }) });
  await menuOf(user, await rowOf());
  await user.click(screen.getByRole("menuitem", { name: "I already replied" }));
  await user.click(await screen.findByRole("button", { name: "Cancel" }));
  expect(screen.queryByLabelText("How did you reply? (optional)")).toBeNull();
  await menuOf(user, await rowOf());
  await user.click(screen.getByRole("menuitem", { name: "I already replied" }));
  await user.click(await screen.findByRole("button", { name: "Close it" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST replies/ACT-1/answered").map((c) => c.body)).toEqual([{}]));
});

test("Edit puts the cursor in the draft and saves the person's own words as their reply", async () => {
  const user = userEvent.setup();
  const calls = show([reply()], { "POST actions/ACT-1/reply": () => ({ changeset: "CS-5" }) });
  await menuOf(user, await rowOf());
  await user.click(screen.getByRole("menuitem", { name: "Edit reply" }));
  const box = await screen.findByLabelText("Your reply");
  await waitFor(() => expect(box).toHaveFocus());
  expect(box).toHaveValue(DRAFT);
  await user.clear(box);
  await user.type(box, "Hi, the proofs ship on the third.");
  await user.click(screen.getByRole("button", { name: "Save reply" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/reply")?.body).toEqual({ text: "Hi, the proofs ship on the third." }));
});

test("with no draft the line says why, and Write reply opens the person's own", async () => {
  const user = userEvent.setup();
  const calls = show([reply({ reply: null })], { "POST actions/ACT-1/reply": () => ({ changeset: "CS-6" }) });
  const row = await opened();
  expect(within(row).getByText("No draft yet: nothing the assistant knows answers this. Write your own reply.")).toBeInTheDocument();
  await user.click(within(row).getByRole("button", { name: "Write reply" }));
  const box = await screen.findByLabelText("Your reply");
  await waitFor(() => expect(box).toHaveFocus());
  await user.type(box, "On it.");
  await user.click(screen.getByRole("button", { name: "Save reply" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/reply")?.body).toEqual({ text: "On it." }));
  await menuOf(user, row);
  expect(screen.getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["No reply needed", "I already replied"]);
});

// A name on a mail is whatever its writer typed (S-1447): the line shows the address, and nothing from the records is ready to
// copy to somebody nobody knows until the person has read it.
const STRANGER = "ana.cole@example.net";
const stranger = (over: Partial<Line> = {}) => reply({ person: null, person_name: null, sender: "Ana Cole", sender_address: STRANGER, reply: null, reply_unread: DRAFT, ...over });

test("a reply line for an unknown sender shows its address and carries no prefilled draft from facts", async () => {
  const user = userEvent.setup();
  const calls = show([stranger({ sender_alike_name: "Ana Cole" })], { "POST actions/ACT-1/reply": () => ({ changeset: "CS-9" }) });
  const row = await rowOf(`Reply to Ana Cole (${STRANGER}): Interior proofs`);
  expect(within(row).getByText(`You know Ana Cole, but not at ${STRANGER}. This may be someone else using the name.`)).toBeInTheDocument();
  expect(row).not.toHaveTextContent(DRAFT);
  expect(within(row).queryByRole("button", { name: "Copy reply" })).toBeNull();
  await menuOf(user, row);
  expect(screen.queryByRole("menuitem", { name: "Copy reply" })).toBeNull();
  await user.keyboard("{Escape}");
  // One way to it: read the draft, then keep it or change it as their own words.
  await user.click(within(row).getByRole("button", { name: "Read the draft" }));
  expect(await within(row).findByRole("textbox", { name: "Your reply" })).toHaveValue(DRAFT);
  await user.click(within(row).getByRole("button", { name: "Save reply" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/reply")?.body).toEqual({ text: DRAFT }));
});

test("a reply the person has read to an unknown sender still says whose address it is before Copy", async () => {
  show([stranger({ sender: "The Shop", reply: DRAFT, reply_unread: null, reply_reviewed: true })]);
  const row = await opened(`Reply to The Shop (${STRANGER}): Interior proofs`);
  expect(within(row).getByText(`Nobody you know uses ${STRANGER}.`)).toBeInTheDocument();
  expect(within(row).getByRole("button", { name: "Copy reply" })).toBeInTheDocument();
});

test("a sender who gives no name is shown by the address once", async () => {
  show([stranger({ sender: STRANGER })]);
  expect(await rowOf(`Reply to ${STRANGER}: Interior proofs`)).toBeInTheDocument();
});

test("a line that can't say who is asking says so, and its draft waits to be read", async () => {
  show([stranger({ sender: null, sender_address: null, sender_unsaid: true })]);
  const row = (await screen.findByText("This doesn't say who is asking.")).closest("[role=group]") as HTMLElement;
  expect(row).not.toHaveTextContent(DRAFT);
  expect(within(row).queryByRole("button", { name: "Copy reply" })).toBeNull();
  expect(within(row).getByRole("button", { name: "Read the draft" })).toBeInTheDocument();
});

test("a line says who a reply to everyone would leave out, as the message wrote them", async () => {
  show([reply({ reply_leaves_out: ["Dana Cole <dana.cole>"] }), reply({ key: "reply:ACT-2", subject: "Paper order" })]);
  const said = await screen.findByText(/A reply to everyone would leave someone out.*Dana Cole <dana\.cole>/);
  expect(said.closest("[role=group]")).toHaveTextContent("Interior proofs");
  expect(screen.getAllByText(/would leave someone out/)).toHaveLength(1);
});

test("a line whose message asks for replies at another address says where the reply goes, and any other line doesn't", async () => {
  show([reply({ reply_address: "front.desk@example.com" }), reply({ key: "reply:ACT-2", subject: "Paper order" })]);
  const said = await screen.findByText("Your reply goes to front.desk@example.com. The message asks for replies there.");
  expect(said.closest("[role=group]")).toHaveTextContent("Interior proofs");
  expect(screen.getAllByText(/The message asks for replies there/)).toHaveLength(1);
  expect(screen.queryByText("This doesn't say who is asking.")).toBeNull();
});

test("the facts an answer comes from stand beside the draft for the person alone, each a link, and none is in what is copied (S-2846)", async () => {
  const user = userEvent.setup();
  show([reply({ reply_from: [{ id: "FCT-3", text: "The interior proofs ship on November 3" }] })], { "POST actions/ACT-1/reply": () => ({ changeset: "CS-1" }) });
  const row = await opened();
  expect(within(row).getByText(/only you see this/)).toBeInTheDocument();
  expect(within(row).getByRole("link", { name: "The interior proofs ship on November 3" }).getAttribute("href")).toMatch(/#records\/fact\/FCT-3$/);
  await user.click(within(row).getByRole("button", { name: "Copy reply" }));
  expect(await navigator.clipboard.readText()).toBe(DRAFT);
});

test("a reply whose answer isn't known says under it what the person has to add (S-2839)", async () => {
  show([reply({ reply: null, reply_needs: "the date the proofs ship" })]);
  const row = await opened();
  expect(within(row).getByText("You'll need to add the date the proofs ship.")).toBeInTheDocument();
  expect(row).not.toHaveTextContent("No draft yet");
});

for (const [who, over, opens] of [
  ["somebody known", {}, "Edit reply"],
  ["somebody nobody knows", { reply: null, reply_unread: DRAFT, person: null, person_name: null, sender: "Ana Cole" }, "Read the draft"],
] as const) {
  test(`where a draft to ${who} opens, Copy reply stands beside Save reply, copies the words in the box and keeps them (S-2841)`, async () => {
    const user = userEvent.setup();
    const calls = show([reply({ ...over })], { "POST actions/ACT-1/reply": () => ({ changeset: "CS-1" }), "POST replies/ACT-1/copied": () => ({ copied: true }) });
    const row = await rowOf();
    const direct = within(row).queryByRole("button", { name: opens });
    if (direct) await user.click(direct);
    else {
      await menuOf(user, row);
      await user.click(await screen.findByRole("menuitem", { name: opens }));
    }
    const box = await screen.findByLabelText("Your reply");
    const form = box.closest("form") as HTMLElement;
    expect(within(form).getByRole("button", { name: "Save reply" })).toBeInTheDocument();
    await user.type(box, "\n\nSee you there.");
    await user.click(within(form).getByRole("button", { name: "Copy reply" }));
    const words = `${DRAFT}\n\nSee you there.`;
    await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/reply")?.body).toEqual({ text: words }));
    expect(await navigator.clipboard.readText()).toBe(words);
    await waitFor(() => expect(screen.queryByLabelText("Your reply")).toBeNull());
  });
}

test("the to-do's own page shows the reply it owes, with the same draft and choices as Today, and none of its stored fields again (S-2844)", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET record?kind=action&id=ACT-1": () => ({ kind: "action", id: "ACT-1", version: 3, fields: { id: "ACT-1", text: "Reply to Ana Cole: interior proofs", status: "open", reply: DRAFT, reply_owed: true, reply_from: ["FCT-3"] }, long_text: [] }),
    "GET kinds/action": () => ({ kind: "action", fields: [] }),
    "GET record-pages/ACT-1?kind=action": () => ({ kind: "action", id: "ACT-1", version: 3, name: "Reply to Ana Cole: interior proofs", details: [], open_actions: [], open_questions: [], completed_actions: [], facts: [], fact_source: null, activity: [] }),
    "GET people": () => [],
    "GET projects": () => [],
    "GET settings": () => ({ fingerprint: "fp", items: [] }),
    "GET lists": () => [],
    "GET organizations": () => [],
    "GET plugin-actions?kind=action&id=ACT-1": () => [],
    "GET task-kinds?kind=action&id=ACT-1": () => [],
    "GET actions/ACT-1/reply": () => ({ line: reply() }),
    "POST actions/ACT-1/reply": () => ({ changeset: "CS-1" }),
  });
  renderApp(<RecordPage kind="action" id="ACT-1" onBack={() => {}} />);
  const owed = await screen.findByRole("region", { name: "Your reply" });
  expect(within(owed).getByText(DRAFT)).toBeInTheDocument();
  expect(screen.getAllByText(DRAFT)).toHaveLength(1);
  expect(document.body).not.toHaveTextContent("FCT-3");
  await user.click(within(owed).getByRole("button", { name: "Copy reply" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST actions/ACT-1/reply")).toBe(true));
});

test("while it is asked who a message is from, its reply stands right under the question and can be read without answering (S-2844)", async () => {
  const user = userEvent.setup();
  const whose = { ...reply(), key: "whose:who:zed alder", group: "decide", kind: "whose", state: "who", subject: null, text: "Reply to Zed Alder", names: ["Reply to Zed Alder"], person: null, person_name: null, sender: "Zed Alder", reply: null, actions: [], reply_actions: ["ACT-1"] } as unknown as Line;
  show([whose, reply({ person: null, person_name: null, sender: "Zed Alder", reply: null, reply_unread: DRAFT })]);
  const row = await rowOf("Reply to Zed Alder: Interior proofs");
  await user.click(within(row).getByRole("button", { name: "Read the draft" }));
  expect(await screen.findByLabelText("Your reply")).toHaveValue(DRAFT);
  const question = document.querySelector("[data-queue-line='whose']") as HTMLElement;
  expect(question.compareDocumentPosition(row) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  await user.click(within(question).getByRole("button", { name: /More actions for/ }));
  expect(await screen.findByRole("menuitem", { name: "Read the reply" })).toBeInTheDocument();
});
