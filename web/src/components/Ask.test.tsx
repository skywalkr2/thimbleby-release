import "@testing-library/jest-dom/vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, renderApp, statusFixture } from "../test-utils";
import { setSideChoice } from "../lib/sides";
import { Ask } from "./Ask";
import { onPasteIt, type PasteIt } from "../lib/paste-it";

type AskItem = S["AskView"];

const ask = (id: string, extra: Partial<AskItem> = {}): AskItem => ({
  id,
  question: `Question ${id}`,
  state: "queued",
  waiting: "With the assistant, starting now",
  created_at: "2026-03-04T10:30:00+00:00",
  changeset: null,
  answer: null,
  proposals: [],
  reports: [],
  version: 1,
  waiting_for_go: false,
  reviewed: false,
  ops: [],
  ...extra,
});

const setting = (key: string, value: unknown, description = key): S["SettingItem"] => ({
  key,
  file: "demo",
  group: "demo",
  description,
  type: "text",
  options: [],
  value,
  default: value,
  source: "default",
  locked: false,
  basic: true,
  editable: true,
});

const saved = (key: string, before: unknown, after: unknown): S["SettingsSaved"] => ({
  changes: [{ key, before, after, was_default: true, is_default: false }],
  fingerprint: "fp-2",
  needs_restart: false,
});

function open(asks: AskItem[], extra: Record<string, (b: unknown) => unknown> = {}, initial?: string, feedbackTo?: string | null) {
  const calls = fakeApi({
    "GET asks": () => asks,
    "GET settings": () => ({ fingerprint: "fp-1", items: [setting("demo.thing", 5, "How many things")] }),
    ...extra,
  });
  const onClose = vi.fn();
  renderApp(<Ask onClose={onClose} initial={initial} feedbackTo={feedbackTo} />);
  return { calls, onClose };
}

const item = async (question: string) => (await screen.findByRole("listitem", { name: question })) as HTMLElement;
const sent = (calls: Array<{ route: string; body: unknown }>, route: string) => calls.find((c) => c.route === route)?.body;

test("the dialog is named for the assistant and the question field has the focus", async () => {
  open([]);
  expect(screen.getByRole("dialog", { name: "Ask Helper" })).toBeInTheDocument();
  expect(screen.getByLabelText("Your question")).toHaveFocus();
  // While nothing has been asked yet the recent list is not drawn at all.
  await waitFor(() => expect(screen.queryByRole("heading", { name: "Recent questions" })).toBeNull());
  expect(screen.queryByText("No questions yet.")).toBeNull();
});

test("a question can start filled in", async () => {
  open([], {}, "How do I add a source?");
  expect(screen.getByLabelText("Your question")).toHaveValue("How do I add a source?");
});

test("asking posts the question, clears the field and lists it", async () => {
  const asks: AskItem[] = [];
  const { calls } = open(asks, {
    "POST ask": (body) => {
      asks.unshift(ask("r1", { question: (body as { question: string }).question }));
      return { id: "r1" };
    },
  });
  const user = userEvent.setup();
  const field = screen.getByLabelText("Your question");
  await user.type(field, "What is due this week?");
  await user.click(screen.getByRole("button", { name: "Ask" }));
  await waitFor(() => expect(sent(calls, "POST ask")).toEqual({ question: "What is due this week?" }));
  expect(await item("What is due this week?")).toHaveTextContent("Waiting");
  expect(field).toHaveValue("");
  expect(field).toHaveFocus();
});

test("Enter asks and Shift+Enter starts a new line", async () => {
  const { calls } = open([], { "POST ask": () => ({ id: "r1" }) });
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Your question"), "First{Shift>}{Enter}{/Shift}Second{Enter}");
  await waitFor(() => expect(sent(calls, "POST ask")).toEqual({ question: "First\nSecond" }));
});

test("nothing is asked with an empty field, and it says so only once Ask is pressed (S-3236)", async () => {
  const user = userEvent.setup();
  const { calls } = open([], { "POST ask": () => ({ id: "Q-1" }) });
  const box = screen.getByLabelText("Your question");
  expect(screen.queryByText("Write a question first.")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Write a question first.");
  expect(box).toHaveFocus();
  expect(box).toHaveAccessibleDescription(/Write a question first\./);
  expect(sent(calls, "POST ask")).toBeUndefined();
  // Writing takes it away; and once a question went, the emptied box is ready for the next one and says nothing.
  await user.type(box, "Where is the parcel of bulbs?");
  expect(screen.queryByText("Write a question first.")).toBeNull();
  await waitFor(() => expect(screen.getByRole("button", { name: "Ask" })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: "Ask" }));
  await waitFor(() => expect(box).toHaveValue(""));
  expect(screen.queryByText("Write a question first.")).toBeNull();
});

test("each state is said in words, with why it is waiting", async () => {
  open([
    ask("q", { state: "queued", waiting: "Next batch at 3:00" }),
    ask("w", { state: "running", waiting: "Working now" }),
    ask("n", { state: "needs_you", waiting: "Waiting for your answer" }),
    ask("f", { state: "failed", waiting: "Paused until the limit resets" }),
    ask("a", { state: "done", waiting: null, answer: { text: "It is Tuesday.", cites: [] } }),
    ask("r", { state: "review", waiting: "In your list to look at", answer: { text: "Done.", cites: [] } }),
  ]);
  expect(await item("Question q")).toHaveTextContent(/Waiting\s*Next batch at 3:00/);
  expect(await item("Question w")).toHaveTextContent("Working on it");
  expect(await item("Question n")).toHaveTextContent(/Needs you\s*Waiting for your answer/);
  expect(await item("Question f")).toHaveTextContent(/Stopped\s*Paused until the limit resets/);
  const answered = await item("Question a");
  expect(answered).toHaveTextContent("Answered");
  expect(answered).toHaveTextContent("It is Tuesday.");
  const review = await item("Question r");
  expect(review).toHaveTextContent("Answered");
  expect(review).not.toHaveTextContent("In your list to look at");
});

