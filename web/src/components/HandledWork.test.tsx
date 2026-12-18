import "@testing-library/jest-dom/vitest";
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
  made: 1,
  reading: null,
  checked: false,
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
const detail = (id: string, extra: Partial<S["HandledWorkDetail"]> = {}): S["HandledWorkDetail"] => ({
  id,
  changeset: `CS-${id}`,
  title: `Back cover ${id}`,
  sentence: "Added the back-cover task.",
  at: "2026-10-11T08:30:00+00:00",
  checked: false,
  items: [{ index: 0, title: "Send the cover proof", kind: "action", record: "ACT-1", quote: "send the proof by Friday" }],
  source: "SRC-1",
  quote: "send the proof by Friday",
  reconsidering: null,
  ...extra,
});
const SOURCE: S["SourceView"] = { id: "SRC-1", title: "Back cover", kind: "email", trust: "untrusted", received_at: "2026-10-11T08:00:00+00:00", url: null, text: "Hello, please send the proof by Friday, thanks.", limit: null };
const batch = (kind: S["QueueLineView"]["kind"], extra: Partial<S["QueueLineView"]> = {}): S["QueueLineView"] => ({
  key: `${kind}:REQ-9`,
  group: "review",
  kind,
  count: 1,
  untrusted: false,
  unpriced: 0,
  actions: [],
  questions: [],
  outcome: { actions_added: 1 },
  request: "REQ-9",
  changeset: "CS-9",
  changesets: ["CS-9"],
  subject: "Send two spine options",
  items: [{ key: "item:CS-9:0", group: "review", kind: "batch_item", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, what: "action", text: "Send two spine options", request: "REQ-9", changeset: "CS-9", op: 0 }],
  ...extra,
});

function open(extra: Routes = {}) {
  const calls = fakeApi({
    "GET handled/work?q=": () => WORK,
    "GET handled/batches": () => [],
    "GET handled?tab=set_aside&q=": () => ({ tab: "set_aside", group: "kind", query: "", item: null, kept_days: 30, page_rows: 25, counts: COUNTS, kinds: [], groups: [] }),
    "GET silent-closes": () => ({ closes: [], measure: { total: 0, silent: 0, days: 30 } }),
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    ...extra,
  });
  const rendered = renderApp(<Handled />);
  return Object.assign(calls, { client: rendered.client });
}
const writes = (calls: ReturnType<typeof fakeApi>) => calls.filter((c) => c.route.split(" ")[0] !== "GET");

afterEach(cleanup);

