import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { person, project } from "../lib/records-fixtures";
import { fakeApi, renderApp, type Routes } from "../test-utils";
import { RecordPage } from "./RecordPage";

// A to-do's page (design 7.5): the title, Mark done at the top, and each fact once in words; the record's internal fields
// are not shown.

const on = "kind=action&id=ACT-1";

const kind: S["KindView"] = {
  kind: "action",
  fields: [
    { name: "id", description: "", type: "text", required: true, editable: false },
    { name: "text", description: "The work the action stands for. It is long text.", long_text: "plain", type: "long_text", required: true, editable: true },
    { name: "owners", description: "", type: "list", required: false, editable: true },
    { name: "due", description: "", type: "date", required: false, editable: true },
    { name: "evidence", description: "", type: "text", required: false, editable: false },
    { name: "told", description: "", type: "list", required: false, editable: false },
    { name: "project", description: "", refers_to: "project", type: "reference", required: false, editable: true },
    { name: "status", description: "", type: "text", required: false, editable: false },
  ],
};

function routes(extra: Routes = {}): Routes {
  return {
    [`GET record?${on}`]: () => ({
      kind: "action",
      id: "ACT-1",
      version: 4,
      fields: {
        id: "ACT-1",
        text: "Send the headcount.",
        owners: [{ person: "P-2" }],
        due: "2026-11-04",
        evidence: { quote: "I will send the headcount." },
        told: ["P-3"],
        project: "PRJ-1",
        status: "open",
      },
      long_text: ["text"],
    }),
    "GET kinds/action": () => kind,
    "GET people": () => [
      { id: "P-2", name: "Robin Example" },
      { id: "P-3", name: "Sam Twin" },
    ],
    "GET projects": () => [{ id: "PRJ-1", name: "Harbor" }],
    "GET record-pages/ACT-1?kind=action": () => ({
      kind: "action",
      id: "ACT-1",
      version: 4,
      name: "Send the headcount.",
      details: [],
      open_actions: [],
      open_questions: [],
      completed_actions: [],
      fact_source: null,
      activity: [],
    }),
    [`GET plugin-actions?${on}`]: () => [],
    [`GET task-kinds?${on}`]: () => [],
    "GET promises/ACT-1": () => ({
      action: "ACT-1",
      version: 4,
      text: "Send the headcount.",
      status: "open",
      quote: "I will send the headcount.",
      owners: [{ id: "P-2", name: "Robin Example" }],
      mine: false,
      promised_to: [],
      due: "2026-11-04",
      due_words: "by Wednesday",
      due_check: false,
      basis: "said",
      said_by: "Robin Example",
      origin: null,
      news: [],
    }),
    "POST actions/ACT-1/status": () => ({ ok: "ACT-1", request: null }),
    "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [] }),
    ...extra,
  };
}

test("the page is a To-do headed by its title, not by the kind of record", async () => {
  fakeApi(routes());
  renderApp(<RecordPage kind="action" id="ACT-1" onBack={() => {}} />);
  expect(await screen.findByRole("heading", { level: 1, name: /Send the headcount/ })).toBeInTheDocument();
  expect(screen.getAllByText("To-do").length).toBeGreaterThan(0);
  expect(screen.queryByRole("heading", { name: "Action" })).toBeNull();
});