test("each line under Based on says where its words stand, and a to-do, question, person or project opens from it (S-2813)", async () => {
  const at = (kind: string, id: string, words: string) => ({ quote: `words of ${id}`, source: "help", record: { kind, id, words, side: null, instead: "a to-do on another side" }, place: null });
  open([
    ask("a", {
      state: "done",
      answer: {
        text: "It is due on Friday.",
        cites: [
          at("action", "ACT-1", "“Order the timber”"),
          at("question", "Q-1", "“Which shed?”"),
          at("person", "PER-1", "Mira Example"),
          at("project", "PRJ-1", "“The garden shed”"),
          { quote: "the guide's words", source: "help", record: null, place: "guide" as const },
          { quote: "a setting's words", source: "help", record: null, place: "settings" as const },
          { quote: "words from somewhere", source: "help", record: null, place: null },
        ],
      },
    }),
  ]);
  const row = await item("Question a");
  const lines = within(row).getAllByRole("listitem").filter((li) => li.closest("[data-cites]"));
  expect(lines.map((li) => li.textContent)).toEqual([
    "“words of ACT-1” From the to-do “Order the timber”",
    "“words of Q-1” From the question “Which shed?”",
    "“words of PER-1” From what is kept about Mira Example",
    "“words of PRJ-1” From the project “The garden shed”",
    "“the guide's words” From the guide, so there is nothing to open.",
    "“a setting's words” From your settings.",
    "“words from somewhere” Where these words stand isn't known.",
  ]);
  expect(within(lines[0]).getByRole("link", { name: "“Order the timber”" })).toHaveAttribute("href", expect.stringContaining("action/ACT-1"));
  expect(within(lines[2]).getByRole("link", { name: "Mira Example" })).toHaveAttribute("href", expect.stringContaining("person/PER-1"));
  expect(lines.slice(4).flatMap((li) => within(li).queryAllByRole("link"))).toEqual([]);
});

test("an answer lists the words it is based on, in quote marks, as text", async () => {
  open([
    ask("a", {
      state: "done",
      answer: {
        text: "Backups run every day.",
        cites: [
          { quote: "Backups run on a schedule", source: "help" },
          { quote: "<b>bold</b> words", source: null },
        ],
      },
    }),
  ]);
  const row = await item("Question a");
  expect(within(row).getByText("Based on")).toBeInTheDocument();
  expect(within(row).getByText("“Backups run on a schedule”")).toBeInTheDocument();
  expect(within(row).getByText("“<b>bold</b> words”")).toBeInTheDocument();
  expect(row.querySelector("b")).toBeNull();
  // The place a quote came from is an internal name and is not shown.
  expect(row).not.toHaveTextContent(/\bhelp\b/);
});

test("a suggested setting shows its label, value and why, and Apply sends the current fingerprint and the version read", async () => {
  const proposal: S["SettingProposalView"] = { id: "sp1", version: 3, key: "demo.thing", value: 8, why: "You asked for more.", status: "open" };
  const { calls, onClose } = open([ask("a", { state: "done", answer: { text: "Try this.", cites: [] }, proposals: [proposal] })], {
    "POST setting-proposals/sp1/apply": () => saved("demo.thing", 5, 8),
  });
  const user = userEvent.setup();
  const row = await item("Question a");
  await waitFor(() => expect(row).toHaveTextContent("Change 'How many things' from 5 to 8?"));
  expect(row).toHaveTextContent("You asked for more.");
  expect(row).toHaveTextContent("Nothing changes until then.");
  expect(within(row).getByRole("button", { name: "Leave it at 5" })).toBeInTheDocument();
  await user.click(await within(row).findByRole("button", { name: "Change it to 8" }));
  await waitFor(() =>
    expect(sent(calls, "POST setting-proposals/sp1/apply")).toEqual({ fingerprint: "fp-1", read_version: 3 }),
  );
  // The read-back with Undo, as after any saved setting.
  expect(await screen.findByText("Saved. How many things changed from 5 to 8")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();
  // The dialog closes, so the Undo can be reached from the keyboard.
  expect(onClose).toHaveBeenCalled();
});

test("a setting with a name on the wording sheet uses it", async () => {
  const proposal: S["SettingProposalView"] = {
    id: "sp1",
    version: 1,
    key: "storage.backups.every_hours",
    value: 6,
    why: "",
    status: "open",
  };
  open([ask("a", { state: "done", answer: { text: "Ok.", cites: [] }, proposals: [proposal] })], {
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
  });
  const row = await item("Question a");
  await waitFor(() => expect(row).toHaveTextContent("Change 'Hours between backups' to 6?"));
});

test("a suggestion that changed since it was read is refused in words", async () => {
  const proposal: S["SettingProposalView"] = { id: "sp1", version: 3, key: "demo.thing", value: 8, why: "", status: "open" };
  const { Refuse } = await import("../test-utils");
  open([ask("a", { state: "done", answer: { text: "Try.", cites: [] }, proposals: [proposal] })], {
    "POST setting-proposals/sp1/apply": () => new Refuse(409, "That suggestion changed since you saw it."),
  });
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Change it to 8" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("That suggestion changed since you saw it.");
});

test("Not now sets the suggestion aside with the version read", async () => {
  const proposal: S["SettingProposalView"] = { id: "sp1", version: 3, key: "demo.thing", value: 8, why: "", status: "open" };
  const { calls } = open([ask("a", { state: "done", answer: { text: "Try.", cites: [] }, proposals: [proposal] })], {
    "POST setting-proposals/sp1/dismiss": () => ({ id: "sp1" }),
  });
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: /^Leave it at/ }));
  await waitFor(() => expect(sent(calls, "POST setting-proposals/sp1/dismiss")).toEqual({ read_version: 3 }));
  expect(await screen.findByText("Left as it is.")).toBeInTheDocument();
});

test("a suggestion already dealt with says so and offers nothing", async () => {
  const proposal: S["SettingProposalView"] = { id: "sp1", version: 4, key: "demo.thing", value: 8, why: "", status: "applied" };
  open([ask("a", { state: "done", answer: { text: "Done.", cites: [] }, proposals: [proposal] })]);
  const row = await item("Question a");
  expect(row).toHaveTextContent("Changed");
  expect(within(row).queryByRole("button", { name: /^Change it to/ })).toBeNull();
});

