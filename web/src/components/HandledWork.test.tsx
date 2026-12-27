import "@testing-library/jest-dom/vitest";
import { learnedEntry } from "../lib/learned-fixtures";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, renderApp, type Routes } from "../test-utils";
import { Handled } from "./Handled";

const COUNTS = { set_aside: 4, read: 2, work: 2 };
const result = (id: string, extra: Partial<S["HandledWorkRow"]> = {}): S["HandledWorkRow"] => ({
  id,
  changeset: `CS-${id}`,
  title: `Back cover ${id}`,
  sentence: "Added the back-cover task.",
  source: "Inbox",
  source_id: "m",
  side: null,
  at: "2026-10-11T08:30:00+00:00",
  done_at: "2026-10-11T08:31:00+00:00",
  steps: 1,
  came: "in",
  standing: "done",
  ...extra,
});
const WORK: S["HandledWorkView"] = {
  query: "",
  kept_days: 30,
  page_rows: 25,
  counts: COUNTS,
  days: [
    { day: "2026-10-11", count: 1, items: [result("a")] },
    { day: "2026-10-09", count: 1, items: [result("b", { at: "2026-10-09T15:05:00+00:00" })] },
  ],
  unread: [],
};
const step = (index: number, title: string, extra: Partial<S["HandledWorkItem"]> = {}): S["HandledWorkItem"] => ({ index, title, status: "applied", kind: "action", record: `ACT-${index}`, version: null, quote: null, learned: false, ended: null, answer: null, ...extra });
const op = (index: number, title: string, extra: Partial<S["OpView"]> = {}): S["OpView"] => ({ index, op: "action.add", status: "applied", reason: null, group: `op${index}`, title, meta: { owners: [] }, evidence: null, record: { kind: "note", id: `NOTE-${index}` }, ask: null, ...extra });
const detail = (id: string, extra: Partial<S["HandledWorkDetail"]> = {}): S["HandledWorkDetail"] => ({
  id,
  changeset: `CS-${id}`,
  title: `Back cover ${id}`,
  sentence: "Added the back-cover task.",
  at: "2026-10-11T08:30:00+00:00",
  came: "in",
  standing: "done",
  can_reconsider: true,
  items: [step(0, "Send the cover proof")],
  source: "SRC-1",
  quote: "send the proof by Friday",
  reconsidering: null,
  ...extra,
});
/** The change behind a row, whole, as What changed draws its items. */
const whole = (id: string, ops: S["OpView"][] = [op(0, "Send the cover proof")]): S["ChangeItem"] =>
  ({ id, version: 1, dismissed: false, stage_task: false, first_go: false, refused: false, state: "done", views: [], waiting: null, created_at: "2026-10-11T08:30:00+00:00", note: null, source: "SRC-1", source_title: `Back cover ${id}`, changeset: { id: `CS-${id}`, summary: "", status: "applied", reviewed: true, trust: "untrusted", ops } }) as unknown as S["ChangeItem"];
const SOURCE: S["SourceView"] = { id: "SRC-1", title: "Back cover", kind: "email", trust: "untrusted", received_at: "2026-10-11T08:00:00+00:00", url: null, text: "Hello, please send the proof by Friday, thanks.", limit: null };
function open(extra: Routes = {}) {
  const calls = fakeApi({
    "GET handled/work?q=": () => WORK,
    "GET changes/a": () => whole("a"),
    "GET stages/requests": () => [],
    "GET stages/records": () => [],
    "GET knowledge/learned": () => ({ lines: [] }),
    "GET handled?tab=set_aside&q=": () => ({ tab: "set_aside", group: "kind", query: "", item: null, kept_days: 30, page_rows: 25, counts: COUNTS, kinds: [], groups: [] }),
    "GET silent-closes": () => ({ closes: [], measure: { total: 0, silent: 0, days: 30 } }),
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    ...extra,
  });
  renderApp(<Handled />);
  return calls;
}
const writes = (calls: ReturnType<typeof fakeApi>) => calls.filter((c) => c.route.split(" ")[0] !== "GET");

afterEach(cleanup);

const openRow = async (user: ReturnType<typeof userEvent.setup>, n = 1) => {
  await user.click(await screen.findByRole("button", { name: `What Helper did (${n}): Back cover a` }));
  return screen.findByRole("region", { name: "What was done: Back cover a" });
};

