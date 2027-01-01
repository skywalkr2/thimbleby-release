import "@testing-library/jest-dom/vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeSettings, settingItem } from "../lib/settings-fixtures";
import { Refuse, renderApp, type Routes } from "../test-utils";
import { Knowledge } from "./Knowledge";

const DAY = 86_400_000;
const ago = (days: number) => new Date(Date.now() - days * DAY - 60_000).toISOString();

const WORKSPACE: S["Scope"] = { scope: "workspace", task_kinds: [], records: [], filter: {}, projects: [], people: [], except: [] };

function entry(id: string, text: string, over: Partial<S["KnowledgeView"]> = {}): S["KnowledgeView"] {
  return {
    id,
    kind: "lesson",
    version: 4,
    text,
    status: "active",
    learned_from: "person",
    quotes_you: true,
    trust: "trusted",
    learned_at: ago(10),
    applies_to: WORKSPACE,
    id_patterns: [],
    used: 0,
    given: 0,
    messages: 0,
    handling: false,
    ...over,
  };
}

function rule(id: string, text: string, over: Partial<S["RuleView"]> = {}): S["RuleView"] {
  return {
    id,
    version: 2,
    name: `name-${id}`,
    text,
    status: "active",
    learned_from: "seed",
    trust: "trusted",
    learned_at: ago(20),
    applies_to: WORKSPACE,
    constrains: [],
    enforced: false,
    used: 0,
    given: 0,
    ...over,
  };
}

const PROJECTS = [
  { id: "P-1", name: "First project" },
  { id: "P-2", name: "Second project" },
] as S["ProjectView"][];
const PEOPLE = [{ id: "PER-1", name: "Sample Person" }] as S["PersonView"][];

const ENTRIES: S["KnowledgeView"][] = [
  entry("LES-1", "Release dates come from the schedule.", { used: 12, given: 15, last_used: ago(2) }),
  entry("LES-2", "Catering work goes to the venue lead.", { activated: "input", learned_from: "input", trust: "untrusted", learned_at: ago(1), messages: 1 }),
  entry("GLOSS-1", "launch review: the meeting before release", {
    kind: "glossary_entry",
    term: "launch review",
    meaning: "the meeting before release",
    applies_to: { ...WORKSPACE, except: ["P-2"] },
    learned_at: ago(5),
    used: 4,
    last_used: ago(1),
  }),
  entry("LES-3", "An old habit.", { status: "retired", learned_at: ago(40) }),
  entry("LES-4", "Questions about budgets go to finance.", {
    kind: "routing_entry",
    activated: "correction",
    learned_at: ago(0.5),
    applies_to: { ...WORKSPACE, scope: "projects", projects: ["P-1"] },
  }),
  entry("STYLE-1", "Say the date before the time.", { kind: "style_note", used: 1, given: 1, last_used: ago(3), learned_at: ago(8) }),
  entry("LES-5", "Mail from the print shop is about proofs.", { learned_at: ago(90) }),
];
const RULES: S["RuleView"][] = [
  rule("RULE-1", "Every question names its reader.", { used: 3, given: 3, last_used: ago(0) }),
  rule("RULE-2", "Never close an action without an owner.", { status: "retired" }),
  rule("RULE-3", "Name the month in every date.", { used: 2, given: 4, last_used: ago(45), learned_at: ago(100) }),
];

const REVIEW: S["RuleReviewView"] = { days: 30, flagged: [], stable_chars: 100, stable_budget: 6000, moved: 0, due: false };
const KNOWN = [settingItem("language.known_terms", { type: "list", value: [], default: [] })];

function open(extra: Routes = {}, review: S["RuleReviewView"] = REVIEW, onOpenReview = vi.fn(), known = KNOWN) {
  const calls = fakeSettings(known, {
    "GET knowledge": () => ENTRIES,
    "GET knowledge/rules": () => RULES,
    "GET knowledge/documents": () => [],
    "GET knowledge/rules/review": () => review,
    "GET projects": () => PROJECTS,
    "GET people": () => PEOPLE,
    ...extra,
  });
  renderApp(<Knowledge onOpenReview={onOpenReview} />);
  return { calls, onOpenReview };
}