test("Copy puts the draft report on the clipboard; Mark sent then records it", async () => {
  const report: S["ReportView"] = { id: "rp1", version: 2, title: "A missing button", text: "It would help to have one.", status: "draft" };
  const { calls } = open([ask("a", { state: "done", answer: { text: "Not yet.", cites: [] }, reports: [report] })], {
    "POST reports/rp1/sent": () => ({ id: "rp1" }),
  });
  const user = userEvent.setup();
  const row = await item("Question a");
  expect(row).toHaveTextContent("A missing button");
  expect(row).toHaveTextContent("It would help to have one.");
  await user.click(within(row).getByRole("button", { name: "Copy: A missing button" }));
  expect(await navigator.clipboard.readText()).toBe("A missing button\n\nIt would help to have one.");
  expect(await screen.findByText("Copied. Send it, then mark it sent.")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST reports/rp1/sent")).toBe(false);
  await user.click(within(row).getByRole("button", { name: "Mark sent: A missing button" }));
  await waitFor(() => expect(sent(calls, "POST reports/rp1/sent")).toEqual({ read_version: 2 }));
  expect(await screen.findByText("Marked as sent.")).toBeInTheDocument();
});

const draft = (extra: Partial<S["ReportView"]> = {}): S["ReportView"] => ({
  id: "rp1",
  version: 2,
  title: "A missing button",
  text: "It would help\nto have one.",
  status: "draft",
  ...extra,
});
const withReport = (report: S["ReportView"], feedbackTo: string | null | undefined, extra: Record<string, (b: unknown) => unknown> = {}) =>
  open([ask("a", { state: "done", answer: { text: "Not yet.", cites: [] }, reports: [report] })], extra, undefined, feedbackTo);

test("with an address a report has a mail link with its title and text encoded, beside Copy", async () => {
  withReport(draft(), "feedback@example.com");
  const row = await item("Question a");
  const link = within(row).getByRole("link", { name: "Open in your email app: A missing button" });
  expect(link).toHaveAttribute(
    "href",
    `mailto:feedback@example.com?subject=${encodeURIComponent("A missing button")}&body=${encodeURIComponent("It would help\r\nto have one.")}`,
  );
  expect(link).toHaveAttribute("data-variant", "primary");
  expect(within(row).getByRole("button", { name: "Copy: A missing button" })).not.toHaveAttribute("data-variant", "primary");
  expect(within(row).getByRole("button", { name: "Mark sent: A missing button" })).not.toHaveAttribute("data-variant", "primary");
});

test("without an address a report still has the mail link, which opens a blank To line, and it is the main action", async () => {
  withReport(draft(), null);
  const row = await item("Question a");
  const link = within(row).getByRole("link", { name: "Open in your email app: A missing button" });
  expect(link).toHaveAttribute(
    "href",
    `mailto:?subject=${encodeURIComponent("A missing button")}&body=${encodeURIComponent("It would help\r\nto have one.")}`,
  );
  expect(link).toHaveAttribute("data-variant", "primary");
  expect(within(row).getByRole("button", { name: "Copy: A missing button" })).toHaveAttribute("data-variant", "quiet");
});

test("a report too long for a mail link has none, and says to copy it", async () => {
  withReport(draft({ text: "word ".repeat(600) }), "feedback@example.com");
  const row = await item("Question a");
  expect(within(row).queryByRole("link", { name: /Open in your mail/ })).toBeNull();
  expect(within(row).getByText(/too long for a mail link/)).toBeInTheDocument();
  expect(within(row).getByRole("button", { name: "Copy: A missing button" })).toHaveAttribute("data-variant", "primary");
});

test("opening the report in the mail program makes Mark sent the main action, and Mark sent records it", async () => {
  const { calls } = withReport(draft(), "feedback@example.com", { "POST reports/rp1/sent": () => ({ id: "rp1" }) });
  const user = userEvent.setup();
  const row = await item("Question a");
  const link = within(row).getByRole("link", { name: "Open in your email app: A missing button" });
  // The browser would follow the link; the test only checks what the page does about the click.
  link.addEventListener("click", (e) => e.preventDefault());
  await user.click(link);
  expect(within(row).getByRole("button", { name: "Mark sent: A missing button" })).toHaveAttribute("data-variant", "primary");
  expect(within(row).getByRole("link", { name: "Open in your email app: A missing button" })).not.toHaveAttribute("data-variant", "primary");
  expect(calls.some((c) => c.route === "POST reports/rp1/sent")).toBe(false);
  await user.click(within(row).getByRole("button", { name: "Mark sent: A missing button" }));
  await waitFor(() => expect(sent(calls, "POST reports/rp1/sent")).toEqual({ read_version: 2 }));
});

test("copying a report with a mail link also makes Mark sent the main action", async () => {
  withReport(draft(), "feedback@example.com");
  const user = userEvent.setup();
  const row = await item("Question a");
  await user.click(within(row).getByRole("button", { name: "Copy: A missing button" }));
  expect(await navigator.clipboard.readText()).toBe("A missing button\n\nIt would help\nto have one.");
  expect(within(row).getByRole("button", { name: "Mark sent: A missing button" })).toHaveAttribute("data-variant", "primary");
  expect(within(row).getByRole("link", { name: "Open in your email app: A missing button" })).toBeInTheDocument();
});

test("when copying is blocked the report is not marked sent", async () => {
  const report: S["ReportView"] = { id: "rp1", version: 2, title: "T", text: "Body", status: "draft" };
  const { calls } = open([ask("a", { state: "done", answer: { text: "No.", cites: [] }, reports: [report] })]);
  const user = userEvent.setup();
  vi.spyOn(navigator.clipboard, "writeText").mockRejectedValueOnce(new Error("blocked"));
  await user.click(await screen.findByRole("button", { name: "Copy: T" }));
  expect(await screen.findByText(/Copying was blocked/)).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST reports/rp1/sent")).toBe(false);
});

test("Set aside dismisses the report with the version read", async () => {
  const report: S["ReportView"] = { id: "rp1", version: 2, title: "T", text: "Body", status: "draft" };
  const { calls } = open([ask("a", { state: "done", answer: { text: "No.", cites: [] }, reports: [report] })], {
    "POST reports/rp1/dismiss": () => ({ id: "rp1" }),
  });
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Set aside: T" }));
  await waitFor(() => expect(sent(calls, "POST reports/rp1/dismiss")).toEqual({ read_version: 2 }));
});

test("a report already sent has no buttons", async () => {
  const report: S["ReportView"] = { id: "rp1", version: 2, title: "T", text: "Body", status: "sent" };
  open([ask("a", { state: "done", answer: { text: "No.", cites: [] }, reports: [report] })]);
  const row = await item("Question a");
  expect(row).toHaveTextContent("Sent");
  expect(within(row).queryByRole("button", { name: /^Copy/ })).toBeNull();
});

test("Close and Escape both close the dialog", async () => {
  const { onClose } = open([]);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Close" }));
  expect(onClose).toHaveBeenCalledTimes(1);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(2));
});