test("each fact is said once: one Owner and one Due, none of the internal fields, and no schema help", async () => {
  fakeApi(routes());
  renderApp(<RecordPage kind="action" id="ACT-1" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  await waitFor(() => expect(within(details).getAllByRole("term").length).toBeGreaterThan(0));
  const terms = within(details).getAllByRole("term").map((x) => x.textContent);
  expect(terms).toEqual(expect.arrayContaining(["Owner", "Due"]));
  for (const hidden of ["Evidence", "Wording", "Told", "Who was told", "Owners", "Who owes it", "Who does it", "Due date"]) {
    expect(terms).not.toContain(hidden);
  }
  expect(terms.filter((x) => x === "Owner")).toHaveLength(1);
  expect(terms.filter((x) => x === "Due")).toHaveLength(1);
  // The owner is named in its own row; the speaker is another fact, said once in its own row.
  expect(within(details).getByText("Owner").closest("div")).toHaveTextContent("Robin Example");
  expect(terms.filter((x) => x === "Said by")).toHaveLength(1);
  // The same facts are not said again by the why block or a text section.
  expect(screen.queryByText("Who owes it")).toBeNull();
  expect(screen.queryByText(/stands for/)).toBeNull();
  expect(screen.queryByRole("region", { name: "Wording" })).toBeNull();
  expect(screen.queryByText("Draft")).toBeNull();
});

// A to-do's own page (design 7.5, 7.14): it is a to-do, with Mark done at the top; each fact is said once, so the words that are
// the heading are not a detail too; and a text nobody has written is one line, not a heading, help and an empty box.

const WORDS = "Send the headcount";

function serve(status: string, extra: Routes = {}, text = { text: "", versions: [] as unknown[] }) {
  return fakeApi({
    "GET record?kind=action&id=ACT-2": () => ({ kind: "action", id: "ACT-2", version: 3, fields: { id: "ACT-2", text: WORDS, status, owners: [{ person: "PER-1" }], project: "PRJ-1" }, long_text: ["work"] }),
    "GET kinds/action": () => ({ kind: "action", fields: [{ name: "text", description: "", type: "text", required: true, editable: true }] }),
    "GET record-pages/ACT-2?kind=action": () => ({ kind: "action", id: "ACT-2", version: 3, name: WORDS, details: [], open_actions: [], open_questions: [], completed_actions: [], facts: [], fact_source: null, activity: [] }),
    "GET people": () => [person("PER-1", "Robin Sample")],
    "GET projects": () => [project("PRJ-1", "Harbor")],
    "GET settings": () => ({ fingerprint: "fp", items: [] }),
    "GET lists": () => [],
    "GET organizations": () => [],
    "GET plugin-actions?kind=action&id=ACT-2": () => [],
    "GET task-kinds?kind=action&id=ACT-2": () => [],
    "GET texts?kind=action&id=ACT-2&field=work": () => ({ text: text.text, versions: text.versions, authorship: [], working_copies: [] }),
    "GET records/action/ACT-2/conversation": () => ({ kind: "action", id: "ACT-2", turns: [] }),
    ...extra,
  });
}

test("an open to-do has Mark done at the top of its page, which marks it done with Undo", async () => {
  const user = userEvent.setup();
  const calls = serve("open", { "POST actions/ACT-2/status": () => ({ ok: "ACT-2", request: null }) });
  renderApp(<RecordPage kind="action" id="ACT-2" onBack={() => {}} />);
  expect(await screen.findByRole("heading", { level: 1, name: WORDS })).toBeInTheDocument();
  const button = await screen.findByRole("button", { name: "Mark done" });
  expect(button).toHaveAttribute("data-variant", "primary");
  await user.click(button);
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-2/status")?.body).toEqual({ status: "done" }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST actions/ACT-2/status")[1].body).toEqual({ status: "open" }));
});

test("the page's Mark done says what it means when the keyboard reaches it, as the circle does in a list (S-3248)", async () => {
  const user = userEvent.setup();
  serve("open");
  renderApp(<RecordPage kind="action" id="ACT-2" onBack={() => {}} />);
  const button = await screen.findByRole("button", { name: "Mark done" });
  await user.tab();
  button.focus();
  await waitFor(() => expect(button).toHaveAccessibleDescription("Mark done: it's finished, and it counts"));
});

test("a to-do that is done has no Mark done", async () => {
  serve("done");
  renderApp(<RecordPage kind="action" id="ACT-2" onBack={() => {}} />);
  await screen.findByRole("heading", { level: 1, name: WORDS });
  expect(screen.queryByRole("button", { name: "Mark done" })).toBeNull();
});

