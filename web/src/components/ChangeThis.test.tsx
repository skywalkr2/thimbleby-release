import { vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { person } from "../lib/learned-fixtures";
import { besidePane, fakeApi, renderApp, type Routes, snapshotOf } from "../test-utils";
import { DecisionRow } from "./FollowUps";
import { RecordPage } from "./RecordPage";

// The window is wide, so a change's or a person's detail stands beside the list (design 7.13).
beforeEach(() => besidePane());
afterEach(() => vi.unstubAllGlobals());

const posted = (calls: { route: string; body: unknown }[], route: string) => calls.find((c) => c.route === route)?.body;

const question = (id: string, over: Partial<S["FollowupQuestion"]> = {}): S["FollowupQuestion"] => ({
  id,
  title: "Which cover?",
  text: "",
  links: [],
  kind: "question",
  status: "open",
  sent: null,
  waiting_days: null,
  chase_due: false, chases: 0,
  about: null,
  options: [],
  ...over,
});

const menuOf = async (user: ReturnType<typeof userEvent.setup>, name: RegExp | string) => {
  await user.click(await screen.findByRole("button", { name: typeof name === "string" ? `More actions for ${name}` : name }));
  return screen.getAllByRole("menuitem").map((m) => m.querySelector('[slot="label"]')?.textContent ?? m.textContent);
};

// A to-do's row has one Edit and no Correct; the page of the to-do has Correct as a button of its own, beside the box for asking.
const todoPage = (extra: Routes = {}): Routes => ({
  "GET record?kind=action&id=ACT-9": () => ({ kind: "action", id: "ACT-9", version: 3, fields: { id: "ACT-9", text: "Approve the proof", status: "open" }, long_text: [] }),
  "GET kinds/action": () => ({ kind: "action", fields: [] }),
  "GET record-pages/ACT-9?kind=action": () => ({ kind: "action", id: "ACT-9", version: 3, name: "Approve the proof", details: [], open_actions: [], open_questions: [], completed_actions: [], facts: [], fact_source: null, activity: [] }),
  "GET people": () => [],
  "GET projects": () => [],
  "GET settings": () => ({ fingerprint: "fp", items: [] }),
  "GET lists": () => [],
  "GET organizations": () => [],
  "GET plugin-actions?kind=action&id=ACT-9": () => [],
  "GET task-kinds?kind=action&id=ACT-9": () => [],
  ...extra,
});

test("Correct on an opened to-do is a button that takes a note, posts it, and says the assistant will look at it", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(todoPage({ "POST items/action/ACT-9/change": () => ({ ok: "ACT-9", request: "REQ-5", signal: "SIG-1" }) }));
  renderApp(<RecordPage kind="action" id="ACT-9" onBack={() => {}} />);
  // The button is in sight beside Edit details and Mark done, with nothing to open first.
  await user.click(await screen.findByRole("button", { name: "Correct Helper" }));
  const box = await screen.findByRole("textbox", { name: "Your note" });
  await waitFor(() => expect(box).toHaveFocus());
  const send = screen.getByRole("button", { name: "Ask for the change" });
  expect(send).toBeDisabled();
  await user.type(box, "Make it due on the 5th");
  await user.click(send);
  await waitFor(() => expect(posted(calls, "POST items/action/ACT-9/change")).toEqual({ note: "Make it due on the 5th" }));
  expect(await screen.findByText("Helper will look at it.")).toBeInTheDocument();
  expect(screen.queryByRole("textbox", { name: "Your note" })).toBeNull();
});

const OWN = "They said yes, so stop waiting on them. What is left is mine to do by the 5th.";
const MAIL = "From: Robin Sample <robin@example.com>\nSubject: The proof\n\nPlease move it to Friday.";
const KNOWN: Routes = { "GET me": () => ({ id: "P-1", name: "Quinn Sample", full_name: "Quinn Sample" }) };
/** Pastes `words` into the to-do's correction box, sends them, and checks what goes. */
async function pastes(words: string, body: { note: string; pasted?: string; brought?: boolean }, me: Routes = KNOWN) {
  const user = userEvent.setup();
  const calls = fakeApi(todoPage({
    ...me,
    "POST items/action/ACT-9/change": () => ({ ok: "ACT-9", request: "REQ-5", signal: "SIG-1" }),
  }));
  renderApp(<RecordPage kind="action" id="ACT-9" onBack={() => {}} />);
  await user.click(await screen.findByRole("button", { name: "Correct Helper" }));
  await user.click(await screen.findByRole("textbox", { name: "Your note" }));
  await user.paste(words);
  // The box says a paste is read as information only when it goes as that.
  await waitFor(() => expect(document.querySelectorAll("[data-pasted-hint]")).toHaveLength(body.pasted ? 1 : 0));
  await user.click(screen.getByRole("button", { name: "Ask for the change" }));
  await waitFor(() => expect(posted(calls, "POST items/action/ACT-9/change")).toEqual(body));
}