const title = (r: HTMLElement) => r.querySelector("[class*='title']")?.textContent;
const texts = (list: HTMLElement) => within(list).getAllByRole("listitem").map(title);
const group = (name: string) => screen.getByRole("list", { name });
const body = (calls: ReturnType<typeof fakeSettings>, route: string) => calls.find((c) => c.route === route)?.body;
const sections = () => screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
const past = () => screen.getByText("Not used in a while, and not in use");

test("the time this screen is open and in view is counted as time spent looking over the assistant's work, once, when the person leaves it", async () => {
  const start = Date.now();
  const clock = vi.spyOn(Date, "now").mockReturnValue(start);
  const { calls } = open({ "POST quality/review-time": () => ({ seconds: 30 }) });
  await screen.findByRole("list", { name: "How things are handled" });
  clock.mockReturnValue(start + 30_000);
  cleanup();
  clock.mockRestore();
  expect(calls.filter((c) => c.route === "POST quality/review-time").map((c) => c.body)).toEqual([{ screen: "knowledge", seconds: 30 }]);
});

test("the page reads What Helper follows, Your words, and Not used in a while behind a link; nothing on it waits for an OK", async () => {
  open();
  await screen.findByRole("list", { name: "How things are handled" });
  expect(sections()).toEqual(["What Helper follows", "Words and what they mean"]);
  expect(screen.queryByText("Waiting for your OK")).toBeNull();
  expect(screen.queryByRole("button", { name: /^Keep/ })).toBeNull();
  expect(past().closest("details")).not.toHaveAttribute("open");
  expect(screen.queryByRole("radio")).toBeNull();
  expect(screen.queryByRole("tab")).toBeNull();
  expect(screen.queryByRole("combobox", { name: "Kind" })).toBeNull();
});

test("what is followed is in plain groups, what was learned from mail among it, each row with how often it was used and Stop using", async () => {
  open();
  await screen.findByRole("list", { name: "How things are handled" });
  expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
    "How things are handled",
    "Who does what",
    "How to write for you",
    "Facts Helper knows",
    // Behind the link, but part of the page.
    "Not used in a while",
    "No longer used",
  ]);
  expect(texts(group("How things are handled"))).toEqual(["Every question names its reader."]);
  expect(texts(group("How to write for you"))).toEqual(["Say the date before the time."]);
  expect(texts(group("Facts Helper knows"))).toEqual(["Catering work goes to the venue lead.", "Release dates come from the schedule."]);
  expect(texts(group("Who does what"))).toEqual(["Questions about budgets go to finance."]);
  const [rule] = within(group("How things are handled")).getAllByRole("listitem");
  expect(rule).toHaveTextContent("Included at setup");
  expect(rule).toHaveTextContent("Used 3 times · last today");
  const [catering, lesson] = within(group("Facts Helper knows")).getAllByRole("listitem");
  // Learned from a message and in use at once: marked with where it came from, with its own way out.
  expect(catering).toHaveTextContent("Learned from something that came in");
  expect(catering).toHaveTextContent("Seen in 1 message");
  expect(within(catering).getByRole("button", { name: "That's wrong: Catering work goes to the venue lead." })).toBeInTheDocument();
  expect(lesson).toHaveTextContent("Your own words");
  expect(lesson).toHaveTextContent("Used 12 times · last 2 days ago");
  expect(within(lesson).getByRole("button", { name: "Stop using: Release dates come from the schedule." })).toBeInTheDocument();
  // A group nothing is in is not shown; neither is a word, a retired or an unused entry here.
  expect(screen.queryByRole("list", { name: "Other things learned" })).toBeNull();
});

