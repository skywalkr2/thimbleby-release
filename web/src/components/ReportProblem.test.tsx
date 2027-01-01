import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, Refuse, renderApp } from "../test-utils";
import { ReportProblem } from "./ReportProblem";

type Problem = S["FeedbackProblem"];
const PROBLEM: Problem = {
  at: "2026-10-21T08:00:00Z",
  doing: "source_read",
  what: "folder",
  service: null,
  adapter: null,
  program_version: null,
  count: 1,
  params: {},
  status: null,
  error_kind: "outage",
  text: "couldn't read <path>",
};
const DETAILS = "2026-01-01 08:00:00 ERROR engine.example: the source did not answer";
const ANSWER = "The assistant's last answer, from the request made 2026-10-21:\nIt holds the person's <b>own</b> material.";
const FACTS = { enabled: true, version: "9.8.7", system: "Example OS 1", reply_to: "own@example.com", details: DETAILS, answer: "" };

const SENT_BACK: S["FeedbackProblems"]["answers"] = [
  { what: "notes", read: 12, sent_back_once: 2, sent_back_more: 1, stronger: 1, checks: [{ name: "evidence", count: 3 }, { name: "cut-off", count: 1 }] },
  { what: "ask", read: 4, sent_back_once: 0, sent_back_more: 0, stronger: 0, checks: [] },
];
const SENT_BACK_LINES = [
  "Answers sent back, days looked at: 3",
  "notes: 12 read, 2 sent back once, 1 sent back more than once, 1 went to the stronger model",
  "Sent back by: evidence (3), cut-off (1)",
  "ask: 4 read, 0 sent back once, 0 sent back more than once, 0 went to the stronger model",
].join("\n");

/** The app's own making of a report's text, as `/api/report/copy` and `/api/report/send` share it, with a gap for one value. */
const KNOWN = "marigold-41";
const leaves = (sent: unknown) => {
  const body = sent as S["ReportSend"];
  const gap = (text = "") => text.replaceAll(KNOWN, "[left out]");
  const all = [body.words, body.problems, body.details].join("\n");
  return { words: gap(body.words), reply_to: body.reply_to, version: "9.8.7", system: "Example OS 1", problems: gap(body.problems), details: gap(body.details), removed_lines: 0, left_out: all.includes(KNOWN) };
};

function open(over: { copy?: (body: unknown) => unknown;  send?: () => unknown; problems?: Problem[]; answers?: S["FeedbackProblems"]["answers"]; facts?: Partial<typeof FACTS> } = {}) {
  const calls = fakeApi({
    "GET report/facts": () => ({ ...FACTS, ...over.facts }),
    "GET feedback/problems": () => ({ problems: over.problems ?? [PROBLEM], days: 3, answers: over.answers ?? [] }),
    "POST report/send": over.send ?? (() => ({ ok: true, why: null })),
    "POST report/copy": over.copy ?? leaves,
  });
  const onClose = vi.fn();
  renderApp(<ReportProblem onClose={onClose} />);
  return { calls, onClose, user: userEvent.setup() };
}

const words = () => screen.getByLabelText("What happened?");
const preview = () => screen.getByLabelText("What will be sent", { selector: "textarea" }) as HTMLTextAreaElement;
const detailsBox = () => screen.queryByLabelText("Technical details", { selector: "textarea" }) as HTMLTextAreaElement | null;
const sends = (calls: ReturnType<typeof open>["calls"]) => calls.filter((c) => c.route === "POST report/send");