test("a pasted correction is sent as the person's own words", () => pastes(OWN, { note: OWN, brought: true }));

test("a pasted message somebody sent goes beside the correction as outside content", () => pastes(MAIL, { note: "", pasted: MAIL }));

const GREETING = "Hi Ana,\nplease move it to Friday.";
test("a pasted greeting is somebody's message when the person's own name can't be read (A35)", () => pastes(GREETING, { note: "", pasted: GREETING }, {}));

// The server answers a put-off with the day it holds the question to; the screen says that day, never "Answered.", with Undo.
const PUT_OFF = { request: null, held_until: "2099-01-09", held_before: { on: "2099-01-06", since: "2099-01-02", words: "Follow up on Tuesday" } };

test("an answer that only puts a decision off says until when, and Undo puts the earlier day back", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "POST questions/Q-1/answer": () => ({ ok: "Q-1", ...PUT_OFF }),
    "POST questions/Q-1/held-for": () => ({ ok: "Q-1", previous: null }),
  });
  renderApp(<DecisionRow question={question("Q-1")} reveal={0} />);
  await user.type(await screen.findByRole("textbox", { name: "Your answer" }), "Follow up on Friday");
  await user.click(screen.getByRole("button", { name: "Answer" }));
  expect(await screen.findByText(/^Kept for later, until .*9/)).toBeInTheDocument();
  expect(screen.queryByText("Answered.")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(posted(calls, "POST questions/Q-1/held-for")).toEqual({ held_for: PUT_OFF.held_before }));
});

test("an answer about a message says the message is read again with it, and Undo takes the answer back (S-3232)", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "POST questions/Q-1/answer": () => ({ ok: "Q-1", request: "REQ-7", reads_again: true }),
    "POST questions/Q-1/answer/undo": () => ({ ok: "Q-1" }),
  });
  renderApp(<DecisionRow question={question("Q-1")} reveal={0} />);
  await user.type(await screen.findByRole("textbox", { name: "Your answer" }), "Yes, that's them");
  await user.click(screen.getByRole("button", { name: "Answer" }));
  expect(await screen.findByText("Answered. Helper will read the message again with your answer.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST questions/Q-1/answer/undo")).toBe(true));
});

test("a note that only puts a question off says until when, with Undo, never that it will be looked at", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "POST items/question/Q-1/change": () => ({ ok: "Q-1", signal: null, ...PUT_OFF, held_before: null }),
    "POST questions/Q-1/held-for": () => ({ ok: "Q-1", previous: null }),
  });
  renderApp(<DecisionRow question={question("Q-1")} reveal={0} />);
  await menuOf(user, "Which cover?");
  await user.click(screen.getByRole("menuitem", { name: "Correct Helper" }));
  await user.type(await screen.findByRole("textbox", { name: "Your note" }), "Follow up on Friday");
  await user.click(screen.getByRole("button", { name: "Ask for the change" }));
  expect(await screen.findByText(/^Kept for later, until .*9/)).toBeInTheDocument();
  expect(screen.queryByText("Helper will look at it.")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(posted(calls, "POST questions/Q-1/held-for")).toEqual({ held_for: null }));
});

test("a note that couldn't be sent stays in its box", async () => {
  const user = userEvent.setup();
  fakeApi(todoPage());
  renderApp(<RecordPage kind="action" id="ACT-9" onBack={() => {}} />);
  await user.click(await screen.findByRole("button", { name: "Correct Helper" }));
  await user.type(await screen.findByRole("textbox", { name: "Your note" }), "Move it");
  await user.click(screen.getByRole("button", { name: "Ask for the change" }));
  expect(await screen.findByText(/That didn.t work/)).toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: "Your note" })).toHaveValue("Move it");
});

