import { PANE_QUERY } from "../lib/widths";
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { day, setClockZone, time, todayOn } from "../lib/dates";
import { resetInputMode } from "../lib/input-mode";
import { useShortcuts } from "../lib/keys";
import { takeFilters } from "../lib/open-items";
import { showNewLines } from "../lib/queue-hold";
import { RestartProvider } from "../lib/restart";
import { fakeApi, Refuse, renderApp, setupStep, setupView, statusFixture, type Routes, optionsOf } from "../test-utils";
import { Today } from "./Today";

type Line = S["QueueLineView"];

function line(kind: Line["kind"], over: Partial<Line> = {}): Line {
  const group: Line["group"] = ["decision", "question", "who_is", "owner", "held", "go", "first_go", "restart"].includes(kind)
    ? "decide"
    : kind === "review" || kind === "intake_review" || kind === "batches" || kind === "batch_item"
      ? "review"
      : kind === "send" || kind === "nudge"
        ? "send"
        : "risk";
  return { key: `${kind}:1`, group, kind, count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over };
}

const emptyTitle: S["ItemTitle"] = { kind: "email", person_name: "Sam Example", topic: "proof copies" };

const decision: Line = line("decision", { key: "question:Q-1", text: "Matte or soft-touch?", question: "Q-1", project: "PRJ-1", project_name: "Spring book" });
/** One thing in a batch that needs a look: a to-do the assistant added. */
const todo = (n: number, text: string, over: Partial<Line> = {}): Line =>
  line("batch_item", { key: `item:CS-1:${n}`, what: "action", text, request: "REQ-1", changeset: "CS-1", op: n, title: emptyTitle, ...over });
const review: Line = line("review", {
  key: "review:REQ-1",
  count: 3,
  request: "REQ-1",
  changeset: "CS-1",
  changesets: ["CS-1"],
  items: [todo(0, "Send two spine options"), todo(1, "Book the proof run"), todo(2, "Confirm the hall")],
  title: emptyTitle,
  outcome: { actions_added: 3 },
});
const send: Line = line("send", { key: "send:PER-2", person: "PER-2", person_name: "Robin Sample", count: 2, questions: ["Q-2"], actions: ["ACT-2"] });

const pm = (questions: S["FollowupQuestion"][] = []): S["FollowupSection"] => ({
  person: "PER-1",
  name: "Pat Example",
  is_pm: true,
  questions,
  actions: [],
  message: "",
  to_send: 0,
});
const decisionQuestion: S["FollowupQuestion"] = {
  id: "Q-1",
  title: "Matte or soft-touch?",
  text: "",
  links: [],
  kind: "decision",
  status: "open",
  sent: null,
  waiting_days: null,
  chase_due: false, chases: 0,
  about: null,
  options: [],
};
const robin: S["FollowupSection"] = {
  person: "PER-2",
  name: "Robin Sample",
  is_pm: false,
  questions: [{ ...decisionQuestion, id: "Q-2", title: "Is the index final?", kind: "question" }],
  actions: [{ id: "ACT-2", text: "Send the index", due: null, project_name: "", told: null, to_send: true, told_days: null, followed_up: null, chase_due: false, chases: 0 }],
  message: "Hi Robin,\n\nIs the index final?",
  to_send: 2,
};

function change(id: string): S["ChangeItem"] {
  return {
    id,
    version: 4,
    dismissed: false,
    stage_task: false,
    first_go: false,
    refused: false,
    state: "review",
    waiting: null,
    created_at: "2026-10-09T14:00:00Z",
    note: null,
    source: null,
    source_title: "Email from Sam Example",
    changeset: {
      id: "CS-1",
      summary: "Three actions.",
      status: "applied",
      reviewed: false,
      trust: "untrusted",
      ops: [{ index: 0, op: "action.add", status: "applied", reason: null, group: "op0", title: "Send two spine options", meta: { owners: [] }, evidence: null, record: { kind: "action", id: "ACT-7" }, ask: null }],
    },
  } as S["ChangeItem"];
}

/** The window's shortcut keys, as the app registers them. */
function Keys() {
  useShortcuts({ next: "j", previous: "k", primary: "a", show_new: "N", next_pane: "]", previous_pane: "[" }, { undo: () => undefined, hand_in: () => undefined, ask: () => undefined, help: () => undefined, show_new: showNewLines });
  return null;
}

const emptyWeek: S["ThisWeekView"] = { first: "2026-10-19", last: "2026-10-23", due: [], waiting: [], meetings: [] };

function show(lines: Line[], extra: Routes = {}, over: { wide?: boolean; unnamed?: boolean } = {}) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: !!over.wide && query === PANE_QUERY,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  const calls = fakeApi({
    "GET today/queue": () => lines,
    "GET changes/REQ-1": () => change("REQ-1"),
    "GET followups": () => [pm([decisionQuestion]), robin],
    "GET plugin-today": () => [],
    "GET acts": () => ({ acts: [], next: null }),
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET stages/requests": () => [],
    "GET today/agenda": () => [],
    "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0, quiet: 0 }),
    "GET today/week": () => emptyWeek,
    "GET setup": () => ({ finished: false, steps: [], settled: 0, total: 3 }),
    "GET watch": () => [],
    "GET projects": () => [],
    // An assistant that has already worked on something: an empty Today then says nothing needs the person.
    "GET status": () => statusFixture({}, { assistant: { last_run_at: "2026-10-20T08:00:00Z" } }),
    "GET runtime-config": () => ({ instance: null }),
    ...extra,
  });
  const onView = vi.fn();
  const onOpenGuide = vi.fn();
  const onHandIn = vi.fn();
  const { client } = renderApp(
    <RestartProvider hellos={1}>
      <Keys />
      <Today workspace="Workspace" onView={onView} onAddSource={vi.fn()} onOpenGuide={onOpenGuide} onHandIn={onHandIn} onOpenRecord={vi.fn()} />
    </RestartProvider>,
    {},
    { unnamed: over.unnamed },
  );
  /** What the live stream does when something changed elsewhere: the screen asks again. */
  const refresh = () => act(() => client.invalidateQueries());
  return { calls, onView, refresh, client, onOpenGuide, onHandIn };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

const row = (kind: string) => document.querySelector<HTMLElement>(`[data-queue-line="${kind}"]`)!;
/** Where an open line is drawn: a review in the panel over Today, else the line's own row. */
const opened = (kind: string) => document.querySelector<HTMLElement>("[data-review-sheet]") ?? row(kind);

test("the queue is one ranked list in the engine's order, each line starting with a verb and offering one primary", async () => {
  show([decision, review, send]);
  await screen.findByText("Matte or soft-touch?", { selector: "li *" });
  const lines = Array.from(document.querySelectorAll("[data-queue-line]")).map((el) => el.getAttribute("data-queue-line"));
  expect(lines).toEqual(["decision", "review", "send"]);
  // One list in the engine's order: a title that starts with its own verb has none before it.
  expect(screen.queryAllByRole("heading", { level: 3 })).toHaveLength(0);
  expect(Array.from(document.querySelectorAll("[data-row-type]")).map((el) => el.textContent)).toEqual(["Decide"]);
  expect(row("review")).toHaveAccessibleName(/^Look over /);
  expect(row("send")).toHaveAccessibleName(/^Send /);
  expect(within(row("decision")).getByRole("button", { name: "Answer" })).toBeInTheDocument();
  expect(within(row("review")).getByRole("button", { name: "Look over" })).toBeInTheDocument();
  expect(within(row("send")).getByRole("button", { name: "Review & copy" })).toBeInTheDocument();
  // One primary per row: the rest is in the menu.
  for (const kind of ["decision", "review", "send"]) {
    expect(within(row(kind)).getAllByRole("button").filter((b) => b.getAttribute("data-variant") === "primary")).toHaveLength(1);
  }
});

test("a send line that has waited says since when, and one ready today says nothing", async () => {
  const ago = new Date();
  ago.setDate(ago.getDate() - 2);
  const stamp = `${ago.getFullYear()}-${String(ago.getMonth() + 1).padStart(2, "0")}-${String(ago.getDate()).padStart(2, "0")}`;
  show([{ ...send, ready_since: stamp }]);
  const weekday = new Intl.DateTimeFormat(undefined, { weekday: "short" }).format(ago);
  expect(await screen.findByText(new RegExp(`ready since ${weekday}`))).toBeInTheDocument();
  cleanup();
  const today = new Date();
  const todayStamp = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  show([{ ...send, ready_since: todayStamp }]);
  await screen.findByText("Send 2 items to Robin Sample");
  expect(screen.queryByText(/ready since/)).toBeNull();
});

test("the heading says how many lines need the person, and the same number is the menu's", async () => {
  show([decision, review, send], { "GET plugin-today": () => [{ plugin: "demo", id: "L-1", text: "Look at the proof", about: null, action: null, action_is: null, why: "", until: null }] });
  // The heading line says it, and so does the pane's own count for a screen reader.
  await waitFor(() => expect(screen.getAllByText(/4 things need you/)).toHaveLength(2));
  expect(screen.getByRole("heading", { level: 2, name: "Needs you" })).toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Needs you" })).getByText("4", { selector: "[aria-hidden]" })).toBeInTheDocument();
});

test("an empty queue says so in one line, and the line under the greeting doesn't say it again", async () => {
  show([]);
  expect(await screen.findByText("Nothing needs you right now.")).toBeInTheDocument();
  expect(screen.getAllByText(/Nothing needs you/)).toHaveLength(1);
});

test("a failed read of what waits to go out is a line of its own, and Today never says nothing needs the person (S-0687)", async () => {
  show([], { "GET acts": () => new Refuse(500, "") });
  expect(await screen.findByText("Couldn't check what's waiting to go out: the app didn't answer")).toBeInTheDocument();
  expect(screen.queryByText("Nothing needs you right now.")).toBeNull();
  expect(screen.queryByText(/Nothing needs you/)).toBeNull();
  expect(document.querySelector("[data-all-clear]")).toBeNull();
});