test("Handled opens on what the assistant did: a row for each thing, under its day, with what was done, the time, the source, the side and how it stands", async () => {
  const side: S["HandledWorkView"] = { ...WORK, days: [{ day: "2026-10-11", count: 2, items: [result("a", { side: "PRJ-1", steps: 12 }), result("c", { came: "asked", source: "", standing: "asks" })] }] };
  open({ "GET handled/work?q=": () => side, "GET setup/business": () => ({ business: true, name: "Second side", personal: "PRJ-p", sides: [{ project: "PRJ-1", kind: "business", name: "Second side", removable: false }], chosen: "work" }), "GET projects": () => [] });
  expect(await screen.findByRole("button", { name: "What Helper did 2" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("button", { name: "Set aside 4" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Read 2" })).toBeInTheDocument();
  expect(await screen.findByRole("heading", { level: 2, name: /Sun, Oct 11 · 2/ })).toBeInTheDocument();
  const row = screen.getByText("Back cover a").closest("li") as HTMLElement;
  expect(row).toHaveTextContent("Inbox");
  await waitFor(() => expect(row).toHaveTextContent("Second side"));
  expect(row).toHaveTextContent("Added the back-cover task.");
  expect(within(row).getByText("Done")).toBeInTheDocument();
  expect(within(row).getByRole("button", { name: "What Helper did (12): Back cover a" })).toHaveAttribute("aria-expanded", "false");
  const asked = screen.getByText("Back cover c").closest("li") as HTMLElement;
  expect(asked).toHaveTextContent("You asked for this");
  expect(within(asked).getByText("Asks you something")).toBeInTheDocument();
  // Nothing on the screen asks for an approval.
  expect(screen.queryByRole("button", { name: /Keep|Looks good|Dismiss/ })).toBeNull();
});

test("a row opens in place into every step, each with its own way back, and asks for nothing", async () => {
  const user = userEvent.setup();
  const items = [
    step(0, "Send the cover proof"),
    step(1, "The proof is due Friday", { kind: "fact" }),
    step(2, "Proofs go to the framer first", { kind: "lesson", record: "LES-1", version: 3, learned: true }),
    step(3, "Which printer is it?", { kind: "question", ended: "answered", answer: "The one in town" }),
    step(4, "Tell the framer", { status: "held", ended: "waiting" }),
  ];
  const calls = open({
    "GET handled/work/a": () => detail("a", { items }),
    "GET changes/a": () => whole("a", items.map((i) => op(i.index, i.title, { status: i.status }))),
    "POST changesets/CS-a/undo": () => ({ restored: [1], skipped: [], kept: [] }),
    "POST knowledge/LES-1/wrong": () => ({ changeset: "CS-w" }),
    "GET knowledge/LES-1/guesses": () => ({ entry: "LES-1", count: 0 }),
  });
  const region = await openRow(user);
  const steps = within(within(region).getByRole("list", { name: "Each thing done" }));
  for (const i of items) expect(steps.getAllByText(new RegExp(i.title.replace("?", "\\?"))).length, i.title).toBeGreaterThan(0);
  expect(region).toHaveTextContent("Answered: The one in town");
  expect(region).toHaveTextContent("Waiting for your answer.");
  expect(within(region).queryByRole("button", { name: /Keep|Looks good|^Yes/ })).toBeNull();
  await user.click(within(region).getByRole("button", { name: "Undo: The proof is due Friday" }));
  await waitFor(() => expect(calls.some((c) => c.route.startsWith("POST changesets/CS-a/"))).toBe(true));
  // The button goes with the undone step, so the cursor is put on the step.
  await waitFor(() => expect(document.activeElement).toBe(within(region).getByText("The proof is due Friday").closest("li")));
  await user.click(within(region).getByRole("button", { name: "That's wrong: Proofs go to the framer first" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST knowledge/LES-1/wrong")?.body).toEqual({ read_version: 3 }));
});

test("a learned step that was wrong stays, and the box under it takes what is right instead (S-2847)", async () => {
  const user = userEvent.setup();
  let ended: string | null = null;
  const one = () => step(0, "Proofs go to the framer first", { kind: "lesson", record: "LES-1", version: 3, learned: true, ...(ended ? { ended: ended as "taken_out" } : {}) });
  const every: S["Scope"] = { scope: "workspace", task_kinds: [], projects: [], people: [], except: [], records: [], filter: {} };
  const calls = open({
    "GET handled/work/a": () => detail("a", { items: [one()] }),
    "GET changes/a": () => whole("a", [op(0, "Proofs go to the framer first")]),
    "POST knowledge/LES-1/wrong": () => ((ended = "taken_out"), { changeset: "CS-w" }),
    "POST knowledge/LES-1/right": () => ({ changeset: "CS-r", entry: learnedEntry({ id: "LES-2", text: "Proofs go to the printer.", applies_to: every }), why: null, applies_to: every }),
    "GET knowledge/LES-1/guesses": () => ({ entry: "LES-1", count: 0 }),
  });
  const region = await openRow(user);
  await user.click(within(region).getByRole("button", { name: "That's wrong: Proofs go to the framer first" }));
  await user.type(await within(region).findByRole("textbox", { name: /What's right instead\?/ }), "Proofs go to the printer.{enter}");
  expect(await within(region).findByText("You said: Proofs go to the printer.")).toBeInTheDocument();
  expect(calls.find((c) => c.route === "POST knowledge/LES-1/right")?.body).toEqual({ words: "Proofs go to the printer.", confirmed: false });
});

test("a long row shows the first steps and says how many more there are, one press away", async () => {
  const user = userEvent.setup();
  const items = Array.from({ length: 13 }, (_, i) => step(i, `Step number ${i + 1}`));
  open({ "GET handled/work?q=": () => ({ ...WORK, days: [{ day: "2026-10-11", count: 1, items: [result("a", { steps: 13 })] }] }), "GET handled/work/a": () => detail("a", { items }), "GET changes/a": () => whole("a", items.map((i) => op(i.index, i.title))) });
  const region = await openRow(user, 13);
  expect(within(region).queryByText("Step number 11")).toBeNull();
  await user.click(within(region).getByRole("button", { name: "3 more" }));
  expect(await within(region).findByText("Step number 13")).toBeInTheDocument();
});

test("a learned step the person took out says so and can be used again", async () => {
  const user = userEvent.setup();
  const items = [step(0, "Proofs go to the framer first", { kind: "lesson", record: "LES-1", version: 4, learned: true, ended: "taken_out" })];
  const calls = open({ "GET handled/work/a": () => detail("a", { items }), "GET changes/a": () => whole("a", [op(0, items[0].title)]), "POST knowledge/LES-1/reuse": () => ({ changeset: "CS-r" }) });
  const region = await openRow(user);
  expect(region).toHaveTextContent("No longer used.");
  await user.click(within(region).getByRole("button", { name: "Use again: Proofs go to the framer first" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST knowledge/LES-1/reuse")).toBe(true));
});

test("a step that was set aside as it was learned says it was never used, and offers Use it (S-2800)", async () => {
  const user = userEvent.setup();
  const items = [step(0, "Fernhill: an electric utility", { kind: "glossary_entry", record: "GLOSS-1", version: 1, learned: true, ended: "not_used" })];
  const calls = open({ "GET handled/work/a": () => detail("a", { items }), "GET changes/a": () => whole("a", [op(0, items[0].title)]), "POST knowledge/GLOSS-1/reuse": () => ({ changeset: "CS-r" }) });
  const region = await openRow(user);
  expect(region).toHaveTextContent("Set aside, not used.");
  await user.click(within(region).getByRole("button", { name: "Use it: Fernhill: an electric utility" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST knowledge/GLOSS-1/reuse")).toBe(true));
});

test("what came in opens at the words the work cites and makes no write call", async () => {
  const user = userEvent.setup();
  const calls = open({ "GET handled/work/a": () => detail("a"), "GET sources/SRC-1": () => SOURCE });
  const region = await openRow(user);
  await user.click(within(region).getByRole("button", { name: "Show it" }));
  const quote = await screen.findByText("send the proof by Friday");
  expect(quote.tagName).toBe("MARK");
  expect(calls.some((c) => c.route === "GET sources/SRC-1")).toBe(true);
  expect(writes(calls)).toEqual([]);
});

test("Ask to reconsider asks once, names the work in its receipt, and a second press while it is out asks nothing more, and Undo takes it back", async () => {
  const user = userEvent.setup();
  const calls = open({
    "GET handled/work/a": () => detail("a"),
    "POST handled/work/a/reconsider": () => ({ request: "REQ-new", title: "Back cover a", already: false }),
    "POST handled/work/REQ-new/reconsider/undo": () => ({ ok: "REQ-new" }),
  });
  await openRow(user);
  const ask = await screen.findByRole("button", { name: "Ask Helper to reconsider Back cover a" });
  await user.dblClick(ask);
  expect(calls.filter((c) => c.route === "POST handled/work/a/reconsider")).toHaveLength(1);
  expect(await screen.findByText("Asked Helper to reconsider Back cover a. Helper is on it.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST handled/work/REQ-new/reconsider/undo")).toBe(true));
});

test("a result already being reconsidered says so and offers no second ask", async () => {
  const user = userEvent.setup();
  open({ "GET handled/work/a": () => detail("a", { reconsidering: "REQ-new" }) });
  await openRow(user);
  expect(await screen.findByText("Helper is reconsidering this.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Ask Helper to reconsider Back cover a" })).toBeDisabled();
});

test("items not read yet are one line that says how many, and the items are behind Show them", async () => {
  const unread: S["HandledWorkView"] = { ...WORK, unread: [{ id: "REQ-u", title: "Welcome mail", source: "Inbox", source_id: "m", side: null, at: "2026-10-11T08:30:00+00:00", reading: "not_read" }] };
  open({ "GET handled/work?q=": () => unread });
  expect(await screen.findByText("1 item isn't read yet")).toBeInTheDocument();
  expect(screen.queryByText("Welcome mail")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Show them" }));
  expect(await screen.findByText("Welcome mail")).toBeInTheDocument();
});

test("with nothing taken care of the view says so, and a search that finds nothing says that instead", async () => {
  const none: S["HandledWorkView"] = { ...WORK, days: [], counts: { ...COUNTS, work: 0 } };
  open({ "GET handled/work?q=": () => none });
  expect(await screen.findByText("Nothing has been taken care of yet. What your assistant does with what comes in is listed here.")).toBeInTheDocument();
  expect(screen.queryByRole("searchbox")).toBeNull();
});