test("a decision's menu changes the question or asks for a change, and a decision is changed as a decision", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET people": () => [],
    "POST items/decision/Q-5/change": () => ({ ok: "Q-5", request: null, signal: "SIG-2" }),
  });
  renderApp(<DecisionRow question={question("Q-5", { kind: "decision" })} reveal={0} />);
  expect(await menuOf(user, "Which cover?")).toEqual(["Reword", "Ask someone else", "Drop", "Correct Helper"]);
  await user.click(screen.getByRole("menuitem", { name: "Correct Helper" }));
  await user.type(await screen.findByRole("textbox", { name: "Your note" }), "Ask me on Friday");
  await user.click(screen.getByRole("button", { name: "Ask for the change" }));
  await waitFor(() => expect(posted(calls, "POST items/decision/Q-5/change")).toEqual({ note: "Ask me on Friday" }));
});

// ---- a question's own menu, on its record page ---------------------------------------------------------------------

function page(kind: string, id: string, fields: Record<string, unknown>, extra: Routes = {}): Routes {
  return {
    [`GET record?kind=${kind}&id=${id}`]: () => ({ kind, id, version: 2, fields: { id, ...fields }, long_text: [] }),
    "GET people": () => [person("PER-2", "Robin Sample"), person("PER-3", "Sam Other")],
    "GET projects": () => [],
    ...extra,
  };
}

const openQuestion = (extra: Routes = {}, status = "open") =>
  page("question", "Q-5", { title: "Which cover?", text: "Two options.", status, to: "PER-2" }, {
    "POST changesets/CS-5/undo": () => ({ restored: [1], skipped: [] }),
    ...extra,
  });

test("a question that isn't sent yet offers reword, ask someone else, drop, already sent and change", async () => {
  const user = userEvent.setup();
  fakeApi(openQuestion());
  renderApp(<RecordPage kind="question" id="Q-5" onBack={() => undefined} />);
  expect(await menuOf(user, "Which cover?")).toEqual(["Reword", "Ask someone else", "Drop", "Mark as already sent", "Correct Helper"]);
});

test("Drop in the menu says in a second line that it is kept in history", async () => {
  const user = userEvent.setup();
  fakeApi(openQuestion());
  renderApp(<RecordPage kind="question" id="Q-5" onBack={() => undefined} />);
  await user.click(await screen.findByRole("button", { name: "More actions for Which cover?" }));
  const drop = screen.getByRole("menuitem", { name: "Drop" });
  expect(within(drop).getByText("No longer needed, kept in history")).toBeInTheDocument();
});

test("a question already sent has no Mark as already sent", async () => {
  const user = userEvent.setup();
  fakeApi(openQuestion({}, "sent"));
  renderApp(<RecordPage kind="question" id="Q-5" onBack={() => undefined} />);
  expect(await menuOf(user, "Which cover?")).toEqual(["Reword", "Ask someone else", "Drop", "Correct Helper"]);
});

test("Reword changes only what was changed, at once, with Undo", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(openQuestion({ "POST questions/Q-5/reword": () => ({ changeset: "CS-5" }) }));
  renderApp(<RecordPage kind="question" id="Q-5" onBack={() => undefined} />);
  await menuOf(user, "Which cover?");
  await user.click(screen.getByRole("menuitem", { name: "Reword" }));
  const title = await screen.findByRole("textbox", { name: "Question" });
  await waitFor(() => expect(title).toHaveFocus());
  expect(screen.getByRole("button", { name: "Reword" })).toBeDisabled();
  await user.clear(title);
  await user.type(title, "Which cover do you want?");
  await user.click(screen.getByRole("button", { name: "Reword" }));
  await waitFor(() => expect(posted(calls, "POST questions/Q-5/reword")).toEqual({ title: "Which cover do you want?", read_version: 2 }));
  expect(await screen.findByText("Reworded.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.map((c) => c.route)).toContain("POST changesets/CS-5/undo"));
});

test("Ask someone else picks a person from a list and moves the question", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(openQuestion({ "POST questions/Q-5/reroute": () => ({ changeset: "CS-5" }) }));
  renderApp(<RecordPage kind="question" id="Q-5" onBack={() => undefined} />);
  await menuOf(user, "Which cover?");
  await user.click(screen.getByRole("menuitem", { name: "Ask someone else" }));
  const pick = await screen.findByRole("combobox", { name: "Ask instead" });
  // The form opens with the cursor in its list.
  await waitFor(() => expect(pick).toHaveFocus());
  expect(screen.getByRole("button", { name: "Ask them" })).toBeDisabled();
  await waitFor(async () => expect(within(await snapshotOf(pick)).getAllByRole("option").length).toBeGreaterThan(2));
  await user.selectOptions(pick, "PER-3");
  await user.click(screen.getByRole("button", { name: "Ask them" }));
  await waitFor(() => expect(posted(calls, "POST questions/Q-5/reroute")).toEqual({ to: "PER-3" }));
  expect(await screen.findByText("Asking Sam Other instead.")).toBeInTheDocument();
});