test("Ask offers to set up kinds of items of your own, listing the starting templates only once it is opened, and applies one", async () => {
  const user = userEvent.setup();
  const calls = open([], {
    "GET templates": () => [
      { id: "tpl-a", name: "Client requests", description: "Requests with steps.", set_up: false, adds: [] },
      { id: "tpl-b", name: "Trip", description: "Places and plans.", set_up: true, adds: [] },
    ],
    "POST templates/apply": () => ({ plugins: ["kit"], needs_restart: true }),
  }).calls;
  const offer = await screen.findByRole("button", { name: "Keep track of something of your own" });
  expect(offer).toHaveAttribute("aria-expanded", "false");
  // The link carries its context as a tooltip, not as a second paragraph.
  expect(offer).toHaveAttribute("title", expect.stringMatching(/start a list of your own/));
  expect(screen.queryByText(/Ask answers from what is saved here/)).toBeNull();
  expect(calls.some((c) => c.route === "GET templates")).toBe(false);
  expect(screen.queryByText("Client requests")).toBeNull();
  await user.click(offer);
  expect(offer).toHaveAttribute("aria-expanded", "true");
  expect(await screen.findByText("Client requests")).toBeInTheDocument();
  expect(screen.getByText("Already set up")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Use Client requests" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST templates/apply")?.body).toEqual({ id: "tpl-a" }));
  expect(await screen.findByText("Applied Client requests.")).toBeInTheDocument();
});

test("an answer offers Correct it, and the correction is sent with the person's words", async () => {
  const user = userEvent.setup();
  const answered = ask("Q-9", { state: "done", answer: { text: "It is in Settings.", cites: [] } });
  const { calls } = open([answered], { "POST asks/Q-9/correction": () => ({ id: "SIG-1" }) });
  const row = await item("Question Q-9");
  // It stands with the answer's other buttons, never alone under them (S-3236).
  const buttons = within(within(row).getByRole("group", { name: "Did this answer help?" }));
  expect(buttons.getAllByRole("button").map((b) => b.textContent)).toEqual(["Helpful", "Not helpful", "Correct it"]);
  await user.click(buttons.getByRole("button", { name: "Correct it" }));
  await waitFor(() => expect(within(row).getByLabelText("What was wrong in this answer?")).toHaveFocus());
  await user.type(within(row).getByLabelText("What was wrong in this answer?"), "It is under Connections");
  await user.click(within(row).getByRole("button", { name: "Send correction" }));
  await waitFor(() => expect(sent(calls, "POST asks/Q-9/correction")).toEqual({ note: "It is under Connections" }));
});

test("an answer offers Helpful and Not helpful: one click records it, the standing one is pressed, and Undo takes it back", async () => {
  const user = userEvent.setup();
  const answered = ask("Q-8", { state: "done", answer: { text: "It is in Settings.", cites: [] } });
  const { calls } = open([answered], {
    "POST asks/Q-8/verdict": () => ({ id: "SIG-4" }),
    "POST asks/verdict/SIG-4/undo": () => ({ ok: "SIG-4" }),
  });
  const row = await item("Question Q-8");
  const helpful = within(row).getByRole("button", { name: "Helpful" });
  expect(helpful).toHaveAttribute("aria-pressed", "false");
  await user.click(helpful);
  await waitFor(() => expect(sent(calls, "POST asks/Q-8/verdict")).toEqual({ helpful: true }));
  expect(await screen.findByText("Thanks. Marked helpful.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST asks/verdict/SIG-4/undo")).toBe(true));
});

test("a standing verdict shows pressed, and the other button replaces it", async () => {
  const user = userEvent.setup();
  const answered = ask("Q-7", { state: "done", answer: { text: "It is in Settings.", cites: [] }, verdict: "helpful", verdict_signal: "SIG-1" });
  const { calls } = open([answered], { "POST asks/Q-7/verdict": () => ({ id: "SIG-2" }) });
  const row = await item("Question Q-7");
  expect(within(row).getByRole("button", { name: "Helpful" })).toHaveAttribute("aria-pressed", "true");
  await user.click(within(row).getByRole("button", { name: "Helpful" }));
  expect(calls.some((c) => c.route === "POST asks/Q-7/verdict")).toBe(false);
  await user.click(within(row).getByRole("button", { name: "Not helpful" }));
  await waitFor(() => expect(sent(calls, "POST asks/Q-7/verdict")).toEqual({ helpful: false }));
});

test("the link to a list of your own has a sentence saying what it is for", async () => {
  fakeApi({ "GET asks": () => [] });
  renderApp(<Ask onClose={() => undefined} />);
  const link = await screen.findByRole("button", { name: "Keep track of something of your own" });
  expect(link).toHaveAttribute("title", expect.stringMatching(/start a list of your own/));
});

test("asking while Today waits for Start says it waits for Start, with a way to Today", async () => {
  const firstGo = { key: "first_go", group: "decide", kind: "first_go", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
  open([], { "POST ask": () => ({ id: "r1" }), "GET today/queue": () => [firstGo] });
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Your question"), "What is due?");
  await user.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByText(/waits until you choose Start/)).toBeInTheDocument();
  expect(screen.queryByText(/is on it/)).toBeNull();
  expect(screen.getByRole("button", { name: "Go to Today" })).toBeInTheDocument();
});

test("asking with only the practice assistant never says an account answers: the line and the toast say it waits for an AI account, with a way to add one (S-1680)", async () => {
  const firstGo = { key: "first_go", group: "decide", kind: "first_go", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
  open([], { "POST ask": () => ({ id: "r1" }), "GET today/queue": () => [firstGo], "GET status": () => statusFixture({}, { ai: { state: "stand_in", detail: null } }) });
  const user = userEvent.setup();
  expect(await screen.findByText("No AI account is set up yet, so this waits until you add one.")).toBeInTheDocument();
  expect(screen.queryByText(/Answered by|main/)).toBeNull();
  await user.type(screen.getByLabelText("Your question"), "What is due?");
  await user.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByText("Asked. It waits until you add an AI account.")).toBeInTheDocument();
  expect(screen.queryByText(/Start on Today|choose Start|is on it/)).toBeNull();
  await user.click(screen.getByRole("button", { name: "Add an AI account" }));
  expect(window.location.hash).toBe("#settings/ai");
});

test("the toast that says the assistant is on it goes once the answer to that question is on the screen (X26)", async () => {
  const user = userEvent.setup();
  let answered = false;
  const calls = fakeApi({
    "GET asks": () => (answered ? [ask("r1", { state: "done", answer: { text: "It is due Friday.", cites: [] } })] : []),
    "POST ask": () => ({ id: "r1" }),
    "GET today/queue": () => [],
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "POST asks/r1/read": () => ({ id: "r1" }),
  });
  const { client } = renderApp(<Ask onClose={() => undefined} />);
  await user.type(screen.getByLabelText("Your question"), "What is due?");
  await user.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByText(/is on it/)).toBeInTheDocument();
  // The answer arrives as the live stream brings it.
  answered = true;
  await client.invalidateQueries({ queryKey: ["asks"] });
  await waitFor(() => expect(screen.queryByText(/is on it/)).toBeNull());
  expect(screen.getByText("It is due Friday.")).toBeInTheDocument();
  // And Today holds no line to read the answer that is on the screen (X25).
  await waitFor(() => expect(calls.some((c) => c.route === "POST asks/r1/read")).toBe(true));
});