test("the cursor is in the first field, and Send waits for words", async () => {
  open();
  expect(screen.getByRole("dialog", { name: "Report a problem" })).toBeInTheDocument();
  expect(words()).toHaveFocus();
  expect(screen.getByRole("button", { name: "Send to the makers" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Send to the makers" })).toHaveAccessibleDescription("Write a few words to continue.");
});

test("what will be sent shows the words, the reply address, the version, the system, the problem lines and the technical details, and nothing is sent before Send", async () => {
  const { calls, user } = open();
  await waitFor(() => expect(screen.getByLabelText(/Your email address/)).toHaveValue("own@example.com"));
  expect(await screen.findByRole("checkbox", { name: "Include the recent problems (1)" })).toBeChecked();
  await user.type(words(), "The list is empty");
  const shown = preview().value;
  expect(shown).toContain("The list is empty");
  expect(shown).toContain("Reply to: own@example.com");
  expect(shown).toContain("App version: 9.8.7");
  expect(shown).toContain("System: Example OS 1");
  expect(shown).toContain("Recent problems");
  expect(shown).toContain("Doing: reading folder");
  expect(shown).toContain("Said: couldn't read <path>");
  expect(detailsBox()?.value).toBe(DETAILS);
  expect(sends(calls)).toHaveLength(0);
  // Unticking takes every problem line out; clearing the address says nobody is named.
  await user.click(screen.getByRole("checkbox", { name: "Include the recent problems (1)" }));
  await user.clear(screen.getByLabelText(/Your email address/));
  expect(preview().value).not.toContain("Recent problems");
  expect(preview().value).toContain("Reply to: nobody");
});

test("Send posts exactly the words, the address and the lines shown, once, says so and closes", async () => {
  const { calls, onClose, user } = open();
  await waitFor(() => expect(screen.getByLabelText(/Your email address/)).toHaveValue("own@example.com"));
  await screen.findByRole("checkbox", { name: "Include the recent problems (1)" });
  await user.type(words(), "It broke");
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  const [only] = sends(calls);
  expect(sends(calls)).toHaveLength(1);
  const body = only.body as { words: string; reply_to: string; problems: string };
  expect(only.body).toMatchObject({ kind: "problem" });
  expect(body.words).toBe("It broke");
  expect(body.reply_to).toBe("own@example.com");
  expect(body.problems.startsWith("Recent problems")).toBe(true);
  expect(preview().value).toContain(body.problems);
  expect(await screen.findByText("Sent. Thank you: the makers have your report.")).toBeInTheDocument();
});

test("a bad reply address is named and holds Send; a person with no address on record starts with an empty field", async () => {
  const { user } = open({ facts: { reply_to: "" } });
  await user.type(words(), "It broke");
  const field = screen.getByLabelText(/Your email address/);
  expect(field).toHaveValue("");
  await waitFor(() => expect(screen.getByRole("button", { name: "Send to the makers" })).toBeEnabled());
  await user.type(field, "not an address");
  expect(await screen.findByRole("status")).toHaveTextContent(/doesn't look like an email address/);
  expect(screen.getByRole("button", { name: "Send to the makers" })).toBeDisabled();
});

test("a report the form did not take says why in words, keeps the dialog and the text, and offers Try again and Copy the report", async () => {
  let answer: unknown = { ok: false, why: "offline" };
  const { calls, onClose, user } = open({ send: () => answer });
  await user.type(words(), "It broke");
  await waitFor(() => expect(screen.getByRole("button", { name: "Send to the makers" })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("isn't connected to the internet. Nothing was sent.");
  expect(onClose).not.toHaveBeenCalled();
  expect(words()).toHaveValue("It broke");
  // The toast and the dialog both offer the two ways on; the dialog's are used here, the toast's are checked to be there.
  expect(screen.getAllByRole("button", { name: "Copy the report" })).toHaveLength(2);
  expect(screen.getAllByRole("button", { name: "Try again" })).toHaveLength(2);
  const dialog = within(screen.getByRole("dialog"));
  await user.click(dialog.getByRole("button", { name: "Copy the report" }));
  expect(await navigator.clipboard.readText()).toContain("It broke");
  expect(await navigator.clipboard.readText()).toContain("App version: 9.8.7");
  answer = { ok: true, why: null };
  await user.click(dialog.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  expect(sends(calls)).toHaveLength(2);
});

test("a server that cannot be reached at all is told as the form not answering", async () => {
  const { user } = open({ send: () => new Refuse(500, "boom") });
  await user.type(words(), "It broke");
  await waitFor(() => expect(screen.getByRole("button", { name: "Send to the makers" })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("isn't answering right now");
});

async function refusedWith(status: number, reason: string) {
  const { user } = open({ send: () => new Refuse(status, reason) });
  await user.type(words(), "It broke");
  await waitFor(() => expect(screen.getByRole("button", { name: "Send to the makers" })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  const said = await screen.findByRole("alert");
  expect(said).toHaveTextContent(reason);
  expect(said).not.toHaveTextContent("isn't answering");
}

test("a report the app itself finds too long says the app's own reason, never that the form isn't answering", async () => {
  await refusedWith(422, "The details are longer than the form takes.");
});

test("a report whose answer changed says the app's own reason, never that the form isn't answering", async () => {
  await refusedWith(409, "The answer shown is no longer the one kept. Open the report again.");
});

test("the words take no more than the form does, and near the limit a counter says how many are left", async () => {
  const { user } = open({ facts: { words_max: 50 } as Partial<typeof FACTS> });
  await waitFor(() => expect(words()).toHaveAttribute("maxLength", "50"));
  await user.type(words(), "x".repeat(40));
  expect(screen.queryByText(/characters? left/)).not.toBeInTheDocument();
  await user.type(words(), "y".repeat(20));
  expect(words()).toHaveValue("x".repeat(40) + "y".repeat(10));
  expect(screen.getByText("0 characters left")).toBeInTheDocument();
});

test("the technical details are on by default and sent as shown", async () => {
  const { calls, user } = open();
  await user.type(words(), "It broke");
  const box = await screen.findByRole("checkbox", { name: "Include technical details" });
  expect(box).toBeChecked();
  await waitFor(() => expect(screen.getByRole("button", { name: "Send to the makers" })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(sends(calls)).toHaveLength(1));
  expect(sends(calls)[0].body).toMatchObject({ details: DETAILS, include_details: true });
});

test("with the technical details taken out they are not shown and the send carries none", async () => {
  const { calls, user } = open();
  await user.type(words(), "It broke");
  await user.click(await screen.findByRole("checkbox", { name: "Include technical details" }));
  expect(detailsBox()).toBeNull();
  await waitFor(() => expect(screen.getByRole("button", { name: "Send to the makers" })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(sends(calls)).toHaveLength(1));
  expect(sends(calls)[0].body).toMatchObject({ details: "", include_details: false });
});

test("with no technical details there is no checkbox for them", async () => {
  open({ facts: { details: "" } });
  await screen.findByRole("checkbox", { name: "Include the recent problems (1)" });
  expect(screen.queryByRole("checkbox", { name: "Include technical details" })).toBeNull();
});

test("with the facts still loading, words are enough: Send works, and the preview says the version and system come later", async () => {
  const calls = fakeApi({
    "GET report/facts": () => new Promise(() => {}),
    "GET feedback/problems": () => ({ problems: [] }),
    "POST report/send": () => ({ ok: true, why: null }),
  });
  const onClose = vi.fn();
  renderApp(<ReportProblem onClose={onClose} />);
  const user = userEvent.setup();
  expect(screen.getByRole("button", { name: "Send to the makers" })).toHaveAccessibleDescription("Write a few words to continue.");
  await user.type(words(), "It broke");
  expect(screen.getByRole("button", { name: "Send to the makers" })).toBeEnabled();
  expect(screen.getByRole("button", { name: "Copy the report" })).toBeEnabled();
  expect(preview().value).toContain("App version: added when it is sent");
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  expect(sends(calls)).toHaveLength(1);
  expect(sends(calls)[0].body).toMatchObject({ words: "It broke", include_details: true });
});

test("with the facts failed, the form says so in a line, and Send still works", async () => {
  const calls = fakeApi({
    "GET report/facts": () => new Refuse(503, "busy"),
    "GET feedback/problems": () => ({ problems: [] }),
    "POST report/send": () => ({ ok: true, why: null }),
  });
  const onClose = vi.fn();
  renderApp(<ReportProblem onClose={onClose} />);
  const user = userEvent.setup();
  await user.type(words(), "It broke");
  expect(await screen.findByText(/version and system couldn't be read just now/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Send to the makers" })).toBeEnabled();
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  expect(sends(calls)).toHaveLength(1);
});

test("a bad reply address is the reason Send is held, not the missing words", async () => {
  const { user } = open({ facts: { reply_to: "" } });
  await user.type(words(), "It broke");
  await user.type(screen.getByLabelText(/Your email address/), "not an address");
  expect(screen.getByRole("button", { name: "Send to the makers" })).toHaveAccessibleDescription(/doesn't look like an email address/);
});

test("the preview has one visible heading", async () => {
  open();
  const shown = screen.getAllByText("What will be sent").filter((el) => !el.classList.contains("sr"));
  expect(shown).toHaveLength(1);
});

const answerBox = () => screen.queryByLabelText("The assistant's last answer", { selector: "textarea" }) as HTMLTextAreaElement | null;
const answerChoice = () => screen.queryByRole("checkbox", { name: "Include the assistant's last answer: it contains your material" });

const SLOW = { fingerprint: "people@2026-12-14", screen: "people", name: "People", seconds: 4.2, title: "People is slow to open", text: "The People screen took 4.2 seconds to open, three times in a row." };
const slowChoice = () => screen.queryByRole("checkbox", { name: "Include that People was slow to open (4.2 s)" });

test("a slow screen is offered in the form, shown once in what will be sent, and sent by its fingerprint; left out, it is not sent", async () => {
  const { calls, user } = open({ facts: { slow_screens: [SLOW, SLOW] } as Partial<typeof FACTS> });
  const choice = await screen.findByRole("checkbox", { name: "Include that People was slow to open (4.2 s)" });
  expect(choice).toBeChecked();
  await user.type(words(), "It was slow");
  expect(preview().value.split(SLOW.text)).toHaveLength(2); // one copy, however many times it was listed
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(sends(calls)).toHaveLength(1));
  expect(sends(calls)[0].body).toMatchObject({ slow: [SLOW.fingerprint] });
  expect(String((sends(calls)[0].body as { problems: string }).problems)).not.toContain(SLOW.text);
});

test("a slow screen left out of the report is not sent and its words leave the preview", async () => {
  const { calls, user } = open({ facts: { slow_screens: [SLOW] } as Partial<typeof FACTS> });
  await user.click(await screen.findByRole("checkbox", { name: "Include that People was slow to open (4.2 s)" }));
  await user.type(words(), "Something else");
  expect(preview().value).not.toContain(SLOW.text);
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(sends(calls)).toHaveLength(1));
  expect(sends(calls)[0].body).toMatchObject({ slow: [] });
});

test("with no slow screen, nothing about one is offered", async () => {
  open();
  await screen.findByRole("checkbox", { name: "Include technical details" });
  expect(slowChoice()).toBeNull();
});

test("with no kept answer the choice is not offered", async () => {
  open();
  await screen.findByRole("checkbox", { name: "Include technical details" });
  expect(answerChoice()).toBeNull();
  expect(answerBox()).toBeNull();
});

test("a kept answer is offered off: nothing of it is shown or sent until it is turned on, then exactly the shown text is sent as plain text", async () => {
  const { calls, user } = open({ facts: { answer: ANSWER } });
  const choice = await screen.findByRole("checkbox", { name: "Include the assistant's last answer: it contains your material" });
  expect(choice).not.toBeChecked();
  expect(answerBox()).toBeNull();
  await user.type(words(), "It stopped");
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(sends(calls)).toHaveLength(1));
  expect(sends(calls)[0].body).toMatchObject({ include_answer: false, answer_block: "" });
  expect(JSON.stringify(sends(calls)[0].body)).not.toContain("material");
});

test("turned on, the answer is previewed as plain text and the same text is sent", async () => {
  const { calls, user } = open({ facts: { answer: ANSWER } });
  await user.click(await screen.findByRole("checkbox", { name: "Include the assistant's last answer: it contains your material" }));
  expect(answerBox()).not.toBeNull();
  expect(answerBox()!.value).toBe(ANSWER);
  expect(answerBox()).toHaveAttribute("readonly");
  expect(document.querySelector("b")).toBeNull(); // never rendered as markup
  await user.type(words(), "It stopped");
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(sends(calls)).toHaveLength(1));
  expect(sends(calls)[0].body).toMatchObject({ include_answer: true, answer_block: ANSWER });
});

test("lines that may hold the person's material show as removed with a note, and the report still goes and says what was left out", async () => {
  const removed = `2026-01-01 08:00:00 WARNING engine.example: slow\n[removed: may contain your material]`;
  const { calls, user } = open({
    facts: { details: removed, removed_lines: 1 } as Partial<typeof FACTS>,
    send: () => ({ ok: true, why: null, removed_lines: 1 }),
  });
  await user.type(words(), "It broke");
  await waitFor(() => expect(detailsBox()?.value).toContain("[removed: may contain your material]"));
  expect(screen.getByText(/1 line is marked removed: it may contain your material/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(sends(calls)).toHaveLength(1));
  expect(sends(calls)[0].body).toMatchObject({ details: removed });
  expect(await screen.findByText(/1 line was left out because it may contain your material/)).toBeInTheDocument();
});

test("a password or code left out on sending is said when the report has gone", async () => {
  const { calls, user } = open({ send: () => ({ ok: true, why: null, removed_lines: 0, left_out: true }) });
  await user.type(words(), "It broke");
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(sends(calls)).toHaveLength(1));
  expect(await screen.findByText(/the makers have your report\. A password or code the app knows was in it and was left out\./)).toBeInTheDocument();
});

test("with nothing removed there is no note", async () => {
  open();
  await waitFor(() => expect(detailsBox()?.value).toBe(DETAILS));
  expect(screen.queryByText(/marked removed/)).not.toBeInTheDocument();
});

// ---- an idea or a comment, and the numbers a person shares (S-1993) ---------------------------------------------------

/** The form as "An idea or a comment" opens it, on an app that has problems, log lines, a kept answer and a slow screen to offer. */
function openIdea(over: { send?: () => unknown; facts?: Partial<typeof FACTS> } = {}) {
  const calls = fakeApi({
    "GET report/facts": () => ({ ...FACTS, answer: ANSWER, slow_screens: [SLOW], ...over.facts }),
    "GET feedback/problems": () => ({ problems: [PROBLEM] }),
    "POST report/copy": leaves,
    "POST report/send": over.send ?? (() => ({ ok: true, why: null })),
  });
  const onClose = vi.fn();
  renderApp(<ReportProblem kind="comment" onClose={onClose} />);
  return { calls, onClose, user: userEvent.setup() };
}
const idea = () => screen.getByLabelText("What happened, or what would help?");

test("an idea shows exactly what goes, offers no problem or log lines, and is sent as a comment (S-1993)", async () => {
  const { calls, onClose, user } = openIdea();
  expect(screen.getByRole("dialog", { name: "Your idea or comment" })).toBeInTheDocument();
  expect(idea()).toHaveFocus();
  await waitFor(() => expect(screen.getByLabelText(/Your email address/)).toHaveValue("own@example.com"));
  await user.type(idea(), "A weekly view would help");
  expect(preview().value).toBe("A weekly view would help\n\nReply to: own@example.com\nApp version: 9.8.7\nSystem: Example OS 1");
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(detailsBox()).toBeNull();
  // Nothing of the problems was even asked for, and the facts were asked for as an idea's.
  expect(calls.map((c) => c.route)).toEqual(["GET report/facts?kind=comment"]);
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  expect(sends(calls)).toHaveLength(1);
  expect(sends(calls)[0].body).toEqual({
    kind: "comment",
    words: "A weekly view would help",
    reply_to: "own@example.com",
    problems: "",
    details: "",
    include_details: false,
    answer_block: "",
    include_answer: false,
    slow: [],
  });
  expect(await screen.findByText("Sent. Thank you: the makers have your message.")).toBeInTheDocument();
});

test.each([
  ["offline", "Your message did not go: this computer isn't connected to the internet. Nothing was sent."],
  ["busy", "Your message did not go: the makers' form asked to wait. Try again in a minute. Nothing was sent."],
  ["refused", "Your message did not go: the makers' form did not accept it. Nothing was sent."],
  ["unavailable", "Your message did not go: the makers' form isn't answering right now. Nothing was sent."],
])("an idea that did not go (%s) says why, keeps what was typed, and can be copied or sent again", async (why, said) => {
  let answer: unknown = { ok: false, why };
  const { calls, onClose, user } = openIdea({ send: () => answer });
  await user.type(idea(), "A weekly view would help");
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(said);
  expect(onClose).not.toHaveBeenCalled();
  expect(idea()).toHaveValue("A weekly view would help");
  const dialog = within(screen.getByRole("dialog"));
  await user.click(dialog.getByRole("button", { name: "Copy the message" }));
  expect(await screen.findByText(/^Copied/)).toBeInTheDocument();
  expect(await navigator.clipboard.readText()).toBe(`Idea or comment on Thimbleby 9.8.7\n\n${preview().value}`);
  answer = { ok: true, why: null };
  await user.click(dialog.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  expect(sends(calls)).toHaveLength(2);
});

test("an idea the app itself finds too long says so, keeps what was typed, and a second press while it goes sends nothing more", async () => {
  let finish: (answer: unknown) => void = () => undefined;
  const { calls, user } = openIdea({ facts: { words_max: 30 } as Partial<typeof FACTS>, send: () => new Promise((done) => (finish = done)) });
  await waitFor(() => expect(idea()).toHaveAttribute("maxLength", "30"));
  await user.type(idea(), "x".repeat(40));
  expect(idea()).toHaveValue("x".repeat(30));
  expect(screen.getByText("0 characters left")).toBeInTheDocument();
  await user.dblClick(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(sends(calls)).toHaveLength(1));
  finish(new Refuse(422, "The words are longer than the form takes."));
  expect(await screen.findByRole("alert")).toHaveTextContent("Your message did not go: The words are longer than the form takes. Nothing was sent.");
  expect(idea()).toHaveValue("x".repeat(30));
  expect(sends(calls)).toHaveLength(1);
});

test("how often answers were sent back is shown before it is sent, with no problem to report too, and can be left out", async () => {
  const { calls, user } = open({ problems: [], answers: SENT_BACK });
  const choice = await screen.findByRole("checkbox", { name: "Include how often answers were sent back" });
  expect(choice).toBeChecked();
  await user.type(words(), "It asks again and again");
  expect(preview().value).toContain(SENT_BACK_LINES);
  await user.click(choice);
  expect(preview().value).not.toContain("sent back");
  await user.click(choice);
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(sends(calls)).toHaveLength(1));
  expect((sends(calls)[0].body as { problems: string }).problems).toBe(SENT_BACK_LINES);
});

test("a long list of problems is cut to leave room for how often answers were sent back", async () => {
  const many = Array.from({ length: 400 }, (_, n) => ({ ...PROBLEM, text: `failure ${n} ${"x".repeat(80)}` }));
  open({ problems: many, answers: SENT_BACK });
  await screen.findByRole("checkbox", { name: "Include how often answers were sent back" });
  expect(preview().value).toContain(SENT_BACK_LINES);
  expect(preview().value.slice(preview().value.indexOf("Recent problems")).length).toBeLessThanOrEqual(20000);
});

test("a password typed into a report is a gap in the copied text as it is in the sent one, and the toast says so", async () => {
  const { calls, user } = open();
  await screen.findByRole("checkbox", { name: "Include the recent problems (1)" });
  await user.type(words(), `The folder opens with ${KNOWN} and shows nothing`);
  await user.click(screen.getByRole("button", { name: "Copy the report" }));
  expect(await screen.findByText("Copied. Paste it into an email to send it yourself. A password or code the app knows was in it and was left out.")).toBeInTheDocument();
  const copied = await navigator.clipboard.readText();
  expect(copied).not.toContain(KNOWN);
  expect(copied).toBe(`Problem report from Thimbleby 9.8.7\n\n${preview().value.replace(KNOWN, "[left out]")}\n\nTechnical details\n${DETAILS}`);
  // The same body goes to both, so the two texts can't differ.
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(sends(calls)).toHaveLength(1));
  expect(calls.find((c) => c.route === "POST report/copy")?.body).toEqual(sends(calls)[0]?.body);
});

test("when the app can't make the copy, nothing reaches the clipboard and the dialog says why", async () => {
  const { user } = open({ copy: () => new Refuse(503, "down") });
  await navigator.clipboard.writeText("what was there before");
  await user.type(words(), `It broke with ${KNOWN}`);
  await user.click(screen.getByRole("button", { name: "Copy the report" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Nothing left the app: the app isn’t answering right now. Try again in a moment.");
  expect(await navigator.clipboard.readText()).toBe("what was there before");
  expect(screen.queryByText(/^Copied/)).toBeNull();
  expect(words()).toHaveValue(`It broke with ${KNOWN}`);
});
