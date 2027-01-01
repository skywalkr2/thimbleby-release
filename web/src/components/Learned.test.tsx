import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { learnedEntry, learnedLine, opOf, project, told } from "../lib/learned-fixtures";
import { fakeApi, Refuse, renderApp, type Routes, snapshotOf } from "../test-utils";
import { LearnedLines } from "./Learned";

function show(lines: S["LearnedLine"][], routes: Routes = {}, props: { changesets?: string[]; records?: string[]; page?: boolean } = { changesets: ["CS-1"] }) {
  const calls = fakeApi({
    "GET knowledge/learned": () => ({ lines }),
    "GET projects": () => [project("PRJ-1", "Spring launch")],
    "POST knowledge/LES-1/wrong": () => ({ changeset: "CS-9" }),
    "POST knowledge/LES-1/narrow": () => ({ changeset: "CS-9" }),
    "GET knowledge/LES-1/guesses": () => ({ entry: "LES-1", count: 0 }),
    "POST changesets/CS-9/undo": () => ({ restored: [1], skipped: [] }),
    ...routes,
  });
  renderApp(<LearnedLines {...props} />);
  return calls;
}

/** The lines of a to-do, with what came of its corrections. */
function onTodo(corrections: S["CorrectionTold"][], lines: S["LearnedLine"][] = [], routes: Routes = {}) {
  return show(lines, { "GET knowledge/learned": () => ({ lines, corrections }), ...routes }, { records: ["ACT-1"], page: true });
}

const posted = (calls: { route: string; body: unknown }[], route: string) => calls.find((c) => c.route === route)?.body;