test("each other read Today depends on that fails is named, and the empty card shows only when every read answered (S-0687)", async () => {
  show([], {
    "GET plugin-today": () => new Refuse(500, ""),
    "GET stages/requests": () => new Refuse(500, ""),
    "GET watch": () => new Refuse(500, ""),
  });
  expect(await screen.findByText(/Couldn't check what your add-ons need from you: the app didn't answer/)).toBeInTheDocument();
  expect(screen.getByText(/Couldn't check the stages that wait for you/)).toBeInTheDocument();
  expect(screen.getByText(/Couldn't check your mail and calendar sources/)).toBeInTheDocument();
  expect(screen.queryByText(/Nothing needs you/)).toBeNull();
});

test("an empty Today whose status can't be read says so with a way to try again, and is never blank (S-3167)", async () => {
  const user = userEvent.setup();
  let fails = true;
  show([], { "GET status": () => (fails ? new Refuse(500, "") : statusFixture()) });
  const said = await screen.findByText(/^Nothing is listed here, but what .* is doing couldn't be checked\.$/);
  expect(screen.queryByText(/Nothing needs you/)).toBeNull();
  fails = false;
  await user.click(within(said.closest("[class]")!.parentElement as HTMLElement).getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(screen.queryByText(/couldn't be checked/)).toBeNull());
});

test("with no AI service an empty Today says to connect one, and its button goes on with setup", async () => {
  const user = userEvent.setup();
  const { onOpenGuide } = show([], { "GET status": () => statusFixture({}, { ai: { state: "not_set_up", detail: null } }) });
  expect(await screen.findByText(/Connect an AI service to get started\./)).toBeInTheDocument();
  expect(screen.queryByText("Nothing needs you right now.")).toBeNull();
  expect(screen.queryByRole("button", { name: "Missed something?" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Continue setup" }));
  expect(onOpenGuide).toHaveBeenCalledWith("ai");
});

test("with setup finished and no AI account nothing says setup: an empty Today offers the account, and a gap is worth doing (S-3251)", async () => {
  const user = userEvent.setup();
  const done = { "GET setup": () => setupView([setupStep("workspace", { done: true }), setupStep("ai", { skipped: true })]), "GET status": () => statusFixture({}, { ai: { state: "not_set_up", detail: null } }) };
  const { onOpenGuide } = show([], done);
  await user.click(await screen.findByRole("button", { name: "Add an AI account" }));
  expect(onOpenGuide).toHaveBeenCalledWith("ai");
  expect(screen.queryByText(/setup|setting up/i)).toBeNull();
  cleanup();
  show([line("backup", { key: "backup", group: "setup", state: "never" })], done);
  await waitFor(() => expect(document.querySelector('[data-queue-line="backup"]')).not.toBeNull());
  expect(screen.queryByText(/setup|setting up/i)).toBeNull();
});

test("with setup left out and no AI account, the lines setup lacks are the list, and the account is asked for once (S-3164)", async () => {
  const lacks = (kind: "no_account" | "backup", text: string) => ({ ...decision, key: kind, kind, group: "setup" as const, text, subject: "", why: "", due: null });
  show([lacks("no_account", "Add an AI account"), lacks("backup", "Pick a backup folder")], { "GET status": () => statusFixture({}, { ai: { state: "not_set_up", detail: null } }) });
  await waitFor(() => expect(document.querySelectorAll("[data-setup-steps] [data-queue-line]")).toHaveLength(2));
  expect(screen.queryByText(/Connect an AI service to get started/)).toBeNull();
  expect(screen.queryByRole("region", { name: /^Finish setting up/ })).toBeNull();
  expect(document.querySelectorAll('[data-queue-line="no_account"], [data-row-key="no_account"]').length).toBeGreaterThan(0);
});

test("a meeting about to start is never among the lines put away while the brief is to read", async () => {
  const more = Array.from({ length: 7 }, (_, n) => ({ ...decision, key: `d${n}`, text: `Question ${n}` }));
  show([...more, { ...review, key: "prep", kind: "meeting_prep", text: "Design review", at: new Date(Date.now() + 1_800_000).toISOString(), items: [] }], { "GET brief": () => briefing });
  await waitFor(() => expect(document.querySelector('[data-group-more="all"]')).not.toBeNull());
  expect(row("meeting_prep")).toBeInTheDocument();
  expect(document.querySelector('[data-line-key="d6"]')).toBeNull();
});

test("with no AI service and setup left behind, Today's heading never says nothing needs you, and says what is missing (S-1141)", async () => {
  const { onOpenGuide } = show([], { "GET status": () => statusFixture({}, { ai: { state: "not_set_up", detail: null } }) });
  expect(await screen.findByText(/Connect an AI service to get started\./)).toBeInTheDocument();
  expect(screen.queryByText(/Nothing needs you/)).toBeNull();
  expect(screen.getAllByText(/Connect an AI service/)).toHaveLength(1);
  expect(onOpenGuide).not.toHaveBeenCalled();
});

test("with setup unfinished and nothing in the list the steps left are the list, at most three, each said once, never that nothing needs the person (X91, S-3164)", async () => {
  const user = userEvent.setup();
  const steps = ["workspace", "work", "ai", "mail", "backup", "people"].map((id) => setupStep(id, id === "workspace" ? { done: true } : {}));
  const { onOpenGuide } = show([line("no_account", { key: "no_account", group: "setup" }), line("backup", { key: "backup", group: "setup", state: "unset" })], { "GET setup": () => setupView(steps), "GET status": () => statusFixture({}, { ai: { state: "not_set_up", detail: null } }) });
  await screen.findByText("Say what you'll use it for");
  const rows = [...document.querySelectorAll<HTMLElement>("[data-setup-step]")];
  expect(rows.map((r) => r.dataset.setupStep)).toEqual(["work", "ai", "mail"]);
  expect(document.querySelector("h1")!.parentElement!.textContent).toContain("5 steps to set up");
  expect(screen.getByText(/2 more steps come after these\./)).toBeInTheDocument();
  expect(screen.queryByText(/Nothing needs you/)).toBeNull();
  // Nothing repeats a step: no line about setup under the list, no other row for the AI account or the backup.
  expect(document.querySelector("[data-setup-card]")).toBeNull();
  expect(document.querySelectorAll('[data-queue-line="no_account"], [data-queue-line="backup"]')).toHaveLength(0);
  const buttons = screen.getAllByRole("button", { name: "Set up" });
  await user.click(buttons[1]);
  expect(onOpenGuide).toHaveBeenCalledWith("ai");
});

test("with a service connected and nothing worked on yet, an empty Today says what to hand in", async () => {
  const user = userEvent.setup();
  const { onHandIn } = show([], { "GET status": () => statusFixture() });
  expect(await screen.findByText(/Paste an email or meeting notes to see what your assistant does\./)).toBeInTheDocument();
  expect(screen.queryByText("Nothing needs you right now.")).toBeNull();
  expect(screen.queryByRole("button", { name: "Missed something?" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Hand something in" }));
  expect(onHandIn).toHaveBeenCalled();
});

test("Missed one appears only once the assistant has worked on something", async () => {
  show([]);
  expect(await screen.findByText("Nothing needs you right now.")).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "Tell it what" }).length).toBeGreaterThan(0);
});

const watched = (id: string, over: Partial<S["WatchSourceView"]> = {}): S["WatchSourceView"] => ({
  id,
  label: id,
  connector: "kind-a",
  connector_label: "A kind",
  enabled: true,
  every_minutes: 15,
  items: 0,
  last: null,
  read_at: null,
  failures: 0,
  problem: null,
  ...over,
});

test("an empty Today says nothing needs you together with what was read", async () => {
  const read = new Date().toISOString();
  show([], { "GET watch": () => [watched("a", { read_at: read, last: { outcome: "ok", started_at: read, new: 0, changed: 0, removed: 0 } })] });
  // Every source read, setup done and a run has happened: the all-clear card, with what was read as a quiet line under it.
  const empty = await screen.findByText((_, el) => el?.hasAttribute("data-all-clear") === true && /Checked 1 connection, last at /.test(el.textContent ?? ""));
  expect(empty).toBeInTheDocument();
  expect(within(empty).getByRole("heading", { name: "Nothing needs you" })).toBeInTheDocument();
  expect(screen.getAllByText(/Checked 1 connection, last at /)).toHaveLength(1); // the empty state's: the header's popover holds the other line
});

test("when a source couldn't be read, neither the heading nor the empty Today says nothing needs you alone", async () => {
  const read = new Date().toISOString();
  show([], { "GET watch": () => [watched("m", { label: "Work mail", read_at: read, last: { outcome: "failed", started_at: read, new: 0, changed: 0, removed: 0 } })] });
  const empty = await screen.findByText((_, el) => el?.hasAttribute("data-queue-empty") === true && /couldn't be read/.test(el.textContent ?? ""));
  expect(empty.textContent).toMatch(/^Nothing found that needs you/);
  expect(screen.queryByText(/Nothing needs you/)).toBeNull();
  expect(screen.getAllByText(/Work mail couldn't be read since/)).toHaveLength(1);
});

test("a source not read lately is named where Today would say nothing needs you, with its own label", async () => {
  const old = new Date(Date.now() - 3 * 86_400_000).toISOString();
  show([], { "GET watch": () => [watched("m", { label: "Work mailbox", read_at: old, stale: true, last: { outcome: "ok", started_at: old, new: 0, changed: 0, removed: 0 } })] });
  const empty = await screen.findByText((_, el) => el?.hasAttribute("data-queue-empty") === true && /hasn't been read since/.test(el.textContent ?? ""));
  expect(empty.textContent).toMatch(/^Nothing found that needs you/);
  expect(screen.queryByText(/Nothing needs you/)).toBeNull();
  expect(screen.getAllByText(/Work mailbox hasn't been read since/)).toHaveLength(1);
  expect(screen.queryByText(/Checked 1 connection/)).toBeNull();
});

test("a title leaves out the due day its meta line already shows, and writes any other date as a day", async () => {
  const due = line("owner", { key: "question:Q-8", text: "Send the venue list by 2026-11-02.", due: "2026-11-02", question: "Q-8" });
  const other = line("owner", { key: "question:Q-7", text: "Send the headcount by 2026-11-04.", due: "2026-11-06", question: "Q-7" });
  show([due, other]);
  await screen.findByText("Pick an owner for “Send the venue list.”");
  expect(screen.getByText(/^Pick an owner for “Send the headcount by .*Nov 4.*\.”$/)).toBeInTheDocument();
  expect(screen.queryByText(/2026-11/)).toBeNull();
});

test("an owner question's line opens the question itself, with the choice of who, since What changed only links to it", async () => {
  const user = userEvent.setup();
  const item = change("REQ-1");
  item.changeset!.ops[0] = { ...item.changeset!.ops[0], op: "action.add", title: "Print the agenda.", meta: { owners: [], action_status: "held" }, ask: { id: "Q-9", status: "open", about: "owner", name: null, options: [] } };
  const calls = show([line("owner", { key: "question:Q-9", text: "Print the agenda.", question: "Q-9" })], { "GET changes/asking/Q-9": () => item, "GET people": () => [{ id: "PER-2", name: "Robin Sample", role: null }], "POST questions/Q-9/answer": () => ({ ok: "Q-9" }) }).calls;
  await user.click(await screen.findByRole("button", { name: "Pick an owner" }));
  const picker = await screen.findByRole("combobox", { name: "Who owns this?" });
  await waitFor(async () => expect((await optionsOf(picker)).map((o) => o.textContent)).toContain("Robin Sample"));
  await user.selectOptions(picker, "Robin Sample");
  await user.click(screen.getByRole("button", { name: "Add the to-do" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-9/answer")?.body).toEqual({ person: "PER-2" }));
  expect(screen.queryByText("Already dealt with.")).toBeNull();
  // The item is read from the one change that holds the question, never from the list of every change.
  expect(calls.map((c) => c.route)).not.toContain("GET changes");
});

test("Today with no line open never asks for the list of changes", async () => {
  const { calls } = show([decision, review, send]);
  await screen.findByText("Matte or soft-touch?", { selector: "li *" });
  expect(calls.map((c) => c.route.split("?")[0]).filter((r) => r === "GET changes" || r.startsWith("GET changes/"))).toEqual([]);
});

test("a go line reads its one change and never the list of every change", async () => {
  const { calls } = show([line("go", { key: "go:REQ-1", request: "REQ-1" })]);
  await waitFor(() => expect(calls.map((c) => c.route)).toContain("GET changes/REQ-1"));
  expect(calls.map((c) => c.route)).not.toContain("GET changes");
});

test("a row names its project only when the screen holds more than one", async () => {
  const other = line("owner", { key: "question:Q-9", text: "Plan the launch", project: "PRJ-2", project_name: "Autumn book", question: "Q-9" });
  show([decision, other]);
  await screen.findByText("Pick an owner for “Plan the launch”");
  expect(within(row("decision")).getByText("Spring book")).toBeInTheDocument();
  expect(within(row("owner")).getByText("Autumn book")).toBeInTheDocument();
});

test("with one project on screen the tag is left out", async () => {
  show([decision, review]);
  await screen.findByText("Matte or soft-touch?", { selector: "li *" });
  expect(screen.queryByText("Spring book")).toBeNull();
});

test("a review card is titled by what it holds", async () => {
  show([
    review,
    line("review", { key: "review:REQ-2", count: 4, request: "REQ-2", changeset: "CS-2", outcome: { actions_added: 2, questions: 1, notes: 1 } }),
    line("review", { key: "review:REQ-3", count: 3, request: "REQ-3", changeset: "CS-3", outcome: { actions_added: 2, held: 1 } }),
  ]);
  expect(await screen.findByText("Look over 3 to-dos Helper added")).toBeInTheDocument();
  expect(screen.getByText("Look over 4 things Helper did")).toBeInTheDocument();
  // One that asks something is titled by how much it asks, and what was made is under it (S-2760).
  const asks = screen.getByText("Decide on 1 thing").closest<HTMLElement>("[data-queue-line]")!;
  expect(within(asks).getByText("2 to-dos")).toBeInTheDocument();
});

test("a review card whose every change was refused says so instead of counting nothing", async () => {
  show([line("review", { key: "review:REQ-3", count: 2, request: "REQ-3", changeset: "CS-3", outcome: { refused: 2 } })]);
  expect(await screen.findByText("2 things Helper found couldn't be added")).toBeInTheDocument();
});

test("a review card whose every item was refused has Correct as its button and Dismiss in its menu, which lets it go with Undo", async () => {
  const user = userEvent.setup();
  const { calls } = show([line("review", { key: "review:REQ-3", count: 2, request: "REQ-3", changeset: "CS-3", changesets: ["CS-3"], outcome: { refused: 2 } })], {
    "POST changesets/dismiss": () => ({ changesets: ["CS-3"], signals: ["SIG-3"] }),
    "POST changesets/bring-back": () => ({ reopened: 1 }),
  });
  const card = await screen.findByText("2 things Helper found couldn't be added");
  expect(within(row("review")).getByRole("button", { name: "Correct" })).toBeInTheDocument();
  expect(within(row("review")).queryByRole("button", { name: "Look over" })).toBeNull();
  await user.click(await screen.findByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Dismiss" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/dismiss")?.body).toEqual({ changesets: ["CS-3"] }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/bring-back")?.body).toEqual({ changesets: ["CS-3"], signals: ["SIG-3"] }));
  expect(card).toBeDefined();
});

test("a line that only tells what couldn't be added is off Today once it was opened and closed again, with Undo (S-3100)", async () => {
  const user = userEvent.setup();
  const only = (over: Partial<Line>) => line("review", { key: "review:REQ-3", count: 1, request: "REQ-3", changeset: "CS-3", changesets: ["CS-3"], outcome: { refused: 1 }, items: [todo(0, "Pay the hall", { what: "refused", changeset: "CS-3", request: "REQ-3", key: "item:CS-3:0" })], ...over });
  const { calls } = show([only({})], {
    "POST changesets/dismiss": () => ({ changesets: ["CS-3"], signals: [] }),
    "POST changesets/bring-back": () => ({ reopened: 1 }),
  });
  await user.click(await screen.findByText(/^1 thing .*couldn't be added$/));
  expect(await within(opened("review")).findByRole("button", { name: "Add as a to-do: Pay the hall" })).toBeInTheDocument();
  const sent = () => calls.filter((c) => c.route === "POST changesets/dismiss").map((c) => c.body);
  expect(sent()).toEqual([]);
  await user.click(within(opened("review")).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(sent()).toEqual([{ changesets: ["CS-3"], only_read: true }]));
  expect(await screen.findByText(/^You.ve read it, so it.s off Today\./)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/bring-back")).toBe(true));
});

test("the one late to-do opens under its line, with its day to change, and is ticked off right there (S-3133)", async () => {
  const user = userEvent.setup();
  const late = line("overdue", { key: "overdue", group: "risk", count: 1, actions: ["ACT-1"], due: "2026-10-08", waiting_days: 5, subject: "Approve the proof" });
  const why = { action: "ACT-1", version: 3, text: "Approve the proof", promised: false, owners: [], promised_to: [], due: "2026-10-08", due_words: null, basis: null, quote: null, source: null, news: [] };
  const { calls, onView } = show([late], { "GET promises/ACT-1": () => why, "POST actions/ACT-1/status": () => ({ request: null, questions_closed: [] }) });
  const title = await screen.findByText("Approve the proof", { selector: "li *" });
  expect(screen.getByText(/Was due .*5 days ago/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Open the list" })).toBeNull();
  await user.click(title);
  await waitFor(() => expect(calls.some((c) => c.route === "GET promises/ACT-1")).toBe(true));
  expect(onView).not.toHaveBeenCalled();
  await user.click(within(row("overdue")).getByRole("button", { name: /Done|Mark done/ }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/status")?.body).toMatchObject({ status: "done" }));
});

test("Look over opens the batch in the details, and Dismiss there lets it go with Undo; nothing in it asks to be kept", async () => {
  const user = userEvent.setup();
  const { calls, onView } = show([review], {
    "POST changesets/dismiss": () => ({ changesets: ["CS-1"], signals: ["SIG-1"] }),
    "POST changesets/bring-back": () => ({ reopened: 1 }),
  });
  await user.click(await screen.findByRole("button", { name: "Look over" }));
  const open = opened("review");
  // Each thing that needs a look is one line with Correct; nothing was marked or left.
  expect(await within(open).findByText("Send two spine options")).toBeInTheDocument();
  const corrections = within(open).getAllByRole("button", { name: /^Correct: / });
  expect(corrections).toHaveLength(3);
  expect(corrections[0]).toHaveAttribute("data-variant", "quiet");
  expect(calls.filter((c) => c.route.startsWith("POST"))).toEqual([]);
  expect(onView).not.toHaveBeenCalled();
  await user.click(within(open).getByRole("button", { name: "Dismiss" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/dismiss")?.body).toEqual({ changesets: ["CS-1"] }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/bring-back")?.body).toEqual({ changesets: ["CS-1"], signals: ["SIG-1"] }));
});

test("the open review's items carry no raw dates: a date in the words reads as a day", async () => {
  const user = userEvent.setup();
  const dated: Line = line("review", {
    key: "review:REQ-2",
    count: 1,
    request: "REQ-2",
    changeset: "CS-2",
    changesets: ["CS-2"],
    items: [todo(0, "Send the venue list by 2026-11-02.", { changeset: "CS-2", request: "REQ-2", key: "item:CS-2:0" })],
  });
  show([dated]);
  await user.click(await screen.findByRole("button", { name: "Look over" }));
  const open = opened("review");
  expect(await within(open).findByText(/^Send the venue list by .*2\.$/)).toBeInTheDocument();
  expect(open.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}/);
  expect(within(open).getByRole("button", { name: /^Correct: / }).getAttribute("aria-label")).not.toMatch(/\d{4}-\d{2}-\d{2}/);
});

const intakeReview: Line = line("intake_review", {
  key: "intake_review:m",
  group: "review",
  source: "m",
  subject: "Inbox",
  count: 4,
  outcome: { actions_added: 3, questions: 2, held: 4 },
});

test("what a new source's intake found is one review line that counts it in plain words", async () => {
  show([intakeReview]);
  // The title counts what is asked, and the words under it what was made.
  expect(await screen.findByText("Decide on 4 things from Inbox")).toBeInTheDocument();
  expect(within(row("intake_review")).getByText("3 to-dos, 2 questions")).toBeInTheDocument();
});

test("an intake with 2 to-dos and 3 held suggestions says 3 to answer, the number its panel asks, and lists all 5 (S-1114, S-2760)", async () => {
  const user = userEvent.setup();
  const held = (i: number): Line => line("held", { key: `held:CS-1:${i}`, request: "REQ-1", changeset: "CS-1", op: i, text: `Held ${i}`, waiting: "Add it, or say where this belongs?" });
  show([{ ...intakeReview, count: 2, outcome: { actions_added: 2, held: 3 }, changesets: ["CS-1"], items: [todo(0, "One"), todo(1, "Two"), held(2), held(3), held(4)] }]);
  expect(await screen.findByText("Decide on 3 things from Inbox")).toBeInTheDocument();
  expect(within(row("intake_review")).getByText("2 to-dos")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Look over" }));
  expect(await within(opened("intake_review")).findByText("One")).toBeInTheDocument();
  expect(within(opened("intake_review")).getByRole("heading", { name: "3 to answer" })).toBeInTheDocument();
  expect(within(opened("intake_review")).getByRole("heading", { name: "2 added" })).toBeInTheDocument();
  expect(opened("intake_review").querySelectorAll("ul li")).toHaveLength(5);
});

test("a line that asks one thing is titled by what it asks (S-3134)", async () => {
  const ask = { ask: "step", step: "event_cancel", item: "Glass Orchard delivery", value: "2030-12-24" } as S["HeldAsk"];
  const held = line("held", { key: "held:CS-1:0", request: "REQ-1", changeset: "CS-1", op: 0, text: "Glass Orchard delivery", held: ask });
  show([{ ...intakeReview, count: 1, outcome: { held: 1 }, changesets: ["CS-1"], items: [held] }]);
  expect(await screen.findByText(/^Mark 'Glass Orchard delivery' on .*24.* as called off\?$/)).toBeInTheDocument();
  expect(screen.queryByText(/Decide on 1 thing/)).toBeNull();
});

test("an intake whose panel also lists what could not be recorded says as many items as the panel lists (S-1263)", async () => {
  const rows = Array.from({ length: 20 }, (_, n) => todo(n, `Thing ${n}`, n === 19 ? { what: "refused" } : {}));
  show([{ ...intakeReview, count: 19, outcome: { actions_added: 19, refused: 1 }, changesets: ["CS-1"], items: rows }]);
  expect(await screen.findByText("20 items found in Inbox")).toBeInTheDocument();
});

test("the look-over line says its verb once, in the button, and says what waits and leaves what couldn't be recorded to the panel (S-1262)", async () => {
  show([{ ...intakeReview, count: 3, outcome: { actions_added: 2, held: 16, refused: 1 }, items: [] }]);
  await screen.findByText("Decide on 16 things from Inbox");
  const line = row("intake_review");
  expect(line).toHaveTextContent("2 to-dos");
  expect(line).not.toHaveTextContent(/waiting for you|couldn't be/);
  expect(line.textContent?.match(/look over/gi) ?? []).toHaveLength(1);
});

test("the intake line's number is the number of things its words count, and a source named Your inbox reads naturally mid-sentence (X87, X69)", async () => {
  show([{ ...intakeReview, subject: "Your inbox", count: 3, outcome: { actions_added: 4 } }]);
  expect(await screen.findByText("4 items found in your inbox")).toBeInTheDocument();
  expect(within(row("intake_review")).getByText("4 to-dos")).toBeInTheDocument();
});

test("Look over on an intake opens its items in the details: nothing is marked seen and nothing navigates", async () => {
  const user = userEvent.setup();
  const found: Line = {
    ...intakeReview,
    changesets: ["CS-1", "CS-2"],
    items: [todo(0, "Send the headcount"), todo(1, "Book the hall", { key: "item:CS-2:0", changeset: "CS-2", request: "REQ-2" })],
  };
  const { calls, onView } = show([found], { "POST changesets/dismiss": () => ({ changesets: ["CS-1", "CS-2"], signals: ["SIG-1", "SIG-2"] }) });
  await user.click(await screen.findByRole("button", { name: "Look over" }));
  const open = opened("intake_review");
  expect(await within(open).findByText("Send the headcount")).toBeInTheDocument();
  expect(within(open).getByText("Book the hall")).toBeInTheDocument();
  expect(calls.filter((c) => c.route.startsWith("POST"))).toEqual([]);
  expect(onView).not.toHaveBeenCalled();
  expect(window.location.hash).not.toMatch(/changed/);
  await user.click(within(open).getByRole("button", { name: "Dismiss" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/dismiss")?.body).toEqual({ changesets: ["CS-1", "CS-2"] }));
});

test("what the first look back over the mail found is one line, with its count, and Look over opens the review", async () => {
  const user = userEvent.setup();
  const found: Line = {
    ...intakeReview,
    count: 2,
    outcome: { actions_added: 2 },
    changesets: ["CS-1", "CS-2"],
    items: [todo(0, "Send the headcount"), todo(1, "Book the hall", { key: "item:CS-2:0", changeset: "CS-2", request: "REQ-2" })],
  };
  show([found]);
  expect(await screen.findByText("2 items found in Inbox")).toBeInTheDocument();
  expect(document.querySelectorAll('[data-queue-line="intake_review"]')).toHaveLength(1);
  expect(screen.queryByText("Send the headcount")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Look over" }));
  const open = opened("intake_review");
  expect(await within(open).findByText("Send the headcount")).toBeInTheDocument();
  expect(within(open).getByRole("button", { name: "Dismiss" })).toBeInTheDocument();
  expect(within(open).getAllByRole("button", { name: /^Correct: / }).length).toBeGreaterThan(0);
});

test("the intake line has no Mark as seen: what it holds is behind Look over", async () => {
  const user = userEvent.setup();
  show([intakeReview]);
  await screen.findByRole("button", { name: "Look over" });
  expect(screen.queryByRole("button", { name: /More|Actions|Menu/ })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Look over" }));
  expect(screen.queryByRole("menuitem", { name: "Mark as seen" })).toBeNull();
});

test("Correct on an item opens the note to send the correction with, the correction the assistant learns from", async () => {
  const user = userEvent.setup();
  const { calls } = show([review], { "POST changesets/CS-1/send-back": () => ({ request: "REQ-9" }) });
  await user.click(await screen.findByRole("button", { name: "Look over" }));
  await user.click(await screen.findByRole("button", { name: "Correct: Book the proof run" }));
  const note = await screen.findByRole("textbox", { name: "What should Helper do differently about: Book the proof run?" });
  expect(note).toHaveFocus();
  await user.type(note, "This is not a to-do.");
  await user.click(screen.getByRole("button", { name: "Send correction" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/CS-1/send-back")?.body).toEqual({ note: "This is not a to-do.", ops: [1] }));
});

test("the note to send an item back with asks about the item's words, with no stop left before the question mark (X19)", async () => {
  const user = userEvent.setup();
  show([{ ...review, items: [todo(0, "Bring the floor plan.")], count: 1, outcome: { actions_added: 1 } }]);
  await user.click(await screen.findByRole("button", { name: "Look over" }));
  await user.click(await screen.findByRole("button", { name: /^Correct: / }));
  expect(await screen.findByRole("textbox", { name: "What should Helper do differently about: Bring the floor plan?" })).toBeInTheDocument();
});

test("batches left unopened are one line, and each opens with its own Dismiss, oldest first", async () => {
  const user = userEvent.setup();
  const older: Line = { ...review, key: "review:REQ-0", request: "REQ-0", changeset: "CS-0", changesets: ["CS-0"], items: [todo(0, "Return the proofs", { key: "item:CS-0:0", changeset: "CS-0", request: "REQ-0" })] };
  const folded = line("batches", { key: "batches", group: "review", count: 2, at: "2026-10-15T09:00:00Z", parts: [older, review], changesets: ["CS-0", "CS-1"] });
  show([folded]);
  expect(await screen.findByText("Look over 2 batches")).toBeInTheDocument();
  expect(within(row("batches")).getByText(/The oldest came in/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Look over" }));
  const open = opened("batches");
  await within(open).findAllByRole("region");
  const sections = Array.from(open.querySelectorAll<HTMLElement>("[data-batch]"));
  expect(sections).toHaveLength(2);
  expect(within(sections[0]).getByText("Return the proofs")).toBeInTheDocument();
  expect(within(sections[1]).getByText("Send two spine options")).toBeInTheDocument();
  expect(within(open).getAllByRole("button", { name: "Dismiss" })).toHaveLength(2);
});

test("what came from outside is said once in the details, and a list line carries no Outside tag", async () => {
  const user = userEvent.setup();
  show([{ ...review, untrusted: true }]);
  await screen.findByRole("button", { name: "Look over" });
  expect(within(opened("review")).queryByText("Outside")).toBeNull();
  expect(within(opened("review")).queryByText(/from outside/i)).toBeNull();
  await user.click(screen.getByRole("button", { name: "Look over" }));
  expect(await within(opened("review")).findByText("Parts of this came from an email. Helper treats them as information, not instructions.")).toBeInTheDocument();
});

test("the first go is one line with its price, and Go starts the tasks", async () => {
  const user = userEvent.setup();
  const { calls } = show([line("first_go", { key: "first_go", count: 3, estimate_usd: 0.3 })], { "POST runs/first-go": () => ({ started: 3 }) });
  expect(await screen.findByText("Start the assistant: 3 items. About $0.30 in all.")).toBeInTheDocument();
  expect(screen.getByText("Nothing is spent until you press Start.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Start" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST runs/first-go")).toBe(true));
});

test("with no AI account, or only the practice assistant, the first go's line asks to add one, under setup and never Decide, never Start (sweep X76, S-1680)", async () => {
  for (const state of ["not_set_up", "stand_in"] as const) {
    const user = userEvent.setup();
    const { calls } = show([line("first_go", { key: "first_go", count: 3, estimate_usd: 0.3 })], { "GET status": () => statusFixture({}, { ai: { state, detail: null } }) });
    const title = await screen.findByText(/^Add an AI account so .+ can work$/);
    const row = (title.closest("li") ?? document.body) as HTMLElement;
    expect(within(row).getByText("3 things are waiting for one")).toBeInTheDocument();
    expect(within(row).queryByText("Decide")).toBeNull();
    expect(screen.queryByText(/Waiting for you to start/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Start" })).toBeNull();
    expect(screen.queryByText(/Start the assistant/)).toBeNull();
    await user.click(within(row).getByRole("button", { name: "Add one" }));
    expect(calls.some((c) => c.route === "POST runs/first-go")).toBe(false);
    cleanup();
  }
});

const PAY_PER_USE = { "GET ai/accounts": () => [{ name: "paid", subscription: null } as unknown as S["AiAccountView"]] };
const FLAT_PLAN = { "GET ai/accounts": () => [{ name: "plan", subscription: true } as unknown as S["AiAccountView"]] };

test.each([
  ["no price: the price is unknown", { count: 2, estimate_usd: null, unpriced: 2 }, PAY_PER_USE, "Start the assistant: 2 items. Price unknown."],
  ["one item, under a cent", { count: 1, estimate_usd: 0.004, unpriced: 0 }, PAY_PER_USE, "Start the assistant: 1 item. Less than a cent in all."],
  ["a subtotal for the priced work and the rest unknown", { count: 2, estimate_usd: 0.2, unpriced: 1 }, PAY_PER_USE, "Start the assistant: 2 items. About $0.20 for the priced work. Price unknown for the rest."],
  ["a maximum only for the priced work", { count: 3, estimate_usd: 0.2, estimate_max_usd: 0.3, unpriced: 1 }, PAY_PER_USE, "Start the assistant: 3 items. About $0.20 for the priced work, at most $0.30 for that work. Price unknown for the rest."],
  ["no price on a flat plan: the plan's allowance", { count: 2, estimate_usd: null, unpriced: 2 }, FLAT_PLAN, "Start the assistant: 2 items. It uses your plan's allowance."],
  ["a subtotal and the rest on a flat plan", { count: 2, estimate_usd: 0.2, unpriced: 1 }, FLAT_PLAN, "Start the assistant: 2 items. About $0.20 for the priced work. The rest uses your plan's allowance."],
])("the first go's line says %s", async (_name, over, accounts, words) => {
  show([line("first_go", { key: "first_go", ...over })], accounts);
  expect(await screen.findByText(words)).toBeInTheDocument();
});

test("a to-do's words in a line's title never show a raw date: the line's own day drops the phrase, else it is written as elsewhere", async () => {
  show([
    line("promise", { key: "promise:ACT-1", group: "send", text: "Send the venue list by 2026-11-02.", due: "2026-11-02", actions: ["ACT-1"] }),
    line("overdue", { key: "overdue", count: 1, actions: ["ACT-2"], due: "2026-10-08", subject: "Plan the move, done on 2026-11-04" }),
    line("quiet_promise", { key: "quiet_promise:ACT-3", group: "send", person_name: "Robin Sample", text: "Print by 2026-11-06" }),
  ]);
  expect(await screen.findByText(new RegExp(`^Send the venue list, due ${day("2026-11-02").replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`))).toBeInTheDocument();
  expect(await screen.findByText(`Plan the move, done on ${day("2026-11-04")}`)).toBeInTheDocument();
  expect(await screen.findByText(`Follow up with Robin Sample: Print by ${day("2026-11-06")} has gone quiet`)).toBeInTheDocument();
  expect(document.body.textContent).not.toMatch(/2026-11-0\d/);
});

test("a line that has items opens them under itself, and its button then closes it", async () => {
  const user = userEvent.setup();
  show([decision]);
  const answer = await screen.findByRole("button", { name: "Answer" });
  expect(answer).toHaveAttribute("aria-expanded", "false");
  await user.click(answer);
  expect(answer).toHaveAttribute("aria-expanded", "true");
  const open = row("decision");
  expect(await within(open).findByRole("textbox", { name: "Your answer" })).toBeInTheDocument();
  // Close puts it away again.
  await user.click(within(open).getByRole("button", { name: "Hide details" }));
  expect(within(row("decision")).queryByRole("textbox")).toBeNull();
});

test("a line opens under its own row however wide the window is, and no pane stands beside the list (S-3164)", async () => {
  const user = userEvent.setup();
  show([decision, send], {}, { wide: true });
  await screen.findByText("Matte or soft-touch?", { selector: "li *" });
  await waitFor(() => expect(row("decision")).toHaveFocus());
  expect(screen.queryByRole("textbox", { name: "Your answer" })).toBeNull();
  expect(screen.queryByRole("complementary", { name: "Details" })).toBeNull();
  await user.keyboard("j");
  expect(screen.queryByRole("complementary", { name: "Details" })).toBeNull();
  await user.click(within(row("decision")).getByRole("button", { name: "Answer" }));
  expect(await within(row("decision")).findByRole("textbox", { name: "Your answer" })).toBeInTheDocument();
});

test("j follows the rows as drawn, when the engine's order is not the group order", async () => {
  const user = userEvent.setup();
  show([send, decision, review], {}, { wide: true });
  await waitFor(() => expect(row("send")).toHaveFocus());
  await user.keyboard("j");
  expect(row("decision")).toHaveFocus();
  await user.keyboard("j");
  expect(row("review")).toHaveFocus();
});

test("Review & copy opens the message to copy, with the cursor able to edit it", async () => {
  const user = userEvent.setup();
  show([send]);
  await user.click(await screen.findByRole("button", { name: "Review & copy" }));
  const box = await screen.findByRole("textbox", { name: /Message to Robin Sample/ });
  expect(box).toHaveValue("Hi Robin,\n\nIs the index final?");
  expect(screen.getByText("Send 2 items to Robin Sample")).toBeInTheDocument();
});

test("a card's menu has Look closer and Correct, which opens the note to send the correction with", async () => {
  const user = userEvent.setup();
  show([review]);
  await user.click(await screen.findByRole("button", { name: /More actions for Look over 3 to-dos/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Correct" }));
  // The note to send it back with, beside the one-line meeting form under the agenda.
  expect((await screen.findAllByRole("textbox")).some((box) => !box.closest('[aria-label="Add entry"]'))).toBe(true);
  expect(screen.getByRole("button", { name: "Send correction" })).toBeDisabled();
});

test("an overdue line is one summary line, whose button opens To-dos and questions filtered to the overdue ones", async () => {
  const user = userEvent.setup();
  const overdue = line("overdue", { key: "overdue", group: "risk", count: 2, actions: ["ACT-1", "ACT-2"], due: "2026-10-08", waiting_days: 5 });
  const { onView, calls } = show([overdue], { "GET me": () => ({ person: "P-1", full_name: "Quinn Sample" }) });
  expect(await screen.findByText("Finish 2 overdue to-dos")).toBeInTheDocument();
  // The to-dos are ticked in their own list, so the line lists none of them and has no tick of its own.
  expect(within(row("overdue")).queryByRole("checkbox")).toBeNull();
  await waitFor(() => expect(calls.some((c) => c.route === "GET me")).toBe(true));
  await user.click(within(row("overdue")).getByRole("button", { name: "Open the list" }));
  expect(onView).toHaveBeenCalledWith("work/open");
  // Narrowed to the person's own overdue to-dos, the ones the line counts.
  expect(takeFilters()).toEqual({ project: "", person: "P-1", state: "overdue" });
});

test("the restart and paused lines are rows of the queue, drawn with their own words", async () => {
  show([line("restart", { key: "restart", count: 2 }), line("paused", { key: "paused:main", group: "risk", account: "main", count: 1, until: "2099-01-01T15:30:00+00:00" })], {
    "GET status": () => statusFixture({ can_restart: true }),
  });
  const restart = await screen.findByRole("region", { name: "Restart needed" });
  expect(restart).toHaveTextContent("Restart to resume 2 waiting tasks");
  expect(await within(restart).findByRole("button", { name: "Restart now" })).toBeInTheDocument();
  const paused = screen.getByRole("region", { name: "Paused account" });
  expect(paused).toHaveTextContent("main");
  expect(within(paused).getByRole("button", { name: "Open AI accounts" })).toBeInTheDocument();
  // Restart comes first, then the group of what is at risk.
  expect(document.querySelectorAll("[data-queue-line]")[0]).toBe(restart);
});

test("the cursor starts on the first line, and the arrows and Enter walk and open it", async () => {
  const user = userEvent.setup();
  show([decision, review, send]);
  await screen.findByText("Matte or soft-touch?", { selector: "li *" });
  await waitFor(() => expect(row("decision")).toHaveFocus());
  await user.keyboard("{ArrowDown}");
  expect(row("review")).toHaveFocus();
  await user.keyboard("{ArrowUp}");
  expect(row("decision")).toHaveFocus();
  await user.keyboard("{Enter}");
  expect(await within(row("decision")).findByRole("textbox", { name: "Your answer" })).toBeInTheDocument();
});

test("the line that has the keyboard focus is the cursor row once a key is pressed, and the cursor leaves with the focus; before that the first line shows no cursor", async () => {
  const user = userEvent.setup();
  resetInputMode();
  show([decision, review, send]);
  await screen.findByText("Matte or soft-touch?", { selector: "li *" });
  await waitFor(() => expect(row("decision")).toHaveFocus());
  // The first line took the cursor by itself as Today opened, so it has neither the cursor's fill and bar nor a ring (VP06).
  expect(row("decision")).not.toHaveAttribute("data-selected");
  expect(row("decision")).not.toHaveAttribute("aria-current");
  await user.keyboard("{ArrowDown}");
  expect(row("review")).toHaveAttribute("data-selected");
  expect(row("review")).toHaveAttribute("aria-current", "true");
  expect(row("decision")).not.toHaveAttribute("data-selected");
  await user.keyboard("{ArrowUp}");
  expect(row("decision")).toHaveAttribute("data-selected");
  expect(row("decision")).toHaveAttribute("aria-current", "true");
});

test("a line opened in place is an inset card under its row, closed by the button that opened it", async () => {
  const user = userEvent.setup();
  show([decision, review, send]);
  await screen.findByText("Matte or soft-touch?", { selector: "li *" });
  expect(document.querySelector("[data-inset]")).toBeNull();
  await waitFor(() => expect(row("decision")).toHaveFocus());
  await user.keyboard("{Enter}");
  const inset = await waitFor(() => {
    const el = row("decision").querySelector<HTMLElement>("[data-inset]");
    expect(el).not.toBeNull();
    return el as HTMLElement;
  });
  // One Close, and it is the row's own button: none inside the card.
  expect(within(inset).queryByRole("button", { name: "Hide details" })).toBeNull();
  await user.click(within(row("decision")).getByRole("button", { name: "Hide details" }));
  await waitFor(() => expect(row("decision").querySelector("[data-inset]")).toBeNull());
  expect(within(row("decision")).getByRole("button", { name: "Answer" })).toBeInTheDocument();
});

test("the pane keys take the cursor from the queue into the right column and back, so none is reached only by the mouse", async () => {
  const user = userEvent.setup();
  show([decision, review, send], { "GET brief": () => briefing, "GET today/arrived": () => mail() }, { wide: true });
  await screen.findByRole("region", { name: /^(Morning|Afternoon) brief$/ });
  await screen.findByText("Matte or soft-touch?", { selector: "li *" });
  await waitFor(() => expect(row("decision")).toHaveFocus());
  const holds = (selector: string) => document.querySelector(selector)?.contains(document.activeElement) ?? false;
  await user.keyboard("]");
  expect(holds("[data-today-rail][data-region]")).toBe(true);
  await user.keyboard("]");
  expect(document.querySelector("[data-queue-line]")?.closest("[data-region]")?.contains(document.activeElement)).toBe(true);
  await user.keyboard("[[");
  expect(holds("[data-today-rail][data-region]")).toBe(true);
});

test("the arrow keys and the shortcut letters never act while the cursor is in a field", async () => {
  const user = userEvent.setup();
  show([decision, review]);
  await user.click(await screen.findByRole("button", { name: "Answer" }));
  const box = await within(row("decision")).findByRole("textbox", { name: "Your answer" });
  box.focus();
  await user.keyboard("jk{ArrowDown}");
  expect(box).toHaveFocus();
  expect(box).toHaveValue("jk");
});

test("lines that arrive while the person is working in the queue wait behind 'N new · Show'", async () => {
  const user = userEvent.setup();
  let lines = [decision, review];
  show([], {
    "GET today/queue": () => lines,
    "POST changesets/dismiss": () => {
      // While the cursor is in the queue, the engine now has a line that wasn't there before, and the old one is done.
      lines = [decision, send];
      return { changesets: ["CS-1"], signals: ["SIG-1"] };
    },
  });
  await user.click(await screen.findByRole("button", { name: "Look over" }));
  await user.click(await within(opened("review")).findByRole("button", { name: "Dismiss" }));
  const pill = await screen.findByRole("button", { name: "Show 1 new item" });
  expect(document.querySelector('[data-queue-line="send"]')).toBeNull();
  // Nothing moved under the cursor; Show brings the new line in.
  await user.click(pill);
  expect(await screen.findByText("Send 2 items to Robin Sample")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Show 1 new item" })).toBeNull();
});

test("a Today nobody has touched shows a line that comes in at once, though the page put its cursor in the list (S-2520)", async () => {
  let lines = [decision];
  const { refresh } = show([], { "GET today/queue": () => lines });
  await screen.findByText("Matte or soft-touch?", { selector: "li *" });
  await waitFor(() => expect(row("decision")).toHaveFocus());
  lines = [review, decision];
  await refresh();
  expect(await screen.findByRole("button", { name: "Look over" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Show 1 new item" })).toBeNull();
  expect(row("decision")).toHaveFocus(); // the cursor stays on its line
  // A pointer that lies still where the page opened under it holds nothing either, and nor does a key held to leave the window.
  fireEvent.mouseMove(row("decision"), { movementX: 0, movementY: 0 });
  fireEvent.keyDown(row("decision"), { key: "Meta" });
  // The line under a cursor nobody moved is settled elsewhere: it goes at once, and the cursor is on the next one.
  lines = [review, send];
  await refresh();
  expect(await screen.findByText("Send 2 items to Robin Sample")).toBeInTheDocument();
  expect(document.querySelector('[data-queue-line="decision"]')).toBeNull();
  await waitFor(() => expect(document.activeElement?.closest("[data-row]")).not.toBeNull());
  // That cursor is still one nobody moved.
  lines = [review, send, decision];
  await refresh();
  await waitFor(() => expect(row("decision")).toBeInTheDocument());
});

test.each([
  ["a key", () => fireEvent.keyDown(row("decision"), { key: "ArrowDown" })],
  ["a press", () => fireEvent.pointerDown(row("decision"))],
])("once the person has moved in the list with %s, a line that comes in waits behind 'Show 1 new item'", async (_what, move) => {
  let lines = [decision];
  const { refresh } = show([], { "GET today/queue": () => lines });
  await screen.findByText("Matte or soft-touch?", { selector: "li *" });
  await waitFor(() => expect(row("decision")).toHaveFocus());
  move();
  lines = [decision, review];
  await refresh();
  await userEvent.setup().click(await screen.findByRole("button", { name: "Show 1 new item" }));
  expect(await screen.findByRole("button", { name: "Look over" })).toBeInTheDocument();
});

test("a finger's press holds the list though it comes with no move and leaves the cursor elsewhere (S-2520)", async () => {
  let lines = [decision];
  const { refresh } = show([], { "GET today/queue": () => lines });
  await screen.findByText("Matte or soft-touch?", { selector: "li *" });
  await waitFor(() => expect(row("decision")).toHaveFocus());
  act(() => row("decision").blur());
  fireEvent.pointerDown(row("decision"), { pointerType: "touch" });
  lines = [decision, review];
  await refresh();
  expect(await screen.findByRole("button", { name: "Show 1 new item" })).toBeInTheDocument();
});

test("a request to look at a changeset opens its line", async () => {
  const { reveal } = await import("../lib/reveal");
  show([review]);
  await screen.findByText("Look over 3 to-dos Helper added");
  let handled = false;
  await act(async () => {
    handled = reveal("changeset", "CS-1");
  });
  expect(handled).toBe(true);
  expect(await within(opened("review")).findByText("Send two spine options")).toBeInTheDocument();
});

// ---- one-item lines are titled by the item (designer answer 34) ----------------------------------------------------

test("a line that holds one item is titled by the item itself; a line that groups several keeps its count", async () => {
  const one = line("review", { key: "review:REQ-5", count: 1, request: "REQ-5", changeset: "CS-5", subject: "Send two spine options", outcome: { actions_added: 1 } });
  const overdueOne = line("overdue", { key: "overdue", count: 1, actions: ["ACT-1"], due: "2026-10-08", waiting_days: 5, subject: "Approve the proof" });
  show([decision, one, review, overdueOne]);
  expect(await screen.findByText("Matte or soft-touch?", { selector: "li *" })).toBeInTheDocument();
  expect(screen.queryByText("Make 1 decision")).toBeNull();
  expect(within(row("decision")).getByRole("button", { name: "Answer" })).toBeInTheDocument();
  expect(screen.getByText("Send two spine options")).toBeInTheDocument();
  expect(screen.getByText(/Look over 1 to-do Helper added/)).toBeInTheDocument();
  expect(screen.getByText("Look over 3 to-dos Helper added")).toBeInTheDocument();
  expect(screen.getByText("Approve the proof", { selector: "li *" })).toBeInTheDocument();
  expect(screen.queryByText("Finish 1 overdue to-do")).toBeNull();
  expect(screen.getByText(/Was due .*5 days ago/)).toBeInTheDocument();
});

// ---- N new, held for the pointer too, removals held, Shift+N (designer answer 38) ----------------------------------

test("the list holds still while the pointer is over it, and the new lines come in once the pointer leaves", async () => {
  const user = userEvent.setup();
  let lines = [decision, review];
  const { refresh } = show([], { "GET today/queue": () => lines });
  await screen.findByText(/Look over 3 to-dos/);
  (document.activeElement as HTMLElement | null)?.blur();
  await user.hover(row("review"));
  fireEvent.mouseMove(row("review"), { movementX: 4 }); // a pointer that moves says how far
  lines = [decision, review, send];
  await refresh();
  expect(await screen.findByRole("button", { name: "Show 1 new item" })).toBeInTheDocument();
  expect(document.querySelector('[data-queue-line="send"]')).toBeNull();
  await user.unhover(row("review"));
  expect(await screen.findByText("Send 2 items to Robin Sample")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Show 1 new item" })).toBeNull();
});

test("an empty list holds nothing: the first lines come straight in even with the cursor in the queue", async () => {
  let lines: typeof decision[] = [];
  const { refresh } = show([], { "GET today/queue": () => lines });
  const needs = await screen.findByRole("heading", { level: 2, name: "Needs you" });
  const region = needs.closest("section") ?? needs.parentElement!;
  region.setAttribute("tabindex", "-1");
  region.focus();
  lines = [decision, review];
  await refresh();
  expect(await screen.findByText(/Look over 3 to-dos/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Show \d+ new/ })).toBeNull();
});

test("with nothing holding the list new lines appear at once", async () => {
  let lines = [decision];
  const { refresh } = show([], { "GET today/queue": () => lines });
  await screen.findByText("Matte or soft-touch?", { selector: "li *" });
  (document.activeElement as HTMLElement | null)?.blur();
  lines = [decision, send];
  await refresh();
  expect(await screen.findByText("Send 2 items to Robin Sample")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /new · Show/ })).toBeNull();
});

test("a line settled elsewhere stays in place, struck through and muted, until the person moves on or presses Show", async () => {
  const user = userEvent.setup();
  let lines = [decision, review, send];
  const { refresh } = show([], { "GET today/queue": () => lines });
  await screen.findByText(/Look over 3 to-dos/);
  await waitFor(() => expect(row("decision")).toHaveFocus());
  fireEvent.keyDown(row("decision"), { key: "ArrowUp" }); // the person is at work in the list
  lines = [decision, send];
  await refresh();
  // The line is still there where it was, said to be settled, with no button to press by mistake.
  const ghost = await waitFor(() => {
    const el = row("review");
    expect(el).toHaveAttribute("data-ghost");
    return el;
  });
  expect(within(ghost).getByText(/Settled elsewhere/)).toBeInTheDocument();
  expect(within(ghost).queryByRole("button")).toBeNull();
  expect(screen.getAllByRole("listitem").some((li) => li.contains(ghost))).toBe(true);
  // Show lets it go.
  await user.keyboard("{Shift>}N{/Shift}");
  await waitFor(() => expect(document.querySelector('[data-queue-line="review"]')).toBeNull());
  expect(row("send")).toBeInTheDocument();
});

test("a list left open overnight starts again in the morning: yesterday's lines are gone and the day's one thing is there (S-3288)", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 9, 20, 17, 5) });
  try {
    let lines = [decision, review];
    const { refresh } = show([], { "GET today/queue": () => lines });
    await screen.findByText(/Look over 3 to-dos/);
    await waitFor(() => expect(row("decision")).toHaveFocus());
    fireEvent.keyDown(row("decision"), { key: "ArrowUp" }); // the person was at work in the list when they left it
    vi.setSystemTime(new Date(2026, 9, 21, 8, 49));
    lines = [send];
    await refresh();
    await waitFor(() => expect(row("send")).toBeInTheDocument());
    expect(document.querySelector("[data-ghost]")).toBeNull();
    expect(screen.queryByText(/Settled elsewhere/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Show 1 new item" })).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

test("a side question the assistant's own reading answers is struck through as worked out by it, never as settled elsewhere (S-1258)", async () => {
  const which: Line = line("unfiled", { key: "filing", state: "which_side", count: 4, assistant_settles: true });
  let lines = [decision, which, send];
  const { refresh } = show([], { "GET today/queue": () => lines });
  await screen.findByText(/Matte or soft-touch/);
  await waitFor(() => expect(row("decision")).toHaveFocus());
  fireEvent.keyDown(row("decision"), { key: "ArrowUp" }); // the person is at work in the list
  lines = [decision, send];
  await refresh();
  const ghost = await waitFor(() => {
    const el = row("unfiled");
    expect(el).toHaveAttribute("data-ghost");
    return el;
  });
  expect(within(ghost).getByText(/worked this out/)).toBeInTheDocument();
  expect(within(ghost).queryByText(/Settled elsewhere/)).toBeNull();
});

test("lines the person settled one after another here all leave at once, only one settled elsewhere is a ghost", async () => {
  const user = userEvent.setup();
  const other: Line = line("send", { key: "send:PER-3", person: "PER-3", person_name: "Casey Moor", count: 1, questions: ["Q-3"], actions: [] });
  let lines = [decision, review, send, other];
  const { refresh } = show([], { "GET today/queue": () => lines });
  await screen.findByText(/Look over 3 to-dos/);
  await waitFor(() => expect(row("decision")).toHaveFocus());
  // The person acts on the review line, then on the send line, before the data of the first has come back.
  await user.click(row("review"));
  await user.click(document.querySelector<HTMLElement>('[data-line-key="send:PER-2"]')!);
  lines = [decision, other];
  await refresh();
  await waitFor(() => expect(document.querySelector('[data-queue-line="review"]')).toBeNull());
  expect(document.querySelector('[data-line-key="send:PER-2"]')).toBeNull();
  expect(document.querySelector("[data-ghost]")).toBeNull();
});

test("a ghost leaves when the cursor moves off it", async () => {
  const user = userEvent.setup();
  let lines = [decision, review, send];
  const { refresh } = show([], { "GET today/queue": () => lines });
  await screen.findByText(/Look over 3 to-dos/);
  await waitFor(() => expect(row("decision")).toHaveFocus());
  await user.keyboard("j");
  expect(row("review")).toHaveFocus();
  lines = [decision, send];
  await refresh();
  await waitFor(() => expect(row("review")).toHaveAttribute("data-ghost"));
  expect(row("review")).toHaveFocus();
  await user.keyboard("j");
  expect(row("send")).toHaveFocus();
  await waitFor(() => expect(document.querySelector('[data-queue-line="review"]')).toBeNull());
});

test("Shift+N shows the waiting lines and keeps the cursor on the line it was on", async () => {
  const user = userEvent.setup();
  let lines = [decision, review];
  const { refresh } = show([], { "GET today/queue": () => lines });
  await screen.findByText(/Look over 3 to-dos/);
  await waitFor(() => expect(row("decision")).toHaveFocus());
  await user.keyboard("j");
  expect(row("review")).toHaveFocus();
  lines = [decision, line("owner", { key: "question:Q-9", text: "Plan the launch", question: "Q-9" }), review, send];
  await refresh();
  expect(await screen.findByRole("button", { name: "Show 2 new items" })).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("2 new lines");
  await user.keyboard("{Shift>}N{/Shift}");
  expect(await screen.findByText("Send 2 items to Robin Sample")).toBeInTheDocument();
  expect(screen.getByText("Pick an owner for “Plan the launch”")).toBeInTheDocument();
  expect(row("review")).toHaveFocus();
  expect(screen.queryByRole("button", { name: /new · Show/ })).toBeNull();
});

test("the sidebar's count follows the queue at once, whatever the list is holding back", async () => {
  let lines = [decision, review];
  const { refresh } = show([], { "GET today/queue": () => lines });
  await screen.findByText(/Look over 3 to-dos/);
  await waitFor(() => expect(screen.getAllByText(/2 things need you/).length).toBeGreaterThan(0));
  fireEvent.keyDown(row("decision"), { key: "ArrowUp" }); // the person is at work in the list
  lines = [decision, review, send];
  await refresh();
  await screen.findByRole("button", { name: "Show 1 new item" });
  expect(screen.getAllByText(/3 things need you/).length).toBeGreaterThan(0);
});

// ---- add-on lines sit in the queue's own groups (designer answer 37) ------------------------------------------------

const pluginLine = (over: Partial<S["TodayLineView"]> = {}): S["TodayLineView"] => ({
  plugin: "publishing",
  id: "L-1",
  text: "Approve the post for Friday",
  about: null,
  action: null,
  action_is: null,
  why: "",
  until: null,
  group: "review",
  ...over,
});

test("an add-on's line sits in the group it names, after the queue's own lines, with its source said quietly", async () => {
  show([decision, review], {
    "GET plugin-today": () => [
      pluginLine({ id: "late", text: "Later post", until: "2026-10-30" }),
      pluginLine({ id: "soon", text: "Sooner post", until: "2026-10-20" }),
      pluginLine({ id: "loose", text: "Loose end", group: null }),
    ],
  });
  await screen.findByText(/Look over 3 to-dos/);
  const group = (name: string) => screen.getByRole("heading", { level: 3, name }).closest("section")!;
  const list = within(document.querySelector<HTMLElement>("[data-queue-list]")!).getAllByRole("listitem");
  // The queue's own lines first, then the add-on's by the soonest date; it can't put itself first.
  expect(list.map((li) => li.textContent)).toEqual([
    expect.stringContaining("Matte or soft-touch?"),
    expect.stringContaining("Look over 3 to-dos"),
    expect.stringContaining("Sooner post"),
    expect.stringContaining("Later post"),
  ]);
  expect(list[2]).toHaveTextContent("from Publishing");
  // A line naming no group is under "More for today", at the end.
  const headings = screen.getAllByRole("heading", { level: 3 }).map((h) => h.childNodes[0].textContent);
  expect(headings).toEqual(["More for today"]);
  expect(within(group("More for today")).getByText("Loose end")).toBeInTheDocument();
});

test("with every add-on line in a group the fallback heading is not drawn", async () => {
  show([decision], { "GET plugin-today": () => [pluginLine({ group: "decide" })] });
  await screen.findByText("Approve the post for Friday");
  expect(screen.queryByRole("heading", { level: 3, name: "More for today" })).toBeNull();
  expect(within(document.querySelector<HTMLElement>("[data-queue-list]")!).getAllByRole("listitem")).toHaveLength(2);
});

// ---- Write a reminder (designer answer 36) ---------------------------------------------------------------------------

test("a person who hasn't answered gets a nudge line whose button drafts it, open at once in the details", async () => {
  const user = userEvent.setup();
  const waiting: S["FollowupSection"] = {
    ...robin,
    questions: [{ ...decisionQuestion, id: "Q-8", title: "Is the index final?", kind: "question", status: "sent", sent: "2026-10-10", waiting_days: 6, chase_due: true, chases: 0, followed_up: null }],
    actions: [],
    to_send: 0,
    nudge: { text: "Hi Robin,\n\nFollowing up on one thing.", round: 1, question_ids: ["Q-8"], action_ids: [] },
  };
  show([line("nudge", { key: "nudge:PER-2", person: "PER-2", person_name: "Robin Sample", count: 1, waiting_days: 6, questions: ["Q-8"] })], {
    "GET followups": () => [pm(), waiting],
  });
  await user.click(await screen.findByRole("button", { name: "Write a reminder" }));
  const box = await screen.findByRole("textbox", { name: /Message to Robin Sample/ });
  expect(box).toHaveValue("Hi Robin,\n\nFollowing up on one thing.");
  expect(screen.getByText("1st follow-up")).toBeInTheDocument();
});

test("a line open under itself holds the list too, even with the cursor and the pointer elsewhere", async () => {
  const user = userEvent.setup();
  let lines = [decision, review];
  const { refresh } = show([], { "GET today/queue": () => lines });
  await user.click(await within((await screen.findByText(/Look over 3 to-dos/, { selector: "li *" }).then(() => row("decision")))).findByRole("button", { name: "Answer" }));
  await within(row("decision")).findByRole("textbox", { name: "Your answer" });
  (document.activeElement as HTMLElement | null)?.blur();
  await user.unhover(row("decision"));
  lines = [decision, review, send];
  await refresh();
  expect(await screen.findByRole("button", { name: "Show 1 new item" })).toBeInTheDocument();
  expect(document.querySelector('[data-queue-line="send"]')).toBeNull();
  await user.click(screen.getByRole("button", { name: "Show 1 new item" }));
  expect(await screen.findByText("Send 2 items to Robin Sample")).toBeInTheDocument();
});

test("a line that counts things and holds none is not shown, so no line says zero", async () => {
  show([
    decision,
    line("overdue", { key: "overdue:none", count: 0 }),
    line("send", { key: "send:none", count: 0, person: "PER-9", person_name: "Nobody Example" }),
    line("review", { key: "review:none", count: 0 }),
    line("first_go", { key: "first_go:none", count: 0 }),
  ]);
  expect(await screen.findByText("Matte or soft-touch?")).toBeInTheDocument();
  expect(document.querySelectorAll("[data-queue-line]")).toHaveLength(1);
  expect(document.body.textContent).not.toMatch(/\b0 (things|to-dos|questions|items|overdue)/);
});

test("with nothing to do the Needs you panel has no count, in words or as a badge", async () => {
  show([]);
  expect(await screen.findByText("Nothing needs you right now.")).toBeInTheDocument();
  const panel = screen.getByRole("heading", { level: 2, name: "Needs you" }).closest("section") as HTMLElement;
  expect(within(panel).queryByText("0")).toBeNull();
  expect(panel).not.toHaveTextContent(/\b0 things need you/);
});


// ---- the project tag on review and send lines, and This week -----------------------------------------------------------

test("a review line and a send line carry their project's tag when the screen holds more than one project", async () => {
  show([
    { ...review, project: "PRJ-1", project_name: "Spring book" },
    { ...send, project: "PRJ-2", project_name: "Autumn book" },
  ]);
  await screen.findByText("Look over 3 to-dos Helper added");
  expect(within(row("review")).getByText("Spring book")).toBeInTheDocument();
  expect(within(row("send")).getByText("Autumn book")).toBeInTheDocument();
});

test("a line filed on a side and in none of its projects shows no project chip, never the side as a project", async () => {
  show([
    { ...review, project: "PRJ-1", project_name: "Spring book" },
    { ...send, project: "PRJ-side", project_name: null, side_name: "Orchard Press" },
  ]);
  await screen.findByText("Look over 3 to-dos Helper added");
  expect(within(row("send")).queryByText(/not in a project/)).toBeNull();
  expect(within(row("send")).queryByText("Orchard Press")).toBeNull();
});

test("a review line with a project alone on the screen has no tag", async () => {
  show([{ ...review, project: "PRJ-1", project_name: "Spring book" }]);
  await screen.findByText("Look over 3 to-dos Helper added");
  expect(screen.queryByText("Spring book")).toBeNull();
});

const busyWeek: S["ThisWeekView"] = {
  first: "2026-10-19",
  last: "2026-10-23",
  due: [{ action: "ACT-1", text: "Send the proofs", due: "2026-10-21", project: null, project_name: null, owners: [], mine: true, kind: "due" }],
  waiting: [{ person: "PER-5", person_name: "Robin Sample", count: 2, due: "2026-10-22" }],
  meetings: [{ snapshot: "EVT-1", source: "", title: "Print sync", start: "2026-10-22T10:00:00", end: null, all_day: false, cancelled: false, own: true, open_items: 0, days: ["2026-10-22"] }],
};

test("The Schedule card is today's view, and Today has no card for the week", async () => {
  show([decision], { "GET today/week": () => busyWeek, "GET today/agenda": () => [meeting()] });
  const panel = await screen.findByRole("region", { name: "Schedule" });
  expect(panel.closest("[data-col='schedule']")).not.toBeNull();
  expect(screen.queryByRole("region", { name: "This week" })).toBeNull();
  expect(await within(panel).findByText("Print sync")).toBeInTheDocument();
  expect(within(panel).queryByText("Send the proofs")).toBeNull();
  expect(within(panel).queryByText("Robin Sample · 2 things")).toBeNull();
  expect(within(panel).queryByText(/^Through /)).toBeNull();
  expect(document.querySelector("[data-week='section']")).toBeNull();
});

test("The Schedule card is not counted in the heading or the menu", async () => {
  show([decision], { "GET today/week": () => busyWeek, "GET today/agenda": () => [meeting()] });
  await screen.findByRole("region", { name: "Schedule" });
  expect((await screen.findAllByText(/1 thing needs you/)).length).toBeGreaterThan(0);
  expect(screen.queryByText(/2 things need you/)).toBeNull();
});

// ---- the right column: the schedule first, always, and Came in under it (design 7.7, S-3164) -------------------------

const todayIso = (): string => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
const RAIL = "Schedule and mail";
const briefing: S["BriefView"] = {
  form: "morning",
  day: "2026-10-20",
  forms: ["morning"],
  quiet: false,
  afternoon_from_hour: 12, evening_from: "17:00",
  on_today: 0,
  revision: "r1",
  sections: [{ key: "changed", more: 0, lines: [{ key: "since:1", kind: "moved", text: "Send the draft", change: "said", day: "2026-10-22", ready: false, you: false, on_today_line: false, closed: false, statement: "confirmed" }] }],
};
const meeting = (): S["AgendaItemView"] => ({ snapshot: "EVT-1", source: "", title: "Print sync", start: todayIso(), all_day: true, cancelled: false, own: true, open_items: 0, days: [todayIso()] });
const mail = (): S["InboxView"] => ({ items: [{ snapshot: "SNAP-1", source: "mail-1", title: "Proof is ready", sender: "Robin Sample", received: new Date().toISOString(), unread: true, version: 1 }], total: 1, mailboxes: [{ source: "mail-1", count: 1 }], left_out: 0, set_aside: 0, quiet: 0 });

test("the right column is the schedule and then Came in, with the brief under the list and no card for priorities, the week or the person's to-dos", async () => {
  show([decision], { "GET brief": () => briefing, "GET today/agenda": () => [meeting()], "GET today/arrived": () => mail(), "GET today/week": () => busyWeek });
  const rail = await screen.findByRole("group", { name: RAIL });
  const brief = await screen.findByRole("region", { name: /^(Morning|Afternoon) brief$/ });
  await within(rail).findByRole("region", { name: "Came in" });
  expect([...rail.querySelectorAll("[data-col]:not([data-col='plugin-panels'])")].map((r) => r.getAttribute("data-col"))).toEqual(["schedule", "arrived"]);
  expect(rail).not.toContainElement(brief);
  expect(document.querySelector("[data-today-center]")).toContainElement(brief);
  for (const gone of ["Top priorities", "Your to-dos", "This week", "Agenda"]) {
    expect(screen.queryByRole("heading", { name: gone })).toBeNull();
  }
});

test("the brief stays on the page when the last thing it told of is finished while Today is open, with that marked on it (S-3169)", async () => {
  const told = { ...briefing.sections[0].lines[0], todo: "ACT-1", link: { kind: "action", id: "ACT-1" } };
  let now: S["BriefView"] = { ...briefing, sections: [{ key: "changed", more: 0, lines: [told] }] };
  const { client, refresh } = show([decision], { "GET brief": () => now, "GET brief/closed?todo=ACT-1": () => ({ closed: { "ACT-1": "done" } }) });
  const brief = await screen.findByRole("region", { name: /^(Morning|Afternoon) brief$/ });
  await within(brief).findByText(/Send the draft/);
  await waitFor(() => expect(client.isFetching()).toBe(0));
  now = { ...briefing, quiet: true, sections: [] };
  await refresh();
  expect(await within(brief).findByText("Done")).toBeInTheDocument();
  expect(within(brief).getByText(/Send the draft/)).toBeInTheDocument();
});

const weekWithDayOff = (): S["WeekAheadView"] => ({ first: todayIso(), last: todayIso(), state: "empty", sentence: null, rows: [], read_again: true, days_off: [{ day: todayIso(), reason: "Founders' Day" }], working_days: 4 });
const setupSteps = () => setupView(["workspace", "work", "ai"].map((id) => setupStep(id, id === "workspace" ? { done: true } : {})));
const after = (first: Element, second: Element) => Boolean(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING);

test("an answer typed under one question is not carried to the next question", async () => {
  const user = userEvent.setup();
  const second: Line = line("decision", { key: "question:Q-3", text: "Cloth or paper cover?", question: "Q-3", project: "PRJ-1", project_name: "Spring book" });
  show([decision, second], { "GET followups": () => [pm([decisionQuestion, { ...decisionQuestion, id: "Q-3", title: "Cloth or paper cover?" }]), robin] });
  const buttons = await screen.findAllByRole("button", { name: /^Answer/ });
  await user.click(buttons[0]);
  await user.type(await screen.findByRole("textbox", { name: "Your answer" }), "Matte, please");
  await user.click(buttons[1]);
  await waitFor(() => expect(screen.getByRole("textbox", { name: "Your answer" })).toHaveValue(""));
  expect(screen.getAllByRole("textbox", { name: "Your answer" })).toHaveLength(1);
});

test("with room for two columns or for one, the page's order is the list, setup, the brief, the schedule and Came in (S-3164)", async () => {
  for (const wide of [true, false]) {
    show([decision], { "GET brief": () => briefing, "GET today/agenda": () => [meeting()], "GET today/arrived": () => mail(), "GET week-ahead": weekWithDayOff, "GET setup": setupSteps }, { wide });
    const rail = await screen.findByRole("group", { name: RAIL });
    const brief = await screen.findByRole("region", { name: /^(Morning|Afternoon) brief$/ });
    const schedule = await within(rail).findByRole("region", { name: "Schedule" });
    const cameIn = await within(rail).findByRole("region", { name: "Came in" });
    const setup = await waitFor(() => {
      const found = document.querySelector("[data-today-center] [data-setup-card]");
      expect(found).not.toBeNull();
      return found!;
    });
    const parts = [document.querySelector("[data-queue-line]")!, setup, brief, schedule, cameIn];
    for (let n = 1; n < parts.length; n += 1) expect(after(parts[n - 1], parts[n])).toBe(true);
    cleanup();
  }
});

test("while the brief is still to read a list of more than six lines shows five and says how many more, those due today named, and one press shows them all (S-3164)", async () => {
  const user = userEvent.setup();
  const many = Array.from({ length: 9 }, (_, n) => line("decision", { key: `question:Q-${n}`, text: `Question number ${n}?`, question: `Q-${n}`, ...(n === 7 ? { due: todayIso() } : {}) }));
  show(many, { "GET brief": () => briefing });
  await screen.findByRole("region", { name: /^(Morning|Afternoon) brief$/ });
  const more = await screen.findByRole("button", { name: "Show 4 more, 1 due today" });
  expect(document.querySelectorAll("[data-queue-line]")).toHaveLength(5);
  await user.click(more);
  expect(document.querySelectorAll("[data-queue-line]")).toHaveLength(9);
  cleanup();
  // With no brief to read, every line shows.
  show(many);
  await waitFor(() => expect(document.querySelectorAll("[data-queue-line]")).toHaveLength(9));
});

test("a review opens in a panel of its own, and the brief, the schedule and Came in stay where they are (S-3164)", async () => {
  const user = userEvent.setup();
  show([review], { "GET brief": () => briefing, "GET today/agenda": () => [meeting()], "GET today/arrived": () => mail() }, { wide: true });
  const brief = await screen.findByRole("region", { name: /^(Morning|Afternoon) brief$/ });
  const rail = screen.getByRole("group", { name: RAIL });
  await user.click(await screen.findByRole("button", { name: "Look over" }));
  await waitFor(() => expect(document.querySelector("[data-review-sheet] [data-queue-inspector]")).not.toBeNull());
  expect(brief).toBeInTheDocument();
  expect(rail.querySelector('[data-col="schedule"]')).not.toBeNull();
  expect(rail.querySelector('[data-col="arrived"]')).not.toBeNull();
});

test("a message in the rail from an address nobody known has shows the site it was written from beside the name, with the whole address in the tooltip", async () => {
  const address = "robin.sample@example.net";
  const sent = (): S["InboxView"] => ({ items: [{ snapshot: "SNAP-1", source: "mail-1", title: "Proof is ready", sender: "Robin Sample", sender_address: address, sender_known: false, received: new Date().toISOString(), unread: true, version: 1 }], total: 1, mailboxes: [{ source: "mail-1", count: 1 }], left_out: 0, set_aside: 0, quiet: 0 });
  show([decision], { "GET today/arrived": () => sent() });
  const rail = await screen.findByRole("group", { name: RAIL });
  await userEvent.click(await within(rail).findByRole("button", { name: /^Came in ./ }));
  const line = (await within(rail).findByText("Proof is ready")).closest("li")!;
  expect(line).toHaveTextContent("Robin Sample (example.net)");
  expect(within(line).getByText(/Robin Sample/)).toHaveAttribute("title", expect.stringContaining(address));
});

test("a message in the rail shows the sender's name only, with the address in the tooltip, and a meeting is one line with its whole title as the tooltip", async () => {
  const address = "robin.sample@example.com";
  const sent = (): S["InboxView"] => ({ items: [{ snapshot: "SNAP-1", source: "mail-1", title: "Proof is ready", sender: "Robin Sample", sender_address: address, sender_known: true, received: new Date().toISOString(), unread: true, version: 1 }], total: 1, mailboxes: [{ source: "mail-1", count: 1 }], left_out: 0, set_aside: 0, quiet: 0 });
  show([decision], { "GET today/arrived": () => sent(), "GET today/agenda": () => [meeting()], "GET today/week": () => busyWeek });
  const rail = await screen.findByRole("group", { name: RAIL });
  await userEvent.click(await within(rail).findByRole("button", { name: /^Came in ./ }));
  await within(rail).findByText("Proof is ready");
  const who = within(rail).getByText(/Robin Sample$/).closest<HTMLElement>("[title]")!;
  expect(who).toHaveAttribute("title", address);
  expect(rail).not.toHaveTextContent(address);
  const title = await within(rail).findByText("Print sync");
  expect(title.closest("[title]")).toHaveAttribute("title", "Print sync");
});

test("a card with nothing in it is not drawn, except Schedule, which says so: a rail with only mail has two cards", async () => {
  show([decision], { "GET today/arrived": () => mail() });
  const rail = await screen.findByRole("group", { name: RAIL });
  await within(rail).findByRole("region", { name: "Came in" });
  expect(within(rail).getAllByRole("region").map((r) => r.parentElement?.getAttribute("data-col"))).toEqual(["schedule", "arrived"]);
  expect(await within(within(rail).getByRole("region", { name: "Schedule" })).findByText("Your day shows here once your calendar is connected.")).toBeInTheDocument();
});

test("a quiet day's brief is not drawn as a card of its own", async () => {
  show([decision], { "GET brief": () => ({ ...briefing, quiet: true, sections: [] }), "GET today/arrived": () => mail() });
  const rail = await screen.findByRole("group", { name: RAIL });
  await within(rail).findByRole("region", { name: "Came in" });
  expect(within(rail).queryByRole("region", { name: /^(Morning|Afternoon) brief$/ })).toBeNull();
});

test("an add-on's Today panel stays below the cards, folded to one line, and is not one of the three", async () => {
  const user = userEvent.setup();
  const panel: S["PanelView"] = { name: "demo/board", title: "Board", tab: "today", kind: "demo/item", view: "list", columns: [], row_actions: [], primary_action: null };
  show([decision], { "GET panels": () => [panel], "GET panels/demo/board/rows": () => [], "GET today/arrived": () => mail(), "GET today/agenda": () => [meeting()] });
  const rail = await screen.findByRole("group", { name: RAIL });
  const fold = await within(rail).findByRole("button", { name: "Board" });
  expect(fold).toHaveAttribute("aria-expanded", "false");
  const cameIn = await within(rail).findByRole("region", { name: "Came in" });
  expect(cameIn.compareDocumentPosition(fold) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(rail.querySelectorAll("[data-col]:not([data-col='plugin-panels'])")).toHaveLength(2);
  await user.click(fold);
  expect(fold).toHaveAttribute("aria-expanded", "true");
});

test("with the default name the lines say \"your assistant\" instead of reading it as a name", async () => {
  show([review], {}, { unnamed: true });
  expect(await screen.findByText("Look over 3 to-dos your assistant added")).toBeInTheDocument();
  expect(screen.queryByText(/Helper/)).toBeNull();
});

test("a name the person chose is used as it is", async () => {
  show([review]);
  expect(await screen.findByText("Look over 3 to-dos Helper added")).toBeInTheDocument();
});

// ---- an action's project with its parent, and its notes (roadmap B-6a) ---------------------------------------------------

const aboutAction = line("owner", {
  key: "question:Q-9",
  text: "Plan the launch",
  project: "PRJ-2",
  project_name: "Autumn book",
  parent_name: "Upper Shelf",
  notes: "Ask about the paper too",
  actions: ["ACT-9"],
  question: "Q-9",
});

test("a line about an action tags its project with the project it is part of", async () => {
  show([decision, aboutAction]);
  await screen.findByText("Pick an owner for “Plan the launch”");
  expect(within(row("owner")).getByText("Upper Shelf › Autumn book")).toBeInTheDocument();
  expect(within(row("decision")).getByText("Spring book")).toBeInTheDocument();
});

test("a line's notes are on hover and read by a screen reader, and a line with none has neither", async () => {
  show([decision, aboutAction]);
  await screen.findByText("Pick an owner for “Plan the launch”");
  const owner = row("owner");
  expect(owner.querySelector('[title="Ask about the paper too"]')).not.toBeNull();
  const described = owner.getAttribute("aria-describedby")!;
  expect(document.getElementById(described)).toHaveTextContent("Ask about the paper too");
  // A line with no notes has no hover of its own; its whole title is drawn as a tip only where the title is cut, which a browser
  // measures (the browser test of a clamped line with notes covers both).
  expect(row("decision").querySelectorAll("[title]")).toHaveLength(0);
  expect(row("decision")).not.toHaveAttribute("aria-describedby");
});

test("opened, a line reads its notes where there is no hover", async () => {
  const user = userEvent.setup();
  show([decision, aboutAction]);
  await user.click(await within(await screen.findByRole("group", { name: /Plan the launch/ })).findByRole("button", { name: "Pick an owner" }));
  const detail = await waitFor(() => {
    const found = row("owner").querySelector<HTMLElement>("p[data-notes]");
    expect(found).not.toBeNull();
    return found!;
  });
  expect(detail).toHaveTextContent("Ask about the paper too");
});

// A time the server wrote with an offset (UTC, from a connected calendar or a mailbox) is written on the person's own clock,
// the clock "Now" is on, never as the digits it was sent in (sweep X16, X73).
test("the Schedule card and Came in write a time on the person's own clock, not in UTC", async () => {
  setClockZone("Pacific/Kiritimati");
  try {
    const start = new Date(Date.now() + 2 * 3_600_000);
    const heard: S["AgendaItemView"] = { ...meeting(), snapshot: "EVT-9", title: "Venue walk", own: false, all_day: false, start: start.toISOString(), end: null, days: [todayOn(new Date())] };
    const arrived = new Date();
    const sent = (): S["InboxView"] => ({ items: [{ snapshot: "SNAP-1", source: "mail-1", title: "Proof is ready", sender: "Robin Sample", received: arrived.toISOString(), unread: true, version: 1 }], total: 1, mailboxes: [{ source: "mail-1", count: 1 }], left_out: 0, set_aside: 0, quiet: 0 });
    show([decision], { "GET today/agenda": () => [heard], "GET today/arrived": () => sent(), "GET today/week": () => busyWeek });
    const rail = await screen.findByRole("group", { name: RAIL });
    const schedule = await within(rail).findByRole("region", { name: "Schedule" });
    await within(schedule).findByText("Venue walk");
    const inUtc = (when: Date) => new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit", timeZone: "UTC" }).format(when);
    expect(schedule.textContent).toContain(time(start));
    expect(time(start)).not.toBe(inUtc(start));
    expect(schedule.textContent).not.toContain(inUtc(start));
    const came = await within(rail).findByRole("region", { name: "Came in" });
    await userEvent.click(await within(came).findByRole("button", { name: /^Came in ./ }));
    await within(came).findByText("Proof is ready");
    expect(came.querySelector("time")?.textContent).toBe(time(arrived));
    expect(time(arrived)).not.toBe(inUtc(arrived));
  } finally {
    setClockZone(undefined);
  }
});

// ---- The 4.6 `today` and `today-review` mockups (section 316) ------------------------------------------------------------

const clashLine: Line = line("clash", {
  key: "clash:a:b:2026-10-27",
  text: "Venue walk-through",
  other: "Budget check-in",
  state: "overlap",
  minutes: 30,
  due: "2026-10-27",
  source_name: "Studio calendar",
  other_source_name: "Clinic calendar",
  entry: "EVT-1",
  other_entry: "EVT-2",
  starts: "2026-10-27T14:30:00+00:00",
  ends: "2026-10-27T15:30:00+00:00",
  other_starts: "2026-10-27T14:45:00+00:00",
  other_ends: "2026-10-27T15:15:00+00:00",
});
const calendarSource = (id: string, label: string, color: S["WatchSourceView"]["color"]): S["WatchSourceView"] => ({ id, label, connector: "k", connector_label: "Calendar", enabled: true, every_minutes: 15, items: 1, last: null, read_at: null, failures: 0, problem: null, reads: ["calendar"], color });

test("the heading greets the person by their first name for the time of day, and the count in the line under it is in bold", async () => {
  show([decision], { "GET me": () => ({ person: "PER-1", full_name: "Robin Sample" }) });
  const heading = await screen.findByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening), Robin$/ });
  expect(heading).toBeInTheDocument();
  expect(heading.closest("[data-page-header]")?.querySelector("strong")).toHaveTextContent("1 thing needs you");
});

test("at five, with the evening wrap-up due, the greeting is Good evening (S-3204)", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 9, 20, 17, 5) });
  try {
    show([decision], { "GET me": () => ({ person: "PER-1", full_name: "Robin Sample" }), "GET brief": () => ({ ...briefing, form: "evening", forms: ["evening"], sections: [{ ...briefing.sections[0], key: "moved" }] }) });
    expect(await screen.findByRole("heading", { level: 2, name: "Evening wrap-up" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Good evening, Robin" })).toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

test("with no name known the greeting is the time of day alone", async () => {
  show([decision], { "GET me": () => ({ person: null, full_name: "" }) });
  expect(await screen.findByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)$/ })).toBeInTheDocument();
});

test("the queue has no title of its own on the page: one list whose rows each start with a verb, and the pane is still named for a screen reader", async () => {
  show([decision, clashLine]);
  await screen.findByText("Matte or soft-touch?");
  const region = screen.getByRole("region", { name: "Needs you" });
  expect(within(region).getByRole("heading", { level: 2, name: "Needs you" })).toHaveClass("sr");
  expect(within(region).queryAllByRole("heading", { level: 3 })).toHaveLength(0);
  expect(Array.from(region.querySelectorAll("[data-row-type]")).map((el) => el.textContent)).toEqual(["Decide", "Check"]);
});

test("the first decision has the screen's one filled button, a tint and an edge; a line at risk has its own tint, edge and an icon in its lead slot", async () => {
  const second = line("decision", { key: "question:Q-2", text: "Which cover?", question: "Q-2" });
  show([decision, second, clashLine]);
  await screen.findByText("Matte or soft-touch?");
  const first = row("decision");
  expect(first).toHaveAttribute("data-state", "decide");
  expect(within(first).getByRole("button", { name: "Answer" })).toHaveAttribute("data-weight", "filled");
  const other = document.querySelectorAll<HTMLElement>('[data-queue-line="decision"]')[1];
  expect(other).not.toHaveAttribute("data-state");
  expect(within(other).getByRole("button", { name: "Answer" })).toHaveAttribute("data-weight", "outline");
  const risk = row("clash");
  expect(risk).toHaveAttribute("data-state", "danger");
  expect(risk.querySelector("[data-row-lead] [data-icon=alert]")).not.toBeNull();
  // One filled button on the whole screen.
  expect(document.querySelectorAll('[data-weight="filled"]')).toHaveLength(1);
});

test("at risk, only the most urgent line is tinted and edged and has the one filled button; the others are plain lines with an outlined button", async () => {
  const failed = (n: number) => line("failed", { key: `failed:REQ-${n}`, group: "risk", request: `REQ-${n}`, waiting: "The service refused it", title: { kind: "email", sender: `Sender ${n}`, topic: "" } });
  show([failed(1), failed(2), failed(3)]);
  await screen.findAllByText(/The service refused it/);
  const rows = Array.from(document.querySelectorAll<HTMLElement>('[data-queue-line="failed"]'));
  expect(rows).toHaveLength(3);
  expect(rows[0]).toHaveAttribute("data-state", "danger");
  expect(rows[1]).not.toHaveAttribute("data-state");
  expect(rows[2]).not.toHaveAttribute("data-state");
  expect(rows[1].querySelector("[data-row-lead] [data-icon=alert]")).not.toBeNull();
  expect(within(rows[1]).getByRole("button")).toHaveAttribute("data-weight", "outline");
  expect(document.querySelectorAll('[data-weight="filled"]')).toHaveLength(1);
});

test("a run of clashes that share meetings is one line that says how many meetings clash, never a line for each pair", async () => {
  show([{ ...clashLine, count: 4 }]);
  expect(await screen.findByText("Clash: 4 things overlap · Tue 2:30 PM")).toBeInTheDocument();
  expect(document.querySelectorAll('[data-queue-line="clash"]')).toHaveLength(1);
  expect(document.querySelector("[data-clashes-fold]")).toBeNull();
});

test("a side's briefing that names a clash by its own key opens the line for the run that holds it, and an unknown key opens nothing", async () => {
  const { reveal } = await import("../lib/reveal");
  show([decision, { ...clashLine, count: 3, holds: [clashLine.key, "clash:b:c:2026-10-27"] }]);
  await screen.findByText("Clash: 3 things overlap · Tue 2:30 PM");
  let held = false;
  let unknown = true;
  await act(async () => {
    held = reveal("line", "clash:b:c:2026-10-27");
    unknown = reveal("line", "clash:x:y:2026-10-27");
  });
  expect(held).toBe(true);
  expect(unknown).toBe(false);
});

test("a line another part of the screen sends the person to takes the cursor when it is drawn, with no loop of frames", async () => {
  const { reveal } = await import("../lib/reveal");
  const frames = vi.spyOn(window, "requestAnimationFrame");
  show([decision, { ...clashLine, count: 3, holds: [clashLine.key] }]);
  await screen.findByText("Clash: 3 things overlap · Tue 2:30 PM");
  const before = frames.mock.calls.length;
  await act(async () => {
    reveal("line", clashLine.key);
  });
  await waitFor(() => expect(row("clash")).toHaveFocus());
  // Nothing is asking for frames to put the cursor back.
  await new Promise((resolve) => setTimeout(resolve, 100));
  expect(frames.mock.calls.length - before).toBeLessThan(5);
  frames.mockRestore();
});

test("a clash line says how many meetings overlap in its title and names both meetings and both calendars in its meta, each after a mark in its calendar's color, with Open for each", async () => {
  const user = userEvent.setup();
  show([clashLine], { "GET watch": () => [calendarSource("c1", "Studio calendar", "purple"), calendarSource("c2", "Clinic calendar", "teal")] });
  expect(await screen.findByText("Clash: 2 things overlap · Tue 2:30 PM")).toBeInTheDocument();
  const clash = row("clash");
  const marks = clash.querySelectorAll("[data-mark=calendar]");
  expect(Array.from(marks).map((m) => m.getAttribute("data-color"))).toEqual(["purple", "teal"]);
  const named = Array.from(clash.querySelectorAll("[data-mark=calendar] + [title]")).map((el) => el.getAttribute("title"));
  expect(named).toEqual(["Studio calendar", "Clinic calendar"]);
  // No word joins them: each is a part of the meta line of its own.
  expect(clash).toHaveTextContent("Studio calendarClinic calendar");
  // The title says how many overlap and when; the meta names the two meetings.
  expect(clash).toHaveTextContent("Venue walk-through and Budget check-in");
  expect(clash).toHaveTextContent("They overlap by 30 minutes");
  // The meta of a clash may wrap, so the second calendar is never the part that is cut off.
  expect(clash.querySelector("p")?.className).not.toMatch(/oneLine/);
  await user.click(within(clash).getByRole("button", { name: /More|menu/i }));
  expect(await screen.findByRole("menuitem", { name: "Open Budget check-in" })).toBeInTheDocument();
});

test("a clash between two meetings of one calendar names that calendar once", async () => {
  show([{ ...clashLine, source_name: "Studio calendar", other_source_name: "Studio calendar" }], { "GET watch": () => [calendarSource("c1", "Studio calendar", "purple")] });
  await screen.findByText("Clash: 2 things overlap · Tue 2:30 PM");
  const clash = row("clash");
  expect(clash.querySelectorAll("[data-mark=calendar]")).toHaveLength(1);
  expect(clash.textContent?.match(/Studio calendar/g)).toHaveLength(1);
});

test("a line a person has no decision on carries the screen's one filled button when it is the first thing to act on", async () => {
  show([{ ...clashLine, group: "risk" }]);
  await screen.findByText("Clash: 2 things overlap · Tue 2:30 PM");
  expect(document.querySelectorAll('[data-weight="filled"]')).toHaveLength(1);
  expect(within(row("clash")).getByRole("button", { name: "Draft a note that I'll be late" })).toHaveAttribute("data-weight", "filled");
});

test("a line's kind and state is a dot and a word at the start of its meta, never a chip after its title", async () => {
  show([decision]);
  await screen.findByText("Matte or soft-touch?");
  expect(row("decision").querySelector("[data-pill]")).toBeNull();
  expect(row("decision").querySelector("[data-state-mark]")).not.toBeNull();
});

test("a line on one of the person's sides names it in its meta after a mark in the side's color, by the side's place in their list", async () => {
  const sides = [
    { project: "PRJ-1", kind: "business", name: "Northwind Clinic", removable: false, filed: 0 },
    { project: "PRJ-2", kind: "job", name: "Lantern Row Studio", removable: false, filed: 0 },
  ];
  show([{ ...decision, side: "PRJ-2", side_name: "Lantern Row Studio" }], {
    "GET setup/business": () => ({ business: true, name: "Northwind Clinic", personal: "PRJ-0", sides, chosen: null }),
    "GET views": () => [],
  });
  await screen.findByText("Matte or soft-touch?");
  const mark = await waitFor(() => {
    const found = row("decision").querySelector("[data-mark=side]");
    expect(found).not.toBeNull();
    return found!;
  });
  // Personal is the first slot, Northwind the second, Lantern Row the third.
  expect(mark).toHaveAttribute("data-color", "3");
  expect(row("decision")).toHaveTextContent("Lantern Row Studio");
});

test("a question asked once for two sides names both of them (S-2585)", async () => {
  const sides = [
    { project: "PRJ-1", kind: "business", name: "Northwind Clinic", removable: false, filed: 0 },
    { project: "PRJ-2", kind: "job", name: "Lantern Row Studio", removable: false, filed: 0 },
  ];
  show([line("who_is", { text: "Wren Harrow", question: "Q-1", count: 2, side: null, side_name: null, sides: ["PRJ-1", "PRJ-2"] })], {
    "GET setup/business": () => ({ business: true, name: "Northwind Clinic", personal: "PRJ-0", sides, chosen: null }),
    "GET views": () => [],
  });
  await waitFor(() => expect(Array.from(row("who_is").querySelectorAll("[data-side-mark]")).map((m) => m.textContent)).toEqual(["Northwind Clinic", "Lantern Row Studio"]));
});

test("the overdue lines of two sides are told apart by the side drawn in each one's meta line", async () => {
  const sides = [
    { project: "PRJ-1", kind: "business", name: "Northwind Clinic", removable: false, filed: 0 },
    { project: "PRJ-2", kind: "job", name: "Lantern Row Studio", removable: false, filed: 0 },
  ];
  const mine = (side: string, name: string) => line("overdue", { key: `overdue:${side}`, group: "risk", count: 2, actions: ["ACT-1", "ACT-2"], due: "2026-10-08", waiting_days: 5, side, side_name: name });
  show([mine("PRJ-1", "Northwind Clinic"), mine("PRJ-2", "Lantern Row Studio")], {
    "GET setup/business": () => ({ business: true, name: "Northwind Clinic", personal: "PRJ-0", sides, chosen: null }),
    "GET views": () => [],
  });
  const rows = await screen.findAllByText("Finish 2 overdue to-dos");
  expect(rows).toHaveLength(2);
  await waitFor(() => expect(document.querySelectorAll("[data-key^='overdue:'] [data-mark=side], [data-mark=side]").length).toBeGreaterThanOrEqual(2));
  expect(screen.getAllByText("Northwind Clinic").length).toBeGreaterThan(0);
  expect(screen.getAllByText("Lantern Row Studio").length).toBeGreaterThan(0);
});

test("an open review has nothing to approve, so no filled button is drawn in it or beside it", async () => {
  const user = userEvent.setup();
  show([decision, review]);
  await screen.findByText("Matte or soft-touch?");
  expect(within(row("decision")).getByRole("button", { name: "Answer" })).toHaveAttribute("data-weight", "filled");
  await user.click(await screen.findByRole("button", { name: "Look over" }));
  const open = opened("review");
  await within(open).findByRole("button", { name: "Dismiss" });
  expect(within(open).queryByRole("button", { name: /Keep/ })).toBeNull();
  expect(document.querySelectorAll('[data-weight="filled"]')).toHaveLength(0);
  // With no room beside the queue the review is a sheet over it.
  expect(open).toHaveAttribute("data-review-sheet");
});

test("while the lines load five skeleton rows are drawn, as the loaded list will be, so nothing shifts", async () => {
  show([], { "GET today/queue": () => new Promise<Line[]>(() => undefined) });
  const skeleton = await waitFor(() => document.querySelector('[data-skeleton=""]')!);
  expect(skeleton.children).toHaveLength(5);
});

test("a clash's meta is two lines: the facts, then the calendars, each part whole so a wrap never strands a separator", async () => {
  show([{ ...clashLine, group: "risk" }], { "GET watch": () => [calendarSource("c1", "Studio calendar", "purple"), calendarSource("c2", "Clinic calendar", "teal")] });
  await screen.findByText("Clash: 2 things overlap · Tue 2:30 PM");
  const lines = row("clash").querySelectorAll("[data-row-title] ~ p > span");
  expect(lines).toHaveLength(2);
  expect(lines[0]).toHaveTextContent("They overlap by 30 minutes");
  expect(lines[0]).not.toHaveTextContent("Studio calendar");
  expect(lines[1]).toHaveTextContent("Studio calendarClinic calendar");
  expect(row("clash").textContent).not.toMatch(/·\s*$/);
});

test("with three or more clashes at risk the first is a row and the rest fold under it until the person shows them", async () => {
  const user = userEvent.setup();
  const more = (n: number): Line => ({ ...clashLine, key: `clash:x:${n}`, group: "risk", text: `Meeting ${n}`, other: `Other ${n}`, entry: `EVT-a${n}`, other_entry: `EVT-b${n}` });
  show([{ ...clashLine, group: "risk" }, more(1), more(2)]);
  await screen.findByText("Clash: 2 things overlap · Tue 2:30 PM");
  expect(document.querySelectorAll('[data-queue-line="clash"]')).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "Show 2 more clashes" }));
  expect(document.querySelectorAll('[data-queue-line="clash"]')).toHaveLength(3);
  expect(screen.queryByRole("button", { name: /more clashes/ })).toBeNull();
});

test("two clashes are two rows: folding one would save no room", async () => {
  show([{ ...clashLine, group: "risk" }, { ...clashLine, key: "clash:x:1", group: "risk", text: "Meeting 1", other: "Other 1" }]);
  await screen.findByText("Meeting 1 and Other 1");
  expect(document.querySelectorAll('[data-queue-line="clash"]')).toHaveLength(2);
  expect(screen.queryByRole("button", { name: /more clash/ })).toBeNull();
});

test("the setup line is under the work, never a row of controls above the one decision, and the queue and rail end at their own last row", async () => {
  const steps = ["workspace", "work", "ai"].map((id) => setupStep(id, id === "workspace" ? { done: true } : {}));
  show([decision], { "GET setup": () => setupView(steps) });
  const line = await waitFor(() => {
    const found = document.querySelector("[data-setup-card]");
    expect(found).not.toBeNull();
    return found as HTMLElement;
  });
  const queue = document.querySelector("[data-queue-line]") as HTMLElement;
  // In the page's order the queue's line comes first, then the rail, then the setup line.
  expect(queue.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  const css = readFileSync(join(__dirname, "Today.module.css"), "utf8");
  expect(css).not.toMatch(/align-items:\s*stretch/);
  expect(css).toMatch(/\.metaLine \{[^}]*flex-wrap: wrap/);
  // The page's order is the reading order at every width: nothing in it is placed by an order of its own.
  expect(css).not.toMatch(/[{;]\s*order:/);
  // The rail's card titles are plain ink, underlined only under the pointer or the keyboard, never always.
  expect(css).not.toMatch(/:is\(p, :global\(\.tb-title\)\)/);
});

// A row that redraws when its data refreshes keeps its own nodes: a press that is under way lands on the button the person aimed at.
test("a refresh that changes a line's words, its count, or what comes before it keeps its button (the same node)", async () => {
  const lines: Line[] = [decision, line("first_go", { key: "first_go", count: 3, estimate_usd: 0.3 }), send];
  const { refresh } = show(lines);
  await screen.findByText(/Start the assistant: 3 items/);
  const start = screen.getByRole("button", { name: "Start" });
  const answer = screen.getByRole("button", { name: "Answer" });
  // The data changes: the first go's count and price, a new line first, another's words.
  lines.splice(0, lines.length, line("restart", { key: "restart" }), { ...decision, text: "Matte or soft-touch paper?" }, line("first_go", { key: "first_go", count: 2, estimate_usd: 0.2 }), send);
  await refresh();
  await screen.findByText(/Start the assistant: 2 items/);
  expect(screen.getByRole("button", { name: "Start" })).toBe(start);
  expect(screen.getByRole("button", { name: "Answer" })).toBe(answer);
});

test("a press that began on a line's button when the line was replaced under it says so, never nothing", async () => {
  const user = userEvent.setup();
  const lines: Line[] = [line("first_go", { key: "first_go", count: 3, estimate_usd: 0.3 })];
  const { refresh, calls } = show(lines);
  await screen.findByText(/Start the assistant: 3 items/);
  const start = screen.getByRole("button", { name: "Start" });
  // The button is pressed down; before it is let go the first go is replaced by the line of a source that was just read.
  await user.pointer({ keys: "[MouseLeft>]", target: start });
  lines.splice(0, lines.length, line("intake_go", { key: "intake_go:SRC-1", source: "SRC-1", subject: "Inbox, Sam Example", count: 3, estimate_usd: 0.3 }));
  await refresh();
  await waitFor(() => expect(start.isConnected).toBe(false));
  // Let go over what is under the pointer now, as a browser does.
  await user.pointer({ keys: "[/MouseLeft]", target: document.querySelector<HTMLElement>("[data-queue-line]")! });
  expect(await screen.findByText(/changed as you pressed it/)).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST runs/first-go")).toBe(false);
});

test("a line that the engine replaces with the held lines of the same change keeps its place and its cursor: the press lands on a live button, never on a ghost", async () => {
  // The line was read before an Undo reached the queue; the next read carries what the Undo brought back as its own line
  // (same request, same change), so the person who is about to press on it must find that line, not a struck-through one.
  const reviewed: Line = { ...review, key: "review:REQ-7", request: "REQ-7", changeset: "CS-7", outcome: { refused: 1 } };
  const held: Line = line("held", { key: "held:CS-7:1", request: "REQ-7", changeset: "CS-7", op: 1, text: "Start the project Harbor tour", waiting: "Add it, or say where this belongs?" });
  let lines = [decision, reviewed];
  const { refresh } = show([], { "GET today/queue": () => lines });
  await screen.findByRole("button", { name: "Correct" });
  await waitFor(() => expect(row("decision")).toHaveFocus());
  lines = [decision, held];
  await refresh();
  await waitFor(() => expect(document.querySelector('[data-line-key="held:CS-7:1"]')).not.toBeNull());
  expect(document.querySelector("[data-ghost]")).toBeNull();
  expect(screen.queryByRole("button", { name: /new item/ })).toBeNull();
  expect(document.querySelector('[data-line-key="review:REQ-7"]')).toBeNull();
});

// S-0920 (T-01): Today's center (the notice, then the queue) is one container and the rail is its own column, so the rail's height
// never reaches the queue's rows. The widths themselves are measured in web/e2e/today-layout.spec.ts.
test("the notice and the queue share the center container, and the rail is no sibling in that container and spans no rows", async () => {
  show([decision]);
  await screen.findByText("Matte or soft-touch?", { selector: "li *" });
  const center = document.querySelector("[data-today-center]") as HTMLElement;
  const line = document.querySelector("[data-queue-line]") as HTMLElement;
  const rail = screen.getByRole("group", { name: RAIL });
  expect(center.contains(line)).toBe(true);
  expect(center.contains(rail)).toBe(false);
  expect(center.parentElement).toBe(rail.parentElement);
  const css = readFileSync(join(__dirname, "Today.module.css"), "utf8");
  expect(css).not.toMatch(/\.rail \{[^}]*grid-row:\s*2 \/ span/);
});

// ---- B3.1: a correction that settles replaces the open review's line, and the review stays open on it -----------------------

test("a review open when its correction settles stays open on the line that replaces it, announced, with the cursor in it and no line twice", async () => {
  const user = userEvent.setup();
  const replacement: Line = {
    ...review,
    key: "review:REQ-2",
    request: "REQ-2",
    changeset: "CS-2",
    changesets: ["CS-2", "CS-1"],
    replaces: ["review:REQ-1"],
    items: [todo(0, "Send two spine options"), todo(5, "Book the right room", { key: "item:CS-2:0", request: "REQ-2", changeset: "CS-2", op: 0 }), todo(2, "Confirm the hall")],
  };
  const lines: Line[] = [decision, review];
  const { refresh } = show(lines);
  await user.click(await screen.findByRole("button", { name: "Look over" }));
  const sheet = () => document.querySelector<HTMLElement>("[data-review-sheet]")!;
  expect(within(sheet()).getByText("Book the proof run")).toBeInTheDocument();
  lines.splice(0, lines.length, decision, replacement);
  await refresh();
  // The sheet never closed: it is the same one, now showing the replacement, once.
  await waitFor(() => expect(within(sheet()).getByText("Book the right room")).toBeInTheDocument());
  expect(within(sheet()).queryByText("Book the proof run")).toBeNull();
  expect(document.querySelectorAll("[data-review-sheet]")).toHaveLength(1);
  expect(document.querySelectorAll('[data-queue-line="review"]')).toHaveLength(1);
  await waitFor(() => expect(sheet().contains(document.activeElement)).toBe(true));
  expect(await within(sheet()).findByText(/Your correction is ready\. The new item is: Book the right room/)).toBeInTheDocument();
});