test("the words are the heading and not a detail again, and each fact is one row", async () => {
  serve("open");
  renderApp(<RecordPage kind="action" id="ACT-2" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  await within(details).findByText("Harbor");
  expect(within(details).queryByText("Wording")).toBeNull();
  expect(within(details).getAllByRole("term").map((x) => x.textContent)).toEqual(["Owner", "Due", "Side or project"]);
});

const SECTION = { name: "Draft" } as const;

test("a to-do nobody asked a draft for has no Draft section", async () => {
  serve("open");
  renderApp(<RecordPage kind="action" id="ACT-2" onBack={() => {}} />);
  await screen.findByRole("heading", { level: 1, name: WORDS });
  await within(await screen.findByRole("region", { name: "Details" })).findByText("Harbor");
  expect(screen.queryByRole("region", SECTION)).toBeNull();
  expect(screen.queryByText("No text yet.")).toBeNull();
  expect(screen.queryByText(/waits for your review/)).toBeNull();
});

test("a to-do with drafted text shows its Draft section", async () => {
  serve("open", {}, { text: "Here is the drafted reply.", versions: [] });
  renderApp(<RecordPage kind="action" id="ACT-2" onBack={() => {}} />);
  const draft = await screen.findByRole("region", SECTION);
  expect(within(draft).getByText("Here is the drafted reply.")).toBeInTheDocument();
});

test("a to-do with a draft waiting for review shows its Draft section", async () => {
  const waiting = { id: "V-2", number: 1, version: 2, status: "pending", source: "draft", words: 4, base: null, note: null, created_at: "2026-10-30T09:00:00Z", questions: [], unmapped: [] };
  serve("open", {}, { text: "", versions: [waiting] });
  renderApp(<RecordPage kind="action" id="ACT-2" onBack={() => {}} />);
  expect(await screen.findByRole("region", SECTION)).toBeInTheDocument();
});

test("a list of records in a field is never joined into the details: only the page's own section shows it", async () => {
  const news = [
    { on: "2026-10-31", text: "Upcoming scheduled payment", quote: "", source: "SRC-1", delivered: false, non_answer: true },
    { on: "2026-11-01", text: "Second note about it", quote: "", source: "SRC-2", delivered: true, non_answer: false },
  ];
  serve("open", {
    "GET record?kind=action&id=ACT-2": () => ({ kind: "action", id: "ACT-2", version: 3, fields: { id: "ACT-2", text: WORDS, status: "open", owners: [{ person: "PER-1" }], project: "PRJ-1", news }, long_text: [] }),
    "GET promises/ACT-2": () => ({
      action: "ACT-2", version: 3, text: WORDS, status: "open", quote: "", owners: [{ id: "PER-1", name: "Robin Sample" }], mine: false, promised_to: [], promised: false,
      due: null, due_words: null, due_check: false, basis: "said", said_by: "Robin Sample", origin: null, news,
    }),
  });
  renderApp(<RecordPage kind="action" id="ACT-2" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  await within(details).findByText("Harbor");
  // The facts are one card: the field list is not joined with the list of records; what was heard is its own part of the card,
  // under its own heading, and each note is there once.
  expect(within(details).queryByText(/^(Yes|No)$/)).toBeNull();
  expect(within(details).queryByText(/^News$/)).toBeNull();
  const heard = await within(details).findByRole("heading", { name: "What was heard since" });
  expect(heard).toBeInTheDocument();
  expect(within(details).getAllByText(/Upcoming scheduled payment/)).toHaveLength(1);
  expect(within(details).getAllByText(/Second note about it/)).toHaveLength(1);
});

// One card of facts (design 7.5): the words are not said again when they are the title, a to-do the person made for themselves
// has no "promised to", and a page with nothing else to say has no "nothing filled in" line.

const ownPromise = (extra: Record<string, unknown> = {}) => ({
  action: "ACT-2", version: 3, text: WORDS, status: "open", quote: WORDS, owners: [{ id: "PER-1", name: "Robin Sample" }], mine: true, promised_to: [], promised: false,
  due: null, due_words: null, due_check: false, basis: null, said_by: null, origin: null, news: [], ...extra,
});

test("the person's own to-do says neither the words again nor who it is promised to, and has no empty-details line", async () => {
  serve("open", { "GET people": () => [person("PER-1", "Robin Sample", { is_pm: true })], "GET promises/ACT-2": () => ownPromise() });
  renderApp(<RecordPage kind="action" id="ACT-2" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  await within(details).findByText("Harbor");
  expect(within(details).queryByText("The words")).toBeNull();
  expect(within(details).queryByText("Promised to")).toBeNull();
  expect(screen.queryByText("Nothing filled in yet.")).toBeNull();
});

test("a to-do someone else owes shows who it is promised to, and the words when they differ from the title", async () => {
  serve("open", {
    "GET people": () => [person("PER-1", "Robin Sample", { is_pm: false })],
    "GET promises/ACT-2": () => ownPromise({ mine: false, quote: "I'll get you the headcount by Friday", basis: "said", promised: true, said_by: "Robin Sample" }),
  });
  renderApp(<RecordPage kind="action" id="ACT-2" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  expect(await within(details).findByText("The words")).toBeInTheDocument();
  expect(within(details).getByText("Promised to")).toBeInTheDocument();
});

test("a to-do's page reads facts, then the ask box whole, then Activity: nothing comes between the box's parts (S-1688)", async () => {
  fakeApi(
    routes({
      "GET record-pages/ACT-1?kind=action": () => ({
        kind: "action",
        id: "ACT-1",
        version: 4,
        name: "Send the headcount.",
        details: [],
        open_actions: [],
        open_questions: [],
        completed_actions: [],
        fact_source: null,
        activity: [{ at: "2026-10-12T09:00:00Z", kind: "action", id: "ACT-1", name: "Send the headcount.", op: "action.add#0", fields: [], actor: "assistant", by_assistant: true }],
      }),
    }),
  );
  renderApp(<RecordPage kind="action" id="ACT-1" onBack={() => {}} />);
  const activity = await screen.findByRole("region", { name: "Activity" });
  const conversation = document.querySelector("[data-conversation]")!;
  const write = conversation.querySelector("textarea, input[type=text]");
  expect(write).not.toBeNull();
  // The ask box is one piece: its field, cost line and file button are all in it, and Activity is outside it, after it.
  expect(conversation).not.toContainElement(activity);
  const cost = await waitFor(() => {
    const found = conversation.querySelector("[data-submit-disclosure]");
    expect(found).not.toBeNull();
    return found!;
  });
  const files = within(conversation as HTMLElement).getByRole("button", { name: "Add a file or picture" });
  const after = (a: Element, b: Element) => expect(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  after(write!, cost);
  after(cost, files);
  after(files, activity);
});

test("a to-do whose owner the app is asking about names them as Owner, and the answer is one press away on its page (S-3137)", async () => {
  const user = userEvent.setup();
  const base = routes();
  const page = base["GET record-pages/ACT-1?kind=action"] as () => object;
  const record = base[`GET record?${on}`] as () => { fields: object };
  fakeApi({
    ...base,
    [`GET record?${on}`]: () => ({ ...record(), fields: { ...record().fields, owners: [], status: "held" } }),
    "GET record-pages/ACT-1?kind=action": () => ({ ...page(), asked_who: { question: "Q-9", name: "Wren Harrow", part: "owner", options: [] } }),
  });
  renderApp(<RecordPage kind="action" id="ACT-1" onBack={() => undefined} />);
  expect(await screen.findByText(/Wren Harrow is to do this, and isn't someone on your People list yet\./)).toBeInTheDocument();
  const owner = (await screen.findByText("Owner")).closest("[data-definition]")!;
  expect(owner).toHaveTextContent("Wren Harrow");
  expect(screen.queryByText("Nobody yet")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Say who Wren Harrow is" }));
  expect(await screen.findByRole("button", { name: /^Add Wren Harrow/ })).toBeInTheDocument();
});

test("a change that waits for an answer stands at the top of the to-do's page with Today's own answers, and answering clears it (S-3154)", async () => {
  const user = userEvent.setup();
  let asked = true;
  const waiting = { key: "held:CS-1:0", group: "decide", kind: "held", changeset: "CS-1", request: "REQ-1", op: 0, title: null, waiting: "waits", held: { ask: "move", item: "Send the headcount", record: "ACT-1", value: "2026-11-07", quote: "Saturday is fine" } };
  const other = { ...waiting, key: "held:CS-1:1", op: 1, held: { ...waiting.held, item: "Book the hall", record: "ACT-9" } };
  const calls = fakeApi(
    routes({
      "GET today/queue": () => (asked ? [waiting, other] : [other]),
      "POST changesets/CS-1/ops/0/release": () => {
        asked = false;
        return { changeset: "CS-1" };
      },
    }),
  );
  renderApp(<RecordPage kind="action" id="ACT-1" onBack={() => undefined} />);
  const line = (await screen.findByText(/^Move .Send the headcount. to /)).closest("[data-waits-for-answer]") as HTMLElement;
  expect(line).toHaveTextContent("Waiting for your answer.");
  expect(screen.queryByText(/Book the hall/)).toBeNull();
  await user.click(within(line).getByRole("button", { name: /^Answer: Move/ }));
  const yes = await within(line).findByRole("button", { name: /^Move/ });
  await user.click(yes);
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/ops/0/release")).toBe(true));
  await waitFor(() => expect(document.querySelector("[data-waits-for-answer]")).toBeNull());
});

test("a to-do that waits for the answer about its new project says so (S-3166)", async () => {
  const start = { key: "held:CS-1:0", group: "decide", kind: "held", changeset: "CS-1", request: "REQ-1", op: 0, title: null, waiting: "waits", held: { ask: "step", step: "project_add", item: "The garden wall", todos: ["ACT-1"] } };
  fakeApi(routes({ "GET today/queue": () => [start] }));
  renderApp(<RecordPage kind="action" id="ACT-1" onBack={() => undefined} />);
  expect(await screen.findByText("Waiting for your answer.")).toBeInTheDocument();
  expect(document.querySelector("[data-waits-for-answer]")).toHaveTextContent("Add 'The garden wall' as a project?");
});