describe("the side the person picked", () => {
  const DAY = "PRJ-day";
  const business = {
    "GET setup/business": () => ({
      business: true,
      name: "Example Works",
      personal: "PRJ-personal",
      sides: [
        { project: "PRJ-shop", kind: "business", name: "Example Works" },
        { project: DAY, kind: "job", name: "Example Studio" },
      ],
    }),
  };
  afterEach(() => setSideChoice("all"));

  test("a question asked under a side's tab names that side, so the answer draws only on its items", async () => {
    setSideChoice(DAY);
    const { calls } = open([], { ...business, "POST ask": () => ({ id: "r1" }) });
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Your question"), "What is open?");
    await waitFor(() => expect(screen.getByRole("button", { name: "Ask" })).toBeEnabled());
    await waitFor(() => expect(calls.some((c) => c.route === "GET setup/business")).toBe(true));
    await user.click(screen.getByRole("button", { name: "Ask" }));
    await waitFor(() => expect(sent(calls, "POST ask")).toEqual({ question: "What is open?", side: DAY }));
  });

  test("a question asked under All names no side", async () => {
    setSideChoice("all");
    const { calls } = open([], { ...business, "POST ask": () => ({ id: "r1" }) });
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Your question"), "What is open?");
    await user.click(screen.getByRole("button", { name: "Ask" }));
    await waitFor(() => expect(sent(calls, "POST ask")).toEqual({ question: "What is open?" }));
  });
});

test("an answer's quoted line opens the saved input at its quote, read-only, and Close puts the cursor back on that line", async () => {
  const user = userEvent.setup();
  const text = "The venue is booked for the second Thursday. Please confirm the headcount by Friday.";
  const quote = "confirm the headcount by Friday";
  open(
    [
      ask("a", {
        state: "done",
        answer: {
          text: "It is booked.",
          cites: [
            { quote, source: "SRC-4" },
            { quote: "Backups run on a schedule", source: "help", place: "guide" },
            { quote: "what you wrote in your note", source: "note" },
          ],
        },
      }),
    ],
    {
      "GET sources/SRC-4": () => ({ id: "SRC-4", title: "Venue booking", kind: "pasted", trust: "untrusted", received_at: "2026-10-09T14:00:00Z", url: null, text }),
    },
  );
  const row = await item("Question a");
  // Only a line resting on a saved input is a control; the guide's and the person's own note say there is nothing to open.
  expect(within(row).getAllByRole("button", { name: /^“/ })).toHaveLength(1);
  expect(within(row).getByText("“Backups run on a schedule”").closest("button")).toBeNull();
  expect(within(row).getAllByText(/nothing to open/)).toHaveLength(2);
  const line = within(row).getByRole("button", { name: `“${quote}”` });
  await user.click(line);
  const dialog = await screen.findByRole("dialog", { name: "Where it came from" });
  expect(await within(dialog).findByText(/Quoted at line 1 of 1/)).toBeInTheDocument();
  expect(dialog.querySelector("mark")).toHaveTextContent(quote);
  expect(dialog.querySelector("textarea, input")).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Where it came from" })).toBeNull());
  await waitFor(() => expect(line).toHaveFocus());
});

const SITE = "https://" + "example.com";

const pointedGap = (extra: Partial<S["PointedUnread"]> = {}): S["PointedUnread"] => ({
  words: `${SITE}/pages/never-saved`,
  reason: "unreadable",
  limit: null,
  choices: [],
  ...extra,
});

test("an answer that could not read a part names it and Paste it opens Hand in on the same side", async () => {
  const heard: PasteIt[] = [];
  const stop = onPasteIt((request) => heard.push(request));
  open([
    ask("p", {
      state: "done",
      answer: { text: "I could not judge that page.", cites: [] },
      pointed: { read: [], unread: [pointedGap()], side: "PRJ-21", project: null },
    }),
  ]);
  const row = await item("Question p");
  expect(within(row).getByText(`“${SITE}/pages/never-saved”`)).toBeInTheDocument();
  expect(within(row).getByText("couldn't be read here")).toBeInTheDocument();
  await userEvent.setup().click(within(row).getByRole("button", { name: /Paste it/ }));
  expect(heard).toEqual([{ project: "PRJ-21", words: `${SITE}/pages/never-saved` }]);
  stop();
});

test("two files with the same name are offered as a choice beside Paste it, and picking one asks again with that file", async () => {
  const asks: AskItem[] = [
    ask("f", {
      question: "What does report.docx say?",
      pointed: {
        read: [],
        side: "PRJ-21",
        project: null,
        unread: [
          pointedGap({
            words: "report.docx",
            reason: "ambiguous",
            choices: [
              { file: "FILE-1", source: "SRC-1", name: "report.docx", sender: "Sender A", received: "2026-10-01" },
              { file: "FILE-2", source: "SRC-2", name: "report.docx", sender: "Sender B", received: "2026-10-05" },
            ],
          }),
        ],
      },
    }),
  ];
  const { calls } = open(asks, { "POST ask": () => ({ id: "f2" }) });
  const row = await item("What does report.docx say?");
  expect(within(row).getByText("more than one file has this name")).toBeInTheDocument();
  expect(within(row).getByText("From Sender A, received Thu, Oct 1")).toBeInTheDocument();
  expect(within(row).getByRole("button", { name: /Paste it/ })).toBeInTheDocument();
  await userEvent.setup().click(within(row).getByRole("button", { name: /Use this one: From Sender B/ }));
  await waitFor(() =>
    expect(sent(calls, "POST ask")).toEqual({
      question: "What does report.docx say?",
      side: "PRJ-21",
      again: "f",
      picked: [{ words: "report.docx", file: "FILE-2" }],
    }),
  );
});

test("a part that was read opens in the reader and one past the limit says the limit", async () => {
  open([
    ask("r", {
      pointed: {
        read: [{ source: "SRC-7", title: "A saved page", name: null }],
        unread: [pointedGap({ words: `${SITE}/p/9`, reason: "limit", limit: 3 })],
        side: null,
        project: null,
      },
    }),
  ]);
  const row = await item("Question r");
  expect(within(row).getByRole("button", { name: "A saved page" })).toBeInTheDocument();
  expect(within(row).getByText("more than the limit of 3 parts")).toBeInTheDocument();
});