test("what was learned is in use, with That's wrong as its one button: it is taken out at once, with Undo, and nothing asks to be kept", async () => {
  const user = userEvent.setup();
  const calls = show([learnedLine()]);
  const said = await screen.findByText("Interior files go to the editor before the printer.");
  const line = said.closest<HTMLElement>("[data-learned]")!;
  expect(line).toHaveTextContent("Learned: Interior files go to the editor before the printer.");
  expect(within(line).getAllByRole("button").map((b) => b.textContent)).toEqual(["That's wrong"]);
  await user.click(within(line).getByRole("button", { name: "That's wrong: Interior files go to the editor before the printer." }));
  await waitFor(() => expect(posted(calls, "POST knowledge/LES-1/wrong")).toEqual({ read_version: 3 }));
  expect(await screen.findByText("Stopped using it, and noted that it was wrong.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.map((c) => c.route)).toContain("POST changesets/CS-9/undo"));
});

test("widening where it applies is one pick from a list that takes hold at once", async () => {
  const user = userEvent.setup();
  const calls = show([learnedLine()]);
  const reach = await screen.findByRole("combobox", { name: "Where this applies" });
  await waitFor(async () => expect(within(await snapshotOf(reach)).getAllByRole("option")[0]).toHaveTextContent("Things that come in for Spring launch"));
  expect(reach).toHaveValue("current");
  expect(within(await snapshotOf(reach)).getAllByRole("option").map((o) => o.textContent)).toEqual([
    "Things that come in for Spring launch",
    "All things that come in",
    "Everything for Spring launch",
    "Everything for all your projects",
  ]);
  await user.selectOptions(reach, "Everything for all your projects");
  await waitFor(() => expect(posted(calls, "POST knowledge/LES-1/narrow")).toMatchObject({ read_version: 3, applies_to: { scope: "workspace", task_kinds: [] } }));
  expect(await screen.findByText("Updated where this applies.")).toBeInTheDocument();
});

test("what was learned on one side stays there, and Every side is the person's own pick", async () => {
  const user = userEvent.setup();
  const calls = show([learnedLine({ entry: learnedEntry({ reach_side: "PRJ-9", reach_side_name: "Day Job" }) })]);
  const reach = await screen.findByRole("combobox", { name: "Where this applies" });
  await waitFor(async () => expect(within(await snapshotOf(reach)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Only Day Job", "Every side"]));
  await user.selectOptions(reach, "Every side");
  await waitFor(() => expect(posted(calls, "POST knowledge/LES-1/narrow")).toMatchObject({ read_version: 3, every_side: true }));
});

test("saying a lesson that made guesses is wrong offers to take them all back in one step, with Undo", async () => {
  const user = userEvent.setup();
  const calls = show([learnedLine()], {
    "GET knowledge/LES-1/guesses": () => ({ entry: "LES-1", count: 3 }),
    "POST knowledge/LES-1/take-back-guesses": () => ({ changeset: "CS-10" }),
    "POST changesets/CS-10/undo": () => ({ restored: [1], skipped: [] }),
  });
  await user.click(await screen.findByRole("button", { name: /^That's wrong/ }));
  await user.click(await screen.findByRole("button", { name: "Take back its 3 guesses" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST knowledge/LES-1/take-back-guesses")).toBe(true));
  expect(await screen.findByText("Took back its 3 guesses. The owners they would have had are back.")).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-10/undo")).toBe(true));
});

test("with no guesses to take back, That's wrong offers nothing more", async () => {
  const user = userEvent.setup();
  show([learnedLine()]);
  await user.click(await screen.findByRole("button", { name: /^That's wrong/ }));
  expect(await screen.findByText("Stopped using it, and noted that it was wrong.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Take back its/ })).toBeNull();
});

test("the person's own words are quoted as theirs", async () => {
  show([learnedLine({ entry: learnedEntry({ learned_from: "assistant", quotes_you: true, evidence: { quote: "should be created as to-dos for fixes" } }) })]);
  const line = (await screen.findByText(/should be created as to-dos/)).closest("[data-learned]")!;
  expect(line).toHaveTextContent("You said: should be created as to-dos for fixes");
  expect(line).not.toHaveTextContent(/from outside|not from you/i);
});

test("while the assistant is still learning, the line says so and why it waits", async () => {
  show([learnedLine({ state: "learning", entry: null, waiting: "Learning from this correction with the next batch, at 3:30 PM." })]);
  expect(await screen.findByRole("status")).toHaveTextContent("Learning from this…");
  expect(screen.getByText("Learning from this correction with the next batch, at 3:30 PM.")).toBeInTheDocument();
  expect(screen.queryByRole("button")).toBeNull();
});

test("what came from someone else's material shows the words beside it, marked as from outside", async () => {
  show([learnedLine({ entry: learnedEntry({ trust: "untrusted", evidence: { quote: "interior files go to the editor", source: "SRC-1" } }) })]);
  const evidence = await screen.findByText(/interior files go to the editor/);
  expect(evidence.closest("p")).toHaveTextContent("From: interior files go to the editor From the message, not from you");
});

test("words the person's own correction gave carry no outside mark", async () => {
  show([learnedLine()]);
  await screen.findByText(/go to the editor first/);
  expect(screen.queryByText("From the message, not from you")).toBeNull();
});

test("a line shows on the card it was learned from and on the records it names, and nowhere else", async () => {
  show([learnedLine(), learnedLine({ signal: "SIG-2", changeset: null, refs: ["ACT-1"], entry: learnedEntry({ id: "LES-2", text: "Photos go to the designer." }) })], {}, { changesets: ["CS-5"], records: ["ACT-1"] });
  expect(await screen.findByText("Photos go to the designer.")).toBeInTheDocument();
  expect(screen.queryByText("Interior files go to the editor before the printer.")).toBeNull();
});

test("nothing is drawn when nothing was learned from the card", async () => {
  const calls = show([], {}, { changesets: ["CS-1"] });
  await waitFor(() => expect(calls.some((c) => c.route === "GET knowledge/learned")).toBe(true));
  expect(screen.queryByRole("list", { name: "What Helper learned from this" })).toBeNull();
});

test("where it applies is said in plain words beside the list", async () => {
  show([learnedLine()], { "GET people": () => [] });
  const reach = await screen.findByRole("combobox", { name: "Where this applies" });
  const said = () => reach.parentElement!.querySelector("[data-reach-said]")!;
  await waitFor(() => expect(said()).toHaveTextContent("Only Spring launch · for things that come in"));
  expect(reach).toHaveAccessibleDescription("Only Spring launch · for things that come in");
});

test("a reach that leaves projects out says which, by name", async () => {
  const everyProjectButOne = learnedEntry({ applies_to: { task_kinds: ["notes"], scope: "workspace", projects: [], except: ["PRJ-2"] } });
  show([learnedLine({ entry: everyProjectButOne })], {
    "GET projects": () => [project("PRJ-1", "Spring launch"), project("PRJ-2", "Autumn list")],
    "GET people": () => [],
  });
  const reach = await screen.findByRole("combobox", { name: "Where this applies" });
  await waitFor(() =>
    expect(reach.parentElement!.querySelector("[data-reach-said]")).toHaveTextContent("All projects except Autumn list · for things that come in"),
  );
});

test("the card of a lesson from a message marked as work says it in the correction's direction, with no internal term", async () => {
  show([
    learnedLine({
      kind: "pulled_back",
      entry: learnedEntry({
        text: "Alerts like this about Spring launch's website are work: make each one a to-do.",
        applies_to: { task_kinds: ["sort-mail"], projects: ["PRJ-1"], scope: "projects" },
        evidence: { quote: "12 pages now return an error when a search service visits them" },
        trust: "untrusted",
        learned_from: "assistant",
      }),
    }),
  ]);
  const line = (await screen.findByText(/make each one a to-do/)).closest("[data-learned]")!;
  expect(line).toHaveTextContent("Learned: Alerts like this about Spring launch's website are work: make each one a to-do.");
  expect(line).toHaveTextContent("From: 12 pages now return an error when a search service visits them From the message, not from you");
  const reach = within(line as HTMLElement).getByRole("combobox", { name: "Where this applies" });
  await waitFor(async () => expect(within(await snapshotOf(reach)).getAllByRole("option")[0]).toHaveTextContent("Your mail for Spring launch"));
  expect(line.textContent).not.toMatch(/Keep for|Filing notes|selected kinds|incoming material|not instructions|Expires|doesn't need|set aside/);
});

test("where it applies, picked after it changed somewhere else, is not written over: it says so and shows what it says now (S-2056)", async () => {
  const user = userEvent.setup();
  let now = learnedLine();
  const calls = show([], {
    "GET knowledge/learned": () => ({ lines: [now] }),
    "POST knowledge/LES-1/narrow": () => new Refuse(409, "That changed since you last looked. It is up to date now, so look again and choose again.", { "X-Cockpit-Needs": "look-again" }),
  });
  const reach = await screen.findByRole("combobox", { name: "Where this applies" });
  now = learnedLine({ entry: learnedEntry({ version: 4, text: "Interior files go to the printer first." }) });
  await user.selectOptions(reach, "Everything for all your projects");
  expect(await screen.findByText("This changed somewhere else while you had it open, so nothing was saved. What it says now is shown: change it again if you still want to.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  expect(posted(calls, "POST knowledge/LES-1/narrow")).toMatchObject({ read_version: 3 });
  expect(await screen.findByText("Interior files go to the printer first.")).toBeInTheDocument();
});

const correction = (id: string) => waitFor(() => {
  const line = document.querySelector<HTMLElement>(`[data-correction="${id}"]`);
  expect(line).not.toBeNull();
  return line!;
});

test("a correction just sent shows its first words, that it is being worked on, and what it waits for", async () => {
  onTodo([told({ state: "working", ops: [], changeset: null, waiting: "Paused until 5:00 PM: the account reached its limit" })]);
  const line = await correction("REQ-1");
  expect(line).toHaveTextContent("You said: It goes out a week later");
  expect(within(line).getByRole("status")).toHaveTextContent("is working on it.Paused until 5:00 PM: the account reached its limit");
  expect(within(line).queryByRole("button")).not.toBeInTheDocument();
});

test("what a correction changed is named, with Undo that takes back that change", async () => {
  const user = userEvent.setup();
  const calls = onTodo([told()], [], { "POST changesets/CS-4/undo": () => ({ restored: [1], skipped: [] }) });
  const line = await correction("REQ-1");
  expect(within(line).getByRole("listitem")).toHaveTextContent(/^Moved a to-do's date \u00b7 due /);
  await user.click(within(line).getByRole("button", { name: /^Undo/ }));
  await waitFor(() => expect(calls.map((c) => c.route)).toContain("POST changesets/CS-4/undo"));
  await waitFor(() => expect(line).toHaveFocus());
});

test("a row in a list keeps a correction that is over for a day, and one still open until it is settled (S-2992)", async () => {
  const at = new Date(Date.now() - 2 * 86_400_000).toISOString();
  const lines = [learnedLine({ refs: ["ACT-1"], changeset: null, under: "REQ-1" })];
  const corrections = [told({ at }), told({ id: "REQ-2", at, state: "working", ops: [], changeset: null }), told({ id: "REQ-3", at: new Date().toISOString() })];
  show(lines, { "GET knowledge/learned": () => ({ lines, corrections }) }, { records: ["ACT-1"] });
  await correction("REQ-2");
  await correction("REQ-3");
  expect(document.querySelector('[data-correction="REQ-1"]')).toBeNull();
  expect(document.querySelector("[data-learned]")).toBeNull();
});

test("undoing a correction that changed several things asks first", async () => {
  const user = userEvent.setup();
  const calls = onTodo([told({ ops: [opOf(0), opOf(1, { op: "action.add", title: "Order the envelopes", record: { kind: "action", id: "ACT-2" } })] })]);
  const line = await correction("REQ-1");
  expect(within(line).getAllByRole("listitem")[1]).toHaveTextContent("Added a to-do \u00b7 Order the envelopes");
  await user.click(within(line).getByRole("button", { name: /^Undo/ }));
  expect(await screen.findByRole("dialog", { name: "Undo everything it did?" })).toBeInTheDocument();
  expect(calls.some((c) => c.route.endsWith("/undo"))).toBe(false);
});

test("a correction that changed nothing says why, one undone says so, and one that stopped leads to what to do", async () => {
  onTodo([
    told({ id: "REQ-3", state: "stopped", ops: [], waiting: "No AI account may read this" }),
    told({ id: "REQ-2", state: "undone", ops: [opOf(0, { status: "undone" })] }),
    told({ state: "nothing", ops: [], why: "The letters already go out a week later." }),
  ]);
  const nothing = await correction("REQ-1");
  expect(nothing).toHaveTextContent("Nothing changed.The letters already go out a week later.");
  expect(nothing).not.toHaveTextContent("What changed:");
  const undone = await correction("REQ-2");
  expect(undone).toHaveTextContent("You undid what this changed.");
  expect(within(undone).queryByRole("button")).not.toBeInTheDocument();
  const stopped = await correction("REQ-3");
  expect(stopped).toHaveTextContent("It stopped before it was done.No AI account may read this");
  expect(within(stopped).getByRole("button", { name: "See what to do" })).toBeInTheDocument();
});

test("a correction that ended in a question leads to it", async () => {
  onTodo([told({ state: "asks", ops: [opOf(0, { op: "question.add", record: { kind: "question", id: "Q-1" } })], asks: [{ id: "Q-1", title: "Which day does it open?" }] })]);
  const line = await correction("REQ-1");
  expect(within(line).getByRole("link", { name: "Which day does it open?" })).toHaveAttribute("href", expect.stringContaining("Q-1"));
  expect(line).not.toHaveTextContent("What changed:");
});

test("what was learned stands under its own correction, and that of an earlier one says so with its day", async () => {
  onTodo(
    [told()],
    [
      learnedLine({ signal: "SIG-2", changeset: null, refs: ["ACT-1"], state: "nothing", entry: null, under: "REQ-1", still_changed: true }),
      learnedLine({ changeset: null, refs: ["ACT-1"], earlier: true, at: "2026-10-09T14:00:00Z" }),
    ],
  );
  const line = await correction("REQ-1");
  expect(line).toHaveTextContent("Nothing in it to learn for future to-dos. This one was still changed.");
  const earlier = document.querySelector<HTMLElement>("[data-learned]")!;
  expect(line).not.toContainElement(earlier);
  expect(earlier).toHaveTextContent("Learned from your earlier correction of Oct 9: Interior files go to the editor");
});