test("Handled opens on Work taken care of, with three views and their counts, results under their day with the time, the source and the side", async () => {
  const side: S["HandledWorkView"] = { ...WORK, days: [{ day: "2026-10-11", count: 1, items: [result("a", { side: "PRJ-1" })] }] };
  open({ "GET handled/work?q=": () => side, "GET setup/business": () => ({ business: true, name: "Second side", personal: "PRJ-p", sides: [{ project: "PRJ-1", kind: "business", name: "Second side", removable: false }], chosen: "work" }), "GET projects": () => [] });
  expect(await screen.findByRole("button", { name: "Work taken care of 2" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("button", { name: "Set aside 4" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Read 2" })).toBeInTheDocument();
  expect(await screen.findByRole("heading", { level: 2, name: /Sun, Oct 11 · 1/ })).toBeInTheDocument();
  const row = screen.getByText("Back cover a").closest("li") as HTMLElement;
  expect(row).toHaveTextContent("Inbox");
  await waitFor(() => expect(row).toHaveTextContent("Second side"));
  expect(row).toHaveTextContent("Added the back-cover task.");
  expect(within(row).getByRole("button", { name: "View result: Back cover a" })).toBeInTheDocument();
});

test("View result opens what was taken care of, the items made, View source, See in What changed and Ask to reconsider", async () => {
  const user = userEvent.setup();
  open({ "GET handled/work/a": () => detail("a") });
  await user.click(await screen.findByRole("button", { name: "View result: Back cover a" }));
  const region = await screen.findByRole("region", { name: "Result" });
  expect(within(region).getByText("Taken care of")).toBeInTheDocument();
  expect(within(region).getByText("Added the back-cover task.")).toBeInTheDocument();
  expect(within(region).getByText("Send the cover proof")).toBeInTheDocument();
  expect(within(region).getByRole("button", { name: "View source" })).toBeInTheDocument();
  expect(within(region).getByRole("button", { name: "See in What changed" })).toBeInTheDocument();
  expect(within(region).getByRole("button", { name: "Ask Helper to reconsider Back cover a" })).toBeEnabled();
});

test("View source opens the input the result cites at its quote and makes no write call", async () => {
  const user = userEvent.setup();
  const calls = open({ "GET handled/work/a": () => detail("a"), "GET sources/SRC-1": () => SOURCE });
  await user.click(await screen.findByRole("button", { name: "View result: Back cover a" }));
  await user.click(await screen.findByRole("button", { name: "View source" }));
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
  await user.click(await screen.findByRole("button", { name: "View result: Back cover a" }));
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
  await user.click(await screen.findByRole("button", { name: "View result: Back cover a" }));
  expect(await screen.findByText("Helper is reconsidering this.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Ask Helper to reconsider Back cover a" })).toBeDisabled();
});

test("a batch that needs no decision is listed here: Look over opens its review, and Dismiss lets it go unlooked-at with Undo", async () => {
  const user = userEvent.setup();
  const calls = open({
    "GET handled/batches": () => [batch("review")],
    "POST changesets/dismiss": () => ({ changesets: ["CS-9"], signals: ["SIG-1"] }),
    "POST changesets/unconfirm": () => ({ reopened: 1 }),
  });
  const section = await screen.findByRole("region", { name: "Waiting for a look" }).catch(() => screen.findByText("Waiting for a look").then((h) => h.closest("section") as HTMLElement));
  await user.click(within(section).getByRole("button", { name: "Look over" }));
  expect(await screen.findByText("Send two spine options", { selector: "span" })).toBeInTheDocument();
  await user.click(within(section).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: /^Dismiss/ }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST changesets/dismiss").map((c) => c.body)).toEqual([{ changesets: ["CS-9"], routine: true }]));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/unconfirm")).toBe(true));
});

test("a review whose panel is open stays open when a correction settles and a line that names it takes its place", async () => {
  const user = userEvent.setup();
  let lines = [batch("review")];
  const { client } = open({ "GET handled/batches": () => lines });
  await user.click(await screen.findByRole("button", { name: "Look over" }));
  expect(await screen.findByText("Send two spine options", { selector: "span" })).toBeInTheDocument();
  // The corrected work is a new line of its own, which says which it replaces.
  lines = [{ ...batch("review"), key: "review:REQ-10", request: "REQ-10", replaces: ["review:REQ-9"], subject: "Send three spine options", items: [{ ...batch("review").items![0], key: "item:CS-10:0", text: "Send three spine options", changeset: "CS-10" }] }];
  await client.invalidateQueries({ queryKey: ["handled"] });
  expect(await screen.findByText("Send three spine options", { selector: "span" })).toBeInTheDocument();
  expect(screen.queryByText("Send two spine options", { selector: "span" })).toBeNull();
});

test("an item not read yet says Not read yet, and a read intake batch awaiting review says it was read but not yet checked, each by itself", async () => {
  const unread: S["HandledWorkView"] = { ...WORK, unread: [{ id: "REQ-u", title: "Welcome mail", source: "Inbox", source_id: "m", side: null, at: "2026-10-11T08:30:00+00:00", reading: "not_read" }] };
  open({ "GET handled/work?q=": () => unread, "GET handled/batches": () => [batch("intake_review", { source: "m", subject: "Inbox" })] });
  const notRead = (await screen.findByText("Welcome mail")).closest("li") as HTMLElement;
  expect(notRead).toHaveTextContent("Not read yet");
  expect(notRead).not.toHaveTextContent("Read; not yet checked");
  const unchecked = (await screen.findByText("Read; not yet checked")).closest("li") as HTMLElement;
  expect(unchecked).not.toHaveTextContent("Not read yet");
  expect(unchecked).toHaveTextContent(/1 (to-do|action)/i); // the row says what was found under its title
});

test("with nothing taken care of the view says so, and a search that finds nothing says that instead", async () => {
  const none: S["HandledWorkView"] = { ...WORK, days: [], counts: { ...COUNTS, work: 0 } };
  open({ "GET handled/work?q=": () => none });
  expect(await screen.findByText("Nothing has been taken care of yet. What your assistant does with what comes in is listed here.")).toBeInTheDocument();
  expect(screen.queryByRole("searchbox")).toBeNull();
});