// ---- before submit, where Ask came from, a question back ----

const disclosure = (over: Partial<S["DisclosureView"]> = {}): S["DisclosureView"] => ({
  kind: "ask",
  side: null,
  side_name: null,
  spans_every_side: false,
  record: null,
  account: "main",
  data_path: "remote",
  price_state: "priced",
  confirm_above_usd: 0.5,
  go_needed: false,
  level: "internal",
  blocked_accounts: [],
  history_results: 0,
  parts: 0,
  ...over,
});

const sidesRoutes = {
  "GET setup/business": () => ({
    business: true,
    name: "Example Works",
    personal: "PRJ-personal",
    sides: [{ project: "PRJ-shop", kind: "business", name: "Example Works" }],
  }),
};

test("the line before Ask names the side, the account, where its data goes and the limit", async () => {
  const calls = fakeApi({
    "GET asks": () => [],
    "GET disclosure": () => disclosure({ side: "PRJ-shop", side_name: "Example Works" }),
    "GET ai/accounts": () => [{ name: "main", label: "Work account", kind: null, adapter: "stub" }],
    "GET ai/endpoints": () => [],
  });
  renderApp(<Ask onClose={() => undefined} />);
  const line = await screen.findByRole("region", { name: "Before you send" });
  expect(within(line).getByText("Example Works")).toBeInTheDocument();
  expect(await within(line).findByText("Work account: goes to another computer")).toBeInTheDocument();
  expect(within(line).getByText("Priced per use.")).toBeInTheDocument();
  expect(within(line).getByText("You are asked first above $0.50.")).toBeInTheDocument();
  // Only the line was read: nothing was asked.
  expect(calls.some((c) => c.route === "POST ask")).toBe(false);
});

test("a flat plan's line before Ask says the spending limits do not apply, never that the person is asked above an amount", async () => {
  fakeApi({
    "GET asks": () => [],
    "GET disclosure": () => disclosure({ price_state: "flat", confirm_above_usd: 0.1 }),
  });
  renderApp(<Ask onClose={() => undefined} />);
  const line = await screen.findByRole("region", { name: "Before you send" });
  expect(within(line).getByText("A flat plan: no charge per use.")).toBeInTheDocument();
  expect(within(line).getByText(/count only money charged, which this is not/)).toBeInTheDocument();
  expect(within(line).queryByText(/asked first above/)).toBeNull();
});

test("a price or a data path that is not known is said as not known, and an ask with no account says so", async () => {
  fakeApi({
    "GET asks": () => [],
    "GET disclosure": () => disclosure({ data_path: "unknown", price_state: "unknown", go_needed: true }),
  });
  const first = renderApp(<Ask onClose={() => undefined} />);
  const line = await screen.findByRole("region", { name: "Before you send" });
  expect(within(line).getByText(/where it goes is not known/)).toBeInTheDocument();
  expect(within(line).getByText("Not known.")).toBeInTheDocument();
  expect(within(line).getByText("Each run waits for your go.")).toBeInTheDocument();
  first.unmount();
  fakeApi({
    "GET asks": () => [],
    "GET disclosure": () => disclosure({ account: null, data_path: null, price_state: null, spans_every_side: true }),
  });
  renderApp(<Ask onClose={() => undefined} />);
  const none = await screen.findByRole("region", { name: "Before you send" });
  expect(within(none).getByText("Every side")).toBeInTheDocument();
  expect(within(none).getByText("No AI account is set up for this yet.")).toBeInTheDocument();
});