test("Drop needs a reason", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(openQuestion({ "POST questions/Q-5/drop": () => ({ changeset: "CS-5" }) }));
  renderApp(<RecordPage kind="question" id="Q-5" onBack={() => undefined} />);
  await menuOf(user, "Which cover?");
  await user.click(screen.getByRole("menuitem", { name: "Drop" }));
  const reason = await screen.findByRole("textbox", { name: "Why isn't it needed?" });
  expect(screen.getByRole("button", { name: "Drop it" })).toBeDisabled();
  await user.type(reason, "Already decided in the meeting");
  await user.click(screen.getByRole("button", { name: "Drop it" }));
  await waitFor(() => expect(posted(calls, "POST questions/Q-5/drop")).toEqual({ reason: "Already decided in the meeting" }));
  expect(await screen.findByText("Dropped.")).toBeInTheDocument();
});

test("Mark as already sent acts at once", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(openQuestion({ "POST questions/Q-5/sent": () => ({ changeset: "CS-5" }) }));
  renderApp(<RecordPage kind="question" id="Q-5" onBack={() => undefined} />);
  await menuOf(user, "Which cover?");
  await user.click(screen.getByRole("menuitem", { name: "Mark as already sent" }));
  await waitFor(() => expect(posted(calls, "POST questions/Q-5/sent")).toEqual({}));
  expect(await screen.findByText("Marked as already sent.")).toBeInTheDocument();
});

test("a fact's page has Correct, posted as a fact", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(
    page("fact", "FACT-1", { text: "The interior is due on the 16th." }, { "POST items/fact/FACT-1/change": () => ({ ok: "FACT-1", request: null, signal: "SIG-3" }) }),
  );
  renderApp(<RecordPage kind="fact" id="FACT-1" onBack={() => undefined} />);
  expect(await menuOf(user, /More actions for/)).toEqual(["Correct Helper", "Remember a password or code"]);
  await user.click(screen.getByRole("menuitem", { name: "Correct Helper" }));
  await user.type(await screen.findByRole("textbox", { name: "Your note" }), "It is the 18th");
  await user.click(screen.getByRole("button", { name: "Ask for the change" }));
  await waitFor(() => expect(posted(calls, "POST items/fact/FACT-1/change")).toEqual({ note: "It is the 18th" }));
});

test("while Drop or Correct is open on a question it is the only form there, and Cancel brings the answer form back", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET people": () => [] });
  renderApp(<DecisionRow question={question("Q-5")} reveal={0} />);
  const answer = () => screen.queryByRole("textbox", { name: "Your answer" });
  expect(await screen.findByRole("textbox", { name: "Your answer" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "More actions for Which cover?" }));
  await user.click(screen.getByRole("menuitem", { name: "Drop" }));
  expect(await screen.findByRole("textbox", { name: "Why isn't it needed?" })).toBeInTheDocument();
  expect(answer()).toBeNull();
  expect(screen.queryByRole("button", { name: "Answer" })).toBeNull();
  // Opening another form closes the first: never two at once.
  await user.click(screen.getByRole("button", { name: "More actions for Which cover?" }));
  await user.click(screen.getByRole("menuitem", { name: "Correct Helper" }));
  expect(await screen.findByRole("textbox", { name: "Your note" })).toBeInTheDocument();
  expect(screen.queryByRole("textbox", { name: "Why isn't it needed?" })).toBeNull();
  expect(answer()).toBeNull();
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  expect(await screen.findByRole("textbox", { name: "Your answer" })).toBeInTheDocument();
});

test("a question's menu offers only what can be done with it (S-3195)", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET people": () => [] });
  renderApp(<DecisionRow question={question("Q-7", { may_change: ["drop"] })} reveal={0} />);
  expect(await menuOf(user, "Which cover?")).toEqual(["Drop", "Correct Helper"]);
});