test("Stop using acts at once with the version that was read, says so, and Undo undoes it; a rule is stopped the same way", async () => {
  const user = userEvent.setup();
  const { calls } = open({
    "POST knowledge/LES-1/retire": () => ({ changeset: "CS-5" }),
    "POST knowledge/RULE-1/retire": () => ({ changeset: "CS-8" }),
    "POST changesets/CS-5/undo": () => ({ restored: [], skipped: [] }),
  });
  await screen.findByRole("list", { name: "How things are handled" });
  await user.click(screen.getByRole("button", { name: "Stop using: Release dates come from the schedule." }));
  await waitFor(() => expect(body(calls, "POST knowledge/LES-1/retire")).toEqual({ read_version: 4 }));
  expect(await screen.findByText("No longer used by Helper.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-5/undo")).toBe(true));
  await user.click(screen.getByRole("button", { name: "Stop using: Every question names its reader." }));
  await waitFor(() => expect(body(calls, "POST knowledge/RULE-1/retire")).toEqual({ read_version: 2 }));
});

test("Limit where this applies is in a row's menu and narrows to chosen projects", async () => {
  const user = userEvent.setup();
  const { calls } = open({ "POST knowledge/LES-1/narrow": () => ({ changeset: "CS-4" }) });
  await screen.findByRole("list", { name: "Facts Helper knows" });
  const lesson = within(group("Facts Helper knows")).getAllByRole("listitem")[1];
  expect(within(lesson).queryByRole("button", { name: /^Keep/ })).toBeNull();
  await user.click(within(lesson).getByRole("button", { name: "More actions for Release dates come from the schedule." }));
  expect(screen.getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Limit where this applies"]);
  await user.click(screen.getByRole("menuitem", { name: "Limit where this applies" }));
  const only = within(lesson).getByRole("radio", { name: "Only these projects" });
  expect(only).toHaveFocus();
  expect(within(lesson).getByRole("button", { name: "Save limits" })).toBeDisabled();
  expect(within(lesson).getByText("Choose at least one project.")).toBeInTheDocument();
  await user.click(within(lesson).getByRole("checkbox", { name: "First project" }));
  await user.click(within(lesson).getByRole("button", { name: "Save limits" }));
  await waitFor(() => expect(body(calls, "POST knowledge/LES-1/narrow")).toEqual({ read_version: 4, applies_to: { ...WORKSPACE, scope: "projects", projects: ["P-1"], except: [] } }));
  expect(await screen.findByText("Updated where this applies.")).toBeInTheDocument();
});

test("narrowing a rule that applies everywhere can also leave out some projects, and Escape closes the form", async () => {
  const user = userEvent.setup();
  const { calls } = open({ "POST knowledge/RULE-1/narrow": () => ({ changeset: "CS-6" }) });
  await screen.findByRole("list", { name: "How things are handled" });
  const row = within(group("How things are handled")).getAllByRole("listitem")[0];
  const limit = async () => {
    await user.click(within(row).getByRole("button", { name: "More actions for Every question names its reader." }));
    await user.click(screen.getByRole("menuitem", { name: "Limit where this applies" }));
  };
  await limit();
  await user.keyboard("{Escape}");
  expect(within(row).queryByRole("radio")).toBeNull();
  await limit();
  await user.click(within(row).getByRole("radio", { name: "All projects except these" }));
  await user.click(within(row).getByRole("checkbox", { name: "Second project" }));
  await user.click(within(row).getByRole("button", { name: "Save limits" }));
  await waitFor(() => expect(body(calls, "POST knowledge/RULE-1/narrow")).toEqual({ read_version: 2, applies_to: { ...WORKSPACE, scope: "workspace", projects: [], except: ["P-2"] } }));
});

test("limiting where something applies keeps what was picked and says why when it changed meanwhile, and a second save rests on what is there now (S-2056)", async () => {
  const user = userEvent.setup();
  let now = ENTRIES;
  let refuse = true;
  const { calls } = open({
    "GET knowledge": () => now,
    "POST knowledge/LES-1/narrow": () =>
      refuse
        ? ((refuse = false), new Refuse(409, "That changed since you last looked. It is up to date now, so look again and choose again.", { "X-Cockpit-Needs": "look-again" }))
        : { changeset: "CS-4" },
  });
  await screen.findByRole("list", { name: "Facts Helper knows" });
  const lesson = within(group("Facts Helper knows")).getAllByRole("listitem")[1];
  await user.click(within(lesson).getByRole("button", { name: "More actions for Release dates come from the schedule." }));
  await user.click(screen.getByRole("menuitem", { name: "Limit where this applies" }));
  await user.click(within(lesson).getByRole("checkbox", { name: "First project" }));
  now = ENTRIES.map((e) => (e.id === "LES-1" ? { ...e, version: 6, text: "Release dates come from the printer." } : e));
  await user.click(within(lesson).getByRole("button", { name: "Save limits" }));
  expect(await within(lesson).findByRole("alert")).toHaveTextContent("This changed somewhere else while you were editing, so nothing was saved. What you typed is still here. Save again to keep it.");
  expect(await screen.findByText("Release dates come from the printer.")).toBeInTheDocument();
  expect(within(lesson).getByRole("checkbox", { name: "First project" })).toBeChecked();
  await waitFor(() => expect(within(lesson).getByRole("button", { name: "Save limits" })).toBeEnabled());
  await user.click(within(lesson).getByRole("button", { name: "Save limits" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Save limits" })).toBeNull());
  const scope = { ...WORKSPACE, scope: "projects", projects: ["P-1"], except: [] };
  expect(calls.filter((c) => c.route === "POST knowledge/LES-1/narrow").map((c) => c.body)).toEqual([{ read_version: 4, applies_to: scope }, { read_version: 6, applies_to: scope }]);
});

test("Your words lists each word with what it means, where it came from and how often it was used, with Stop using", async () => {
  const user = userEvent.setup();
  const { calls } = open({ "POST knowledge/GLOSS-1/retire": () => ({ changeset: "CS-9" }) });
  const list = await screen.findByRole("list", { name: "Words and what they mean" });
  const [row] = within(list).getAllByRole("listitem");
  expect(title(row)).toBe("launch review");
  expect(row).toHaveTextContent("the meeting before release");
  expect(row).toHaveTextContent("Your own words");
  expect(row).toHaveTextContent("Used 4 times · last yesterday");
  await user.click(within(row).getByRole("button", { name: "Stop using launch review" }));
  await waitFor(() => expect(body(calls, "POST knowledge/GLOSS-1/retire")).toEqual({ read_version: 4 }));
});

test("a word is added with its meaning at once, and the boxes are emptied", async () => {
  const user = userEvent.setup();
  const { calls } = open({ "POST knowledge/terms": () => ({ changeset: "CS-10" }) });
  await screen.findByRole("list", { name: "Words and what they mean" });
  await user.type(screen.getByLabelText("A word"), "  gutter ");
  await user.type(screen.getByLabelText("What it means"), "the inner margin");
  await user.click(screen.getByRole("button", { name: "Add word" }));
  await waitFor(() => expect(body(calls, "POST knowledge/terms")).toEqual({ term: "gutter", meaning: "the inner margin" }));
  expect(await screen.findByText("Added gutter to your words.")).toBeInTheDocument();
  expect(screen.getByLabelText("A word")).toHaveValue("");
  expect(screen.getByLabelText("What it means")).toHaveValue("");
});

test("Not used in a while and what was retired are behind one link, each with its own rows", async () => {
  const user = userEvent.setup();
  const { calls } = open({ "POST knowledge/LES-5/retire": () => ({ changeset: "CS-11" }) });
  await screen.findByRole("list", { name: "How things are handled" });
  const fold = past().closest("details")!;
  await user.click(past());
  expect(fold).toHaveAttribute("open");
  expect(within(fold).getByText("Still in use, but not used in 30 days.")).toBeInTheDocument();
  const idle = within(fold).getByRole("list", { name: "Not used in a while" });
  // Never used and learned long ago; a rule last used 45 days ago; neither is among what is followed.
  expect(texts(idle)).toEqual(["Mail from the print shop is about proofs.", "Name the month in every date."]);
  expect(within(idle).getAllByRole("listitem")[0]).toHaveTextContent("Never used");
  expect(within(idle).getAllByRole("listitem")[1]).toHaveTextContent("Used 2 times · last 45 days ago");
  const retired = within(fold).getByRole("list", { name: "No longer used" });
  expect(texts(retired)).toEqual(["Never close an action without an owner.", "An old habit."]);
  // What is retired says so in words and can be used again (T3-10); what is idle can still be stopped.
  expect(within(retired).getAllByRole("button", { name: /^Use again: / })).toHaveLength(2);
  expect(within(retired).getAllByRole("listitem")[0]).toHaveTextContent("No longer used");
  await user.click(within(idle).getByRole("button", { name: "Stop using: Mail from the print shop is about proofs." }));
  await waitFor(() => expect(body(calls, "POST knowledge/LES-5/retire")).toEqual({ read_version: 4 }));
  expect(screen.queryByRole("list", { name: "Mail from the print shop is about proofs." })).toBeNull();
});

test("a retired entry is brought back from where it is listed, with Undo (T3-10)", async () => {
  const user = userEvent.setup();
  const { calls } = open({ "POST knowledge/LES-3/reuse": () => ({ changeset: "CS-20" }), "POST changesets/CS-20/undo": () => ({ restored: [0] }) });
  await screen.findByRole("list", { name: "How things are handled" });
  await user.click(past());
  await user.click(screen.getByRole("button", { name: "Use again: An old habit." }));
  await waitFor(() => expect(body(calls, "POST knowledge/LES-3/reuse")).toEqual({ read_version: 4 }));
  expect(await screen.findByText("Using this again.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();
});

test("an entry that was set aside or never used is listed under What was set aside, with Use again (T3-10)", async () => {
  const user = userEvent.setup();
  const set = entry("LES-8", "Always copy the venue.", { status: "discarded", discard_reason: "This could decide who is paid", activated: "input", learned_at: ago(3) });
  const never = entry("LES-7", "Copy the caterer too.", { status: "expired", learned_at: ago(4) });
  open({ "GET knowledge": () => [...ENTRIES, set, never], "POST knowledge/LES-8/reuse": () => ({ changeset: "CS-21" }) });
  await screen.findByRole("list", { name: "How things are handled" });
  await user.click(past());
  const aside = screen.getByRole("list", { name: "What was set aside" });
  expect(texts(aside)).toEqual(["Always copy the venue.", "Copy the caterer too."]);
  expect(within(aside).getAllByRole("listitem")[0]).toHaveTextContent("Set aside");
  expect(within(aside).getAllByRole("listitem")[0]).toHaveTextContent("This could decide who is paid");
  await user.click(within(aside).getByRole("button", { name: "Use again: Always copy the venue." }));
  expect(await screen.findByText("Using this again.")).toBeInTheDocument();
});

// T3-02: a second press just after the first worked is refused as "changed since you looked" and says nothing, so the Undo of the
// first stays.

test("a second Stop using just after the first worked is refused as changed since you looked and says nothing, and Undo stays", async () => {
  const user = userEvent.setup();
  let sent = 0;
  const { calls } = open({
    "POST knowledge/LES-1/retire": () => (++sent === 1 ? { changeset: "CS-23" } : new Refuse(409, "That changed since you last looked. It is up to date now, so look again and choose again.", { "X-Cockpit-Needs": "look-again" })),
  });
  await screen.findByRole("list", { name: "How things are handled" });
  const stop = screen.getByRole("button", { name: "Stop using: Release dates come from the schedule." });
  await user.dblClick(stop);
  await waitFor(() => expect(calls.filter((c) => c.route === "POST knowledge/LES-1/retire").length).toBeGreaterThanOrEqual(1));
  expect(await screen.findByText("No longer used by Helper.")).toBeInTheDocument();
  expect(screen.queryByText(/didn't work/)).toBeNull();
  expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();
});

test("a recent lesson never used yet is followed, not called idle", async () => {
  open({ "GET knowledge": () => [entry("LES-9", "Fresh lesson.", { learned_at: ago(2) })], "GET knowledge/rules": () => [] });
  await screen.findByRole("list", { name: "Facts Helper knows" });
  expect(document.querySelector("details")).toBeNull();
});

test("with nothing in use, one line says how things arrive and no part shows", async () => {
  open({ "GET knowledge": () => [], "GET knowledge/rules": () => [] });
  expect(await screen.findByText("Nothing learned yet. When Helper learns something from a correction, an answer you give or what comes in, it shows here, with a way to say it's wrong.")).toBeInTheDocument();
  expect(sections()).toEqual(["What Helper has learned", "Words and what they mean"]);
  // The rules to look over are reachable with their count even when there are none.
  expect(screen.getByText("Rules to look over (0)")).toBeInTheDocument();
  expect(screen.queryByText(/Everything active has been used|Nothing kept yet|Nothing to review|No saved learning/)).toBeNull();
  expect(screen.queryByRole("list")).toBeNull();
  // A new workspace can still add its first word.
  expect(screen.getByLabelText("A word")).toBeInTheDocument();
});

test("with only the person's own rules and what came at setup, the page says nothing is learned yet and lists them as followed, not learned (S-2673)", async () => {
  open({
    "GET knowledge": () => [entry("LES-9", "Call the shop by its name.", { learned_from: "person", activated: "person_note", learned_at: ago(1) })],
    "GET knowledge/rules": () => [rule("RULE-1", "Friday is for planning.", { learned_from: "person", learned_at: ago(1) }), rule("RULE-2", "Keep titles short.")],
  });
  expect(await screen.findByText(/^Nothing learned yet\. .* it shows here, with a way to say it's wrong\.$/)).toBeInTheDocument();
  expect(sections()).toEqual(["What Helper has learned", "What Helper follows", "Words and what they mean"]);
  expect(screen.getByText(/^What you told Helper and what it has learned/)).toBeInTheDocument();
  expect(screen.getByText("Friday is for planning.")).toBeInTheDocument();
});

test("once something was learned from a correction or what came in, nothing says that nothing was (S-2673)", async () => {
  open({ "GET knowledge": () => [entry("LES-9", "Release dates come from the schedule.", { activated: "correction", learned_at: ago(1) })], "GET knowledge/rules": () => [] });
  await screen.findByText("Release dates come from the schedule.");
  expect(screen.queryByText(/Nothing learned yet/)).toBeNull();
});

test("when only the person's plain words exist the page is not empty", async () => {
  open({ "GET knowledge": () => [], "GET knowledge/rules": () => [] }, REVIEW, vi.fn(), [settingItem("language.known_terms", { type: "list", value: ["acme"], default: [] })]);
  expect(await screen.findByLabelText("A word")).toBeInTheDocument();
  // Their own words aren't something learned.
  expect(screen.getByText(/^Nothing learned yet/)).toBeInTheDocument();
  // A heading over nothing is left out: with nothing in use the part isn't there.
  expect(sections()).toEqual(["What Helper has learned", "Words and what they mean"]);
  expect(screen.queryByText("Nothing is in use yet.")).toBeNull();
});

test("after an act the cursor goes to what is now first on the page", async () => {
  const user = userEvent.setup();
  open({ "POST knowledge/STYLE-1/retire": () => ({ changeset: "CS-12" }) });
  await screen.findByRole("list", { name: "How things are handled" });
  await user.click(screen.getByRole("button", { name: "Stop using: Say the date before the time." }));
  await waitFor(() => expect(document.activeElement?.hasAttribute("data-row")).toBe(true));
});

test("rules to look over show as a line that opens the review", async () => {
  const user = userEvent.setup();
  const flagged = { id: "RULE-1", version: 2, name: "n", text: "Every question names its reader.", applies_to: WORKSPACE, present: 4, applied: 0 };
  const { onOpenReview } = open({}, { ...REVIEW, flagged: [flagged], due: true });
  expect(await screen.findByText("Review 1 rule Helper hasn't used.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Look over rules" }));
  expect(onOpenReview).toHaveBeenCalled();
});

test("a failed load says so, and Try again asks again", async () => {
  const user = userEvent.setup();
  let answer: unknown = new Refuse(500, "nope");
  const { calls } = open({ "GET knowledge": () => answer });
  expect(await screen.findByText("What Helper knows couldn't be loaded.")).toBeInTheDocument();
  expect(screen.queryByText(/Nothing learned yet/)).toBeNull();
  // What couldn't load doesn't stop a word being added.
  expect(screen.getByLabelText("A word")).toBeInTheDocument();
  const before = calls.filter((c) => c.route === "GET knowledge").length;
  answer = ENTRIES;
  await user.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("list", { name: "How things are handled" })).toBeInTheDocument();
  expect(calls.filter((c) => c.route === "GET knowledge").length).toBeGreaterThan(before);
});

test("something learned on its own says where it was seen and has That's wrong, which stops it; one an earlier version left waiting is not listed", async () => {
  const user = userEvent.setup();
  const own = entry("LES-9", "Mail from the print shop is about proofs.", { learned_from: "input", trust: "untrusted", activated: "input", messages: 3, learned_at: ago(1) });
  const waiting = entry("LES-8", "Mail from the paper mill is about invoices.", { status: "proposed", learned_from: "input", trust: "untrusted", messages: 1 });
  const { calls } = open({
    "GET knowledge": () => [own, waiting],
    "POST knowledge/LES-9/wrong": () => ({ changeset: "CS-1" }),
  });
  const follows = await screen.findByRole("list", { name: "Facts Helper knows" });
  expect(screen.queryByText("Mail from the paper mill is about invoices.")).toBeNull();
  const row = within(follows).getByRole("listitem");
  expect(row).toHaveTextContent("Seen in 3 messages");
  expect(screen.getAllByText("From outside · not instructions")).toHaveLength(1);
  await user.click(within(row).getByRole("button", { name: "That's wrong: Mail from the print shop is about proofs." }));
  expect(body(calls, "POST knowledge/LES-9/wrong")).toEqual({ read_version: 4 });
});

test("beside something from outside, the person's own words are never marked as not instructions", async () => {
  const outside = entry("LES-9", "Mail from the print shop is about proofs.", { learned_from: "input", trust: "untrusted", activated: "input", messages: 3, learned_at: ago(1) });
  const own = entry("LES-10", "Ask the studio about proofs, not the print shop.", { activated: "correction", learned_at: ago(2) });
  open({ "GET knowledge": () => [outside, own] });
  const follows = await screen.findByRole("list", { name: "Facts Helper knows" });
  const [first, second] = within(follows).getAllByRole("listitem");
  const [theirs, mine] = first!.textContent!.includes("Mail from") ? [first!, second!] : [second!, first!];
  expect(theirs).toHaveTextContent("From outside");
  expect(mine).not.toHaveTextContent("From outside");
  // Nothing above the list says it of every row.
  expect(screen.queryByText("From outside · not instructions")).toBeNull();
});

// ---- What was set aside is said once, and the words are A to Z (S-2800, S-2750) ----

const word = (id: string, term: string, meaning: string, over: Partial<S["KnowledgeView"]> = {}) =>
  entry(id, `${term}: ${meaning}`, { kind: "glossary_entry", term, meaning, learned_from: "input", ...over });

test("a word set aside is named by the word and says its meaning once, with Use it; one that was in use says Use again", async () => {
  const user = userEvent.setup();
  open({
    "GET knowledge": () => [
      word("GLOSS-7", "Fernhill", "an electric utility", { status: "discarded", learned_at: ago(3) }),
      word("GLOSS-8", "Oakline", "a staffing firm", { status: "discarded", activated: "input", learned_at: ago(4) }),
    ],
    "GET knowledge/rules": () => [],
  });
  // Nothing in it is old, so the title doesn't say it is.
  await user.click(await screen.findByText("Not in use"));
  const [never, was] = within(group("What was set aside")).getAllByRole("listitem");
  expect(within(never).queryByRole("button", { name: /^Use again/ })).toBeNull();
  expect(title(never)).toBe("Fernhill");
  expect(never.textContent!.split("an electric utility")).toHaveLength(2);
  expect(within(never).getByRole("button", { name: "Use it: Fernhill" })).toHaveTextContent("Use it");
  expect(within(was).getByRole("button", { name: "Use again: Oakline" })).toHaveTextContent("Use again");
});

test("the closed part says not used in a while only of what is, and that alone when nothing is out of use", async () => {
  open({ "GET knowledge": () => [entry("LES-5", "Mail from the print shop is about proofs.", { learned_at: ago(90) })], "GET knowledge/rules": () => [] });
  await waitFor(() => expect(document.querySelector("summary")).toHaveTextContent(/^Not used in a while$/));
});

test("a lesson that says what to do stands with how things are handled, not under the facts", async () => {
  open({
    "GET knowledge": () => [entry("LES-1", "Make a to-do for each reorder.", { handling: true }), entry("LES-2", "The shop is closed on Mondays.")],
    "GET knowledge/rules": () => [],
  });
  expect(texts(await screen.findByRole("list", { name: "How things are handled" }))).toEqual(["Make a to-do for each reorder."]);
  expect(texts(group("Facts Helper knows"))).toEqual(["The shop is closed on Mondays."]);
});

test("words are listed A to Z whatever their capitals; one press shows the newest first, and the choice is kept", async () => {
  const user = userEvent.setup();
  let listed = [word("G-1", "walnut", "a kind of wood", { learned_at: ago(1) }), word("G-2", "Birch", "a paper mill", { learned_at: ago(2) }), word("G-3", "ash", "a coating", { learned_at: ago(3) })];
  const routes = { "GET knowledge": () => listed, "GET knowledge/rules": () => [], "POST knowledge/terms": () => ({ changeset: "CS-1" }) };
  open(routes);
  const name = "Words and what they mean";
  expect(texts(await screen.findByRole("list", { name }))).toEqual(["ash", "Birch", "walnut"]);
  // What arrives later takes its place by name.
  listed = [word("G-4", "Cedar", "a print shop", { learned_at: ago(0) }), ...listed];
  await user.type(screen.getByLabelText("A word"), "Cedar");
  await user.type(screen.getByLabelText("What it means"), "a print shop");
  await user.click(screen.getByRole("button", { name: "Add word" }));
  await waitFor(() => expect(texts(group(name))).toEqual(["ash", "Birch", "Cedar", "walnut"]));
  await user.click(screen.getByRole("button", { name: "Show newest first" }));
  expect(texts(group(name))).toEqual(["Cedar", "walnut", "Birch", "ash"]);
  cleanup();
  open(routes);
  expect(texts(await screen.findByRole("list", { name }))).toEqual(["Cedar", "walnut", "Birch", "ash"]);
  await user.click(screen.getByRole("button", { name: "Show A to Z" }));
  expect(texts(group(name))).toEqual(["ash", "Birch", "Cedar", "walnut"]);
});