test("an account that may not see the material is named as kept from it, never as no account set up (S-1136)", async () => {
  fakeApi({
    "GET asks": () => [],
    "GET disclosure": () => disclosure({ account: null, data_path: null, price_state: null, level: "restricted", blocked_accounts: ["main"] }),
  });
  renderApp(<Ask onClose={() => undefined} />);
  const line = await screen.findByRole("region", { name: "Before you send" });
  expect(within(line).getByText(/isn't allowed to see private material yet/)).toBeInTheDocument();
  expect(within(line).queryByText("No AI account is set up for this yet.")).toBeNull();
});

test("a form that stops for a level says why the material is at that level, in the level's one word (S-1196)", async () => {
  fakeApi({
    "GET asks": () => [],
    "GET disclosure": () =>
      disclosure({ account: null, data_path: null, price_state: null, level: "restricted", blocked_accounts: ["main"], level_because: "side", level_side_name: "Personal" }),
  });
  renderApp(<Ask onClose={() => undefined} />);
  const line = await screen.findByRole("region", { name: "Before you send" });
  expect(within(line).getByText(/isn't allowed to see private material yet\..*It counts as private because it is on the Personal side\./)).toBeInTheDocument();
  expect(line).not.toHaveTextContent("confidential");
});

test("Ask opened from a project names the project and side and Return restores it", async () => {
  const user = userEvent.setup();
  setSideChoice("PRJ-shop");
  const calls = fakeApi({
    "GET asks": () => [],
    "GET disclosure": () => disclosure(),
    "GET record-pages/PRJ-9": () => ({ kind: "project", id: "PRJ-9", name: "Move to the new office" }),
    "POST ask": () => ({ id: "r1" }),
    ...sidesRoutes,
  });
  const onClose = vi.fn();
  const onOpenRecord = vi.fn();
  renderApp(<Ask onClose={onClose} from={{ kind: "project", id: "PRJ-9" }} onOpenRecord={onOpenRecord} />);
  expect(await screen.findByText("Opened from Move to the new office")).toBeInTheDocument();
  // The side it covers is shown, and the person can change it for this question alone.
  expect(await screen.findByRole("combobox", { name: "Side" })).toHaveTextContent("Example Works");
  await user.type(screen.getByLabelText("Your question"), "What is left?");
  await user.click(screen.getByRole("button", { name: "Ask" }));
  await waitFor(() =>
    expect(sent(calls, "POST ask")).toEqual({ question: "What is left?", side: "PRJ-shop", opened_from: { kind: "project", id: "PRJ-9" } }),
  );
  await user.click(screen.getByRole("button", { name: "Return to Move to the new office" }));
  expect(onClose).toHaveBeenCalled();
  expect(onOpenRecord).toHaveBeenCalledWith("project", "PRJ-9");
  setSideChoice("all");
});

test("an answer that asks back offers Continue in a conversation, which opens the thread with the question and asks nothing", async () => {
  const user = userEvent.setup();
  const asked = ask("a", { state: "done", answer: { text: "Part of it.", cites: [], asks: "Which printer?" } });
  let rows: AskItem[] = [asked];
  const calls = fakeApi({
    "GET asks": () => rows,
    "POST asks/a/continue": () => {
      rows = [{ ...asked, thread: "a", follow_ups: [] }];
      return { about: null, thread: "a" };
    },
    "POST ask": () => ({ id: "r2" }),
  });
  renderApp(<Ask onClose={() => undefined} />);
  const row = await item("Question a");
  // What it asks is shown apart from the answer, and nothing is offered on an answer that asks nothing.
  expect(within(row).getByText("Part of it.")).toBeInTheDocument();
  expect(within(row).getByText("Which printer?").closest("[data-ask-back]")).not.toBeNull();
  await user.click(within(row).getByRole("button", { name: "Continue in a conversation" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST asks/a/continue")).toBe(true));
  // Continuing sent nothing; the thread is one row with a box for the reply, which is the next message of the same thread.
  expect(calls.some((c) => c.route === "POST ask")).toBe(false);
  const thread = await item("Question a");
  expect(within(thread).queryByRole("button", { name: "Continue in a conversation" })).toBeNull();
  await user.type(within(thread).getByLabelText("Your reply"), "The one upstairs.");
  await user.click(within(thread).getByRole("button", { name: "Reply" }));
  await waitFor(() => expect(sent(calls, "POST ask")).toEqual({ question: "The one upstairs.", thread: "a" }));
});

test("continuing an ask opened from a record opens that record's conversation and closes Ask", async () => {
  const user = userEvent.setup();
  const asked = ask("b", { state: "done", opened_from: { kind: "project", id: "PRJ-9" }, answer: { text: "Part.", cites: [], asks: "Which one?" } });
  fakeApi({ "GET asks": () => [asked], "POST asks/b/continue": () => ({ about: { kind: "project", id: "PRJ-9" }, thread: null }) });
  const onClose = vi.fn();
  const onOpenRecord = vi.fn();
  renderApp(<Ask onClose={onClose} onOpenRecord={onOpenRecord} />);
  await user.click(within(await item("Question b")).getByRole("button", { name: "Continue in a conversation" }));
  await waitFor(() => expect(onOpenRecord).toHaveBeenCalledWith("project", "PRJ-9"));
  expect(onClose).toHaveBeenCalled();
});

test("an answer that asks nothing offers no Continue", async () => {
  open([ask("c", { state: "done", answer: { text: "Done.", cites: [] } })]);
  const row = await item("Question c");
  expect(within(row).queryByRole("button", { name: "Continue in a conversation" })).toBeNull();
  expect(row.querySelector("[data-ask-back]")).toBeNull();
});

test("the line before Ask names the saved parts its question points at so far", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET asks": () => [],
    // The server counts the parts the typed words point at, by the rule that reads them when the work runs.
    "GET disclosure": (_body, query) => disclosure({ parts: query?.get("words")?.includes(`${SITE}/p/1`) ? 1 : 0 }),
  });
  renderApp(<Ask onClose={() => undefined} />);
  const line = await screen.findByRole("region", { name: "Before you send" });
  expect(within(line).getByText("Your question")).toBeInTheDocument();
  await user.type(screen.getByLabelText("Your question"), `What does ${SITE}/p/1 say?`);
  expect(await within(line).findByText("Your question and 1 saved part it names")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST ask")).toBe(false);
});

test("a reply in a thread kept in Ask shows the line too, for the side the thread was started on", async () => {
  const user = userEvent.setup();
  const asked = ask("t", { state: "done", thread: "t", follow_ups: [], side: "PRJ-shop", answer: { text: "Part.", cites: [], asks: "Which printer?" } });
  const calls = fakeApi({
    "GET asks": () => [asked],
    "GET disclosure": (_body, query) => disclosure({ side: query?.get("side") ?? null, side_name: "Example Works" }),
    ...sidesRoutes,
  });
  renderApp(<Ask onClose={() => undefined} />);
  const row = await item("Question t");
  const line = await within(row).findByRole("region", { name: "Before you send" });
  expect(within(line).getByText("Example Works")).toBeInTheDocument();
  await user.type(within(row).getByLabelText("Your reply"), "The one upstairs.");
  await waitFor(() => expect(calls.some((c) => c.route.startsWith("GET disclosure") && c.route.includes("side=PRJ-shop") && c.route.includes("words="))).toBe(true));
  expect(calls.some((c) => c.route === "POST ask")).toBe(false);
});

test("Ask sends nothing while the line before it is still being worked out, or when it could not be shown (S-1072)", async () => {
  const user = userEvent.setup();
  let show: (view: S["DisclosureView"]) => void = () => {};
  const calls = fakeApi({
    "GET asks": () => [],
    "GET disclosure": () => new Promise<S["DisclosureView"]>((resolve) => (show = resolve)),
    "POST ask": () => ({ id: "r1" }),
  });
  renderApp(<Ask onClose={() => undefined} />);
  const box = await screen.findByLabelText("Your question");
  await user.type(box, "What is due?");
  const go = screen.getByRole("button", { name: "Ask" });
  expect(go).toBeDisabled();
  await user.click(go);
  await user.type(box, "{Enter}");
  expect(calls.filter((c) => c.route === "POST ask")).toHaveLength(0);
  await act(async () => show(disclosure()));
  await waitFor(() => expect(screen.getByRole("button", { name: "Ask" })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: "Ask" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST ask")).toHaveLength(1));
});

// S-1325: one plain line under the box (who answers and what it costs); the four rows are behind "What is sent".
test("the line before Ask is one plain line, and Covers, Sends, Answered by and Cost are behind What is sent", async () => {
  fakeApi({
    "GET asks": () => [],
    "GET disclosure": () => disclosure({ price_state: "flat", confirm_above_usd: 0.1 }),
  });
  renderApp(<Ask onClose={() => undefined} />);
  const line = await screen.findByRole("region", { name: "Before you send" });
  expect(within(line).getByText(/^Answered by .*\. No extra charge\.$/)).toBeInTheDocument();
  const details = line.querySelector("details") as HTMLDetailsElement;
  expect(details.open).toBe(false);
  expect(within(details).getByText("What is sent")).toBeInTheDocument();
  expect(within(details).getByText("Covers")).toBeInTheDocument();
  // A priced account says the amount it asks above, not "flat".
  expect(within(line).queryByText(/Priced per use; you are asked first above/)).toBeNull();
});

test("a priced account's line says the amount it asks above", async () => {
  fakeApi({
    "GET asks": () => [],
    "GET disclosure": () => disclosure({ price_state: "priced", confirm_above_usd: 0.5 }),
  });
  renderApp(<Ask onClose={() => undefined} />);
  const line = await screen.findByRole("region", { name: "Before you send" });
  expect(within(line).getByText(/Priced per use; you are asked first above \$0\.50\.$/)).toBeInTheDocument();
});

// S-1321: no AI account says so, with the button, and the question is not taken.
test("with no AI account Ask says so with an Add an AI account button, and does not take the question", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET asks": () => [],
    "GET disclosure": () => disclosure({ account: null, data_path: null, price_state: null }),
  });
  renderApp(<Ask onClose={() => undefined} />);
  expect(await screen.findByText("An answer needs an AI account, and none is set up yet.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Add an AI account" })).toBeInTheDocument();
  await user.type(screen.getByLabelText("Your question"), "What is due?");
  expect(screen.getByRole("button", { name: "Ask" })).toBeDisabled();
  await user.keyboard("{Enter}");
  expect(calls.some((c) => c.route === "POST ask")).toBe(false);
});

test("an account that may not see the material is not called missing: no Add an AI account button", async () => {
  fakeApi({
    "GET asks": () => [],
    "GET disclosure": () => disclosure({ account: null, data_path: null, price_state: null, level: "restricted", blocked_accounts: ["main"] }),
  });
  renderApp(<Ask onClose={() => undefined} />);
  await screen.findByRole("region", { name: "Before you send" });
  expect(screen.queryByRole("button", { name: "Add an AI account" })).toBeNull();
});

test("an answer in Ask names the change that still waits under it, in a first answer and in a later one of its thread", async () => {
  const held = { index: 0, op: "action.close", status: "held", reason: null, group: "g", title: "Close 'Book the hall'", meta: { owners: [] } } as unknown as S["OpView"];
  const answer = { text: "Closed it.", cites: [] };
  open([ask("REQ-1", { state: "done", waiting: null, answer, ops: [held], thread: "REQ-1", follow_ups: [ask("REQ-2", { state: "done", waiting: null, answer, ops: [{ ...held, title: "Add the rule: halls are booked by phone" }] })] })]);
  await screen.findAllByText("Closed it.");
  expect([...document.querySelectorAll("[data-still-waiting]")].map((x) => x.textContent)).toEqual([
    "Not done yet, waiting for your answer: Close 'Book the hall'.",
    "Not done yet, waiting for your answer: Add the rule: halls are booked by phone.",
  ]);
});

test("a question that ended with nothing to read says so and why, and asks again with one press (S-3185)", async () => {
  const user = userEvent.setup();
  const { calls } = open(
    [ask("ASK-1", { question: "How is my book?", state: "review", unanswered: "not_backed" }), ask("ASK-2", { question: "And the cover?", state: "review", unanswered: "nothing" }), ask("ASK-4", { question: "And the blurb?", state: "done", unanswered: "taken_back" })],
    { "POST ask": () => ({ id: "ASK-3" }) },
  );
  const row = await item("How is my book?");
  expect(within(row).getByText("No answer")).toBeInTheDocument();
  expect(within(row).queryByText("Ready to review")).toBeNull();
  expect(within(row).getByText("Helper wrote an answer, but the words it quoted aren't in anything you have saved, so it isn't shown.")).toBeInTheDocument();
  expect(within(await item("And the cover?")).getByText("Helper finished without writing an answer.")).toBeInTheDocument();
  expect(within(await item("And the blurb?")).getByText("You undid what Helper did for this question, and its answer went with it.")).toBeInTheDocument();
  await user.click(within(row).getByRole("button", { name: "Ask again" }));
  await waitFor(() => expect(sent(calls, "POST ask")).toMatchObject({ question: "How is my book?" }));
});

test("an answer with a quote that couldn't be matched is shown, and says part of it couldn't be (S-3194)", async () => {
  open([
    ask("ASK-1", { question: "How is my book?", state: "done", waiting: null, answer: { text: "It was lost on the way.", cites: [], part_unbacked: true } }),
    ask("ASK-2", { question: "And the cover?", state: "done", waiting: null, answer: { text: "It is ready.", cites: [] } }),
  ]);
  const line = "Part of this couldn't be matched to anything you have here. Check it before you rely on it.";
  const row = await item("How is my book?");
  expect(within(row).getByText("It was lost on the way.")).toBeInTheDocument();
  expect(within(row).getByText(line)).toBeInTheDocument();
  expect(within(await item("And the cover?")).queryByText(line)).toBeNull();
});

test("a question asked again stands once, with one way to ask again, and what came of the earlier tries folded in it (S-3205)", async () => {
  const user = userEvent.setup();
  const { calls } = open(
    [
      ask("ASK-3", {
        question: "How is my book?",
        state: "review",
        unanswered: "nothing",
        earlier_tries: [
          ask("ASK-2", { question: "How is my book?", state: "review", unanswered: "not_backed" }),
          ask("ASK-1", { question: "How is my book?", state: "review", answer: { text: "It waits for the cover art.", cites: [] } }),
        ],
      }),
    ],
    { "POST ask": () => ({ id: "ASK-4" }) },
  );
  const row = await item("How is my book?");
  expect(screen.getAllByText("How is my book?")).toHaveLength(1);
  expect(within(row).queryByText("It waits for the cover art.")).toBeNull();
  await user.click(within(row).getByRole("button", { name: "2 earlier tries" }));
  expect(within(row).getByText("It waits for the cover art.")).toBeInTheDocument();
  expect(within(row).getByText(/the words it quoted aren't in anything you have saved/)).toBeInTheDocument();
  await user.click(within(row).getByRole("button", { name: "Ask again" }));
  await waitFor(() => expect(sent(calls, "POST ask")).toMatchObject({ question: "How is my book?", again: "ASK-3" }));
});

test("a message asked again in a thread leaves the way to ask again to the later one (S-3205)", async () => {
  const user = userEvent.setup();
  const { calls } = open(
    [
      ask("ASK-1", {
        question: "How is my book?",
        state: "review",
        thread: "ASK-1",
        answer: { text: "Which one?", cites: [], asks: "Which one?" },
        follow_ups: [ask("ASK-2", { question: "The second one", state: "review", unanswered: "nothing" }), ask("ASK-3", { question: "The second  one", state: "review", unanswered: "nothing" })],
      }),
    ],
    { "POST ask": () => ({ id: "ASK-4" }) },
  );
  const row = await item("How is my book?");
  expect(within(row).getAllByText("Helper finished without writing an answer.")).toHaveLength(2);
  await user.click(within(row).getByRole("button", { name: "Ask again" }));
  await waitFor(() => expect(sent(calls, "POST ask")).toMatchObject({ thread: "ASK-1", again: "ASK-3" }));
});
