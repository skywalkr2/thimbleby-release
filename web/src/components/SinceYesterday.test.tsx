import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { Refuse, besidePane, fakeApi, renderApp, type Routes } from "../test-utils";
import { SinceYesterday } from "./SinceYesterday";
import { DidScreen } from "./DidScreen";
import { WhatChanged } from "./WhatChanged";

// What changed since yesterday (design 6.32, 6.35): one row for each thing done on the person's behalf, in the assistant's
// words with the quote and who said it, the act as the title and the reason on the meta line, Undo as the row's one action
// (Open when there is nothing to undo, otherwise in the menu), an unseen close marked in words, and opening the list marks it
// seen as it was drawn.

type Entry = S["SinceEntryView"];

const entry = (over: Partial<Entry>): Entry => ({
  ref: "changeset:CS-1:0",
  act: "closed",
  title: "Send the floor plan",
  when: "2026-10-18T19:00:00Z",
  because: "said",
  seen: false,
  undo: "changeset",
  quote: "it went out this morning",
  said_by: "PER-2",
  said_by_name: "Ana Cole",
  by_you: false,
  record: { kind: "action", id: "ACT-1" },
  changeset: "CS-1",
  op: 0,
  ...over,
});

const CLOSED = entry({});
const MOVED = entry({
  ref: "changeset:CS-2:0",
  act: "moved",
  title: "Book the venue",
  quote: "let's say October 30",
  day: "2026-10-30",
  seen: true,
  record: { kind: "action", id: "ACT-2" },
  changeset: "CS-2",
});
const ADDED = entry({ ref: "changeset:CS-3:0", act: "added", title: "Order the flowers", quote: "I will order the flowers", by_you: true, record: { kind: "action", id: "ACT-3" }, changeset: "CS-3" });
const SORTED = entry({
  ref: "snapshot:SNAP-1",
  act: "set_aside",
  title: "Autumn sale",
  because: "sorting",
  reason: "it is bulk mail",
  quote: null,
  said_by: null,
  said_by_name: null,
  record: null,
  changeset: null,
  op: null,
  snapshot: "SNAP-1",
  undo: "set_aside",
  version: 4,
});
const RULED = entry({
  ref: "request:REQ-1",
  act: "closed",
  title: "Plan",
  because: "rule",
  reason: "only spacing changed",
  quote: null,
  said_by: null,
  said_by_name: null,
  record: null,
  changeset: null,
  op: null,
  request: "REQ-1",
  undo: "closer_look",
  version: 2,
});
const REPLIED = entry({ ref: "changeset:CS-4:0", act: "closed", title: "Tell the shop when the proofs ship", because: "replied", day: "2026-10-18", by_you: true, quote: "The proofs ship November 3.", changeset: "CS-4" });

function view(entries: Entry[]): S["SinceYesterdayView"] {
  return { as_of: "2026-10-19T16:00:00Z", since: "2026-10-18T07:00:00Z", unseen: entries.filter((e) => !e.seen).length, entries };
}

function open(entries: Entry[], extra: Routes = {}) {
  const calls = fakeApi({
    "GET since-yesterday": () => view(entries),
    "POST since-yesterday/seen": () => ({ ok: "seen" }),
    "GET today/queue": () => [],
    ...extra,
  });
  const onOpenRecord = vi.fn();
  renderApp(<SinceYesterday onOpenRecord={onOpenRecord} />);
  return { calls, onOpenRecord };
}

// A test that gives the detail room beside the list (from 1024px) gives the window back to the next test.
afterEach(() => vi.unstubAllGlobals());

const rows = () => within(screen.getByRole("group", { name: "What changed since yesterday" })).getAllByRole("listitem");
/** Every entry's row, by its words: what was already seen is folded away while something is new. */
const everyRow = async () => {
  const fold = screen.queryByRole("button", { name: /you have already seen$/ });
  if (fold) await userEvent.click(fold);
  const all = [...document.querySelectorAll<HTMLElement>("[data-since-entry]")];
  return (words: string) => all.find((r) => r.textContent?.includes(words)) as HTMLElement;
};
const body = (calls: ReturnType<typeof fakeApi>, route: string) => calls.find((c) => c.route === route)?.body;

test("each row says the act and its reason in the assistant's voice, with the quote and who said it", async () => {
  open([CLOSED, MOVED, ADDED, REPLIED]);
  expect(await screen.findByRole("heading", { level: 1, name: "Since yesterday" })).toBeInTheDocument();
  await screen.findByRole("group", { name: "What changed since yesterday" });
  const row = await everyRow();
  const [closed, moved, added, replied] = ["Send the floor plan", "Book the venue", "Order the flowers", "Tell the shop"].map(row);
  expect(closed).toHaveTextContent("Closed “Send the floor plan”");
  expect(closed).toHaveTextContent("Ana Cole said “it went out this morning”");
  expect(moved).toHaveTextContent("Moved “Book the venue” to");
  expect(moved).toHaveTextContent("Ana Cole said “let's say October 30”");
  expect(added).toHaveTextContent("Added “Order the flowers”");
  expect(added).toHaveTextContent("You said “I will order the flowers”");
  expect(replied).toHaveTextContent("Closed “Tell the shop when the proofs ship”");
  expect(replied).toHaveTextContent("You replied on");
  // The reason is the row's meta line, not part of its title.
  expect(closed.querySelector("[data-row-title]")?.textContent).toBe("Closed “Send the floor plan”");
});

test("every row has a glyph in its leading slot, as its loading rows do", async () => {
  open([CLOSED, MOVED]);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  for (const row of rows()) expect(row.querySelector("[data-row-lead] svg")).not.toBeNull();
});

test("a date in a row's words reads as a day, never in its raw form", async () => {
  open([entry({ act: "added", title: "Send the revised budget by 2026-11-05.", quote: "I will send the revised budget", by_you: true })]);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  const [added] = rows();
  expect(added).toHaveTextContent(/Added “Send the revised budget by .*5\.”/);
  expect(added.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}/);
});

test("a close the person has not seen says so in words, and what was seen or isn't a close does not", async () => {
  open([CLOSED, MOVED, ADDED]);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  const row = await everyRow();
  const [closed, moved, added] = ["Send the floor plan", "Book the venue", "Order the flowers"].map(row);
  expect(closed).toHaveTextContent("Closed since you last looked");
  expect(moved).not.toHaveTextContent("Closed since you last looked");
  expect(added).not.toHaveTextContent("Closed since you last looked");
});

test("a rule says which kind of rule closed it and why", async () => {
  open([RULED]);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  const [ruled] = rows();
  expect(ruled).toHaveTextContent("Closed “Plan”");
  expect(ruled).toHaveTextContent("A rule closed it (only spacing changed)");
});

// Set-aside mail is not a change to the person's work: with one real change and many messages set aside, the list has
// one row for the change and one summary row that opens Handled for you, and the count is of real changes.
test("one change and many set-aside messages are one row for the change and one summary row", async () => {
  const many = Array.from({ length: 24 }, (_, n) => entry({ ...SORTED, ref: `snapshot:SNAP-${n}`, snapshot: `SNAP-${n}`, title: `Sale ${n}` }));
  open([CLOSED, ...many]);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  expect(rows()).toHaveLength(1);
  expect(rows()[0]).toHaveTextContent("Send the floor plan");
  const summary = document.querySelector("[data-since-set-aside]") as HTMLElement;
  expect(summary).toHaveTextContent("24 messages set aside since yesterday");
  expect(within(summary).getByRole("link", { name: "See what was taken care of" })).toHaveAttribute("href", expect.stringContaining("work/handled"));
  expect(document.querySelector("[data-since-count]")).toHaveTextContent("1 change");
  expect(screen.queryByText(/Autumn sale|Sale 3/)).toBeNull();
});

// Today's line counts what the person hasn't seen: the list it opens gives the same number, and says apart what it also lists.
test("the count over the list is Today's: what was already seen is said apart from it", async () => {
  open([CLOSED, MOVED, ADDED]);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  expect(document.querySelector("[data-since-count]")).toHaveTextContent("2 changes");
  expect(document.querySelector("[data-since-seen]")).toHaveTextContent("1 you have already seen");
});

test("with only set-aside mail the summary row is there and no change is listed", async () => {
  open([SORTED]);
  expect(await screen.findByText("1 message set aside since yesterday")).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "What changed since yesterday" })).toBeNull();
});

test("Undo is the row's one button and Open is in its menu", async () => {
  const user = userEvent.setup();
  const { onOpenRecord } = open([CLOSED]);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  const [row] = rows();
  const buttons = within(row).getAllByRole("button");
  expect(buttons.map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual(["Undo: Send the floor plan", "More actions for Send the floor plan"]);
  await user.click(within(row).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Open" }));
  expect(onOpenRecord).toHaveBeenCalledWith("action", "ACT-1");
});

test("a row with nothing to undo keeps Open as its one button", async () => {
  const user = userEvent.setup();
  const { onOpenRecord } = open([entry({ undo: null, changeset: null, op: null })]);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  await user.click(within(rows()[0]).getByRole("button", { name: "Open: Send the floor plan" }));
  expect(onOpenRecord).toHaveBeenCalledWith("action", "ACT-1");
});

test("an item changed since keeps the day the assistant gave it, says so, and has Open and no Undo", async () => {
  const user = userEvent.setup();
  const { onOpenRecord } = open([
    { ...MOVED, changed_since: "you", undo: null },
    entry({ changed_since: "other", undo: null }),
    ADDED,
  ]);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  const row = await everyRow();
  const [moved, closed, added] = ["Book the venue", "Send the floor plan", "Order the flowers"].map(row);
  expect(moved).toHaveTextContent(/October 30|Oct 30/);
  expect(moved).toHaveTextContent("You changed it since");
  expect(closed).toHaveTextContent("It has changed since");
  expect(added).not.toHaveTextContent("changed it since");
  expect(within(moved).queryByRole("button", { name: /^Undo/ })).toBeNull();
  await user.click(within(moved).getByRole("button", { name: "Open: Book the venue" }));
  expect(onOpenRecord).toHaveBeenCalledWith("action", "ACT-2");
});

test("from 1024px Open shows the record in the detail beside the list, as the screen's other tabs do, and Close puts the list back alone (S-1653)", async () => {
  besidePane();
  const user = userEvent.setup();
  const { onOpenRecord } = open([entry({ undo: null, changeset: null, op: null })], {
    "GET record?kind=action&id=ACT-1": () => ({ kind: "action", id: "ACT-1", version: 1, fields: { id: "ACT-1", text: "Send the floor plan" }, long_text: [] }),
  });
  await screen.findByRole("group", { name: "What changed since yesterday" });
  expect(screen.queryByRole("complementary", { name: "Send the floor plan" })).toBeNull();
  await user.click(within(rows()[0]).getByRole("button", { name: "Open: Send the floor plan" }));
  const pane = await screen.findByRole("complementary", { name: "Send the floor plan" });
  // The list stays where it was, beside the pane, and the screen did not move to the record's own page.
  expect(screen.getByRole("group", { name: "What changed since yesterday" })).toBeInTheDocument();
  expect(onOpenRecord).not.toHaveBeenCalled();
  expect(within(pane).getByRole("link", { name: "Send the floor plan" })).toHaveAttribute("href", expect.stringContaining("ACT-1"));
  await user.click(within(pane).getByRole("button", { name: /Close/ }));
  await waitFor(() => expect(screen.queryByRole("complementary", { name: "Send the floor plan" })).toBeNull());
});

test("Undo undoes that one op, says so, and the row leaves the list", async () => {
  const user = userEvent.setup();
  const { calls } = open([CLOSED, ADDED], { "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [] }) });
  await screen.findByRole("group", { name: "What changed since yesterday" });
  await user.click(within(rows()[0]).getByRole("button", { name: "Undo: Send the floor plan" }));
  await waitFor(() => expect(body(calls, "POST changesets/CS-1/undo")).toEqual({ ops: [0] }));
  expect(await screen.findByText("Undone: Send the floor plan.")).toBeInTheDocument();
  expect(rows()).toHaveLength(1);
  expect(rows()[0]).toHaveTextContent("Order the flowers");
});

test("an undo that was skipped because the record changed says so and keeps the row", async () => {
  const user = userEvent.setup();
  open([CLOSED], { "POST changesets/CS-1/undo": () => ({ restored: [], skipped: [{ ops: [0], reason: "changed" }] }) });
  await screen.findByRole("group", { name: "What changed since yesterday" });
  await user.click(within(rows()[0]).getByRole("button", { name: "Undo: Send the floor plan" }));
  expect(await screen.findByText("Couldn't undo this because it has changed since.")).toBeInTheDocument();
  expect(rows()).toHaveLength(1);
});

test("a rule's close offers a closer look with the version that was read", async () => {
  const user = userEvent.setup();
  const { calls } = open([RULED], {
    "POST requests/REQ-1/closer-look": () => ({ id: "REQ-1" }),
  });
  await screen.findByRole("group", { name: "What changed since yesterday" });
  await user.click(within(rows()[0]).getByRole("button", { name: "Take a closer look: Plan" }));
  await waitFor(() => expect(body(calls, "POST requests/REQ-1/closer-look")).toEqual({ read_version: 2 }));
});

test("opening the list marks it seen as it was drawn", async () => {
  const { calls } = open([CLOSED]);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  await waitFor(() => expect(body(calls, "POST since-yesterday/seen")).toEqual({ until: "2026-10-19T16:00:00Z" }));
});

test("an empty list says nothing changed and has nothing to mark", async () => {
  const { calls } = open([]);
  expect(await screen.findByText("Nothing new since yesterday, or since you last looked.")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST since-yesterday/seen")).toBe(false);
});

test("a list that can't be loaded says so and can be tried again", async () => {
  const user = userEvent.setup();
  let ok = false;
  fakeApi({ "GET since-yesterday": () => (ok ? view([CLOSED]) : new Refuse(500, "no")), "POST since-yesterday/seen": () => ({ ok: "seen" }), "GET today/queue": () => [] });
  renderApp(<SinceYesterday onOpenRecord={vi.fn()} />);
  expect(await screen.findByText("The list couldn't be loaded.")).toBeInTheDocument();
  ok = true;
  await user.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText(/Closed “Send the floor plan”/)).toBeInTheDocument();
});

test("What the assistant did is one screen: one title, three tabs that open each list, and the list's own heading is not a second title", async () => {
  fakeApi({ "GET changes": () => [], "GET stages/records": () => [], "GET stages/ready": () => [], "GET stages/requests": () => [], "GET watch": () => [] });
  renderApp(
    <DidScreen current="work/changed">
      <WhatChanged />
    </DidScreen>,
  );
  expect(await screen.findByRole("heading", { level: 1, name: "What Helper did" })).toBeInTheDocument();
  // The list keeps its heading for a screen reader, one level down.
  expect(screen.getByRole("heading", { level: 2, name: "What changed" })).toBeInTheDocument();
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  const tabs = within(screen.getByRole("group", { name: "What Helper did, by view" }));
  expect(tabs.getAllByRole("button").map((b) => b.textContent)).toEqual(["Since yesterday", "Changes", "Taken care of"]);
  expect(tabs.getByRole("button", { name: "Changes" })).toHaveAttribute("aria-pressed", "true");
  await userEvent.click(tabs.getByRole("button", { name: "Since yesterday" }));
  expect(window.location.hash).toMatch(/work\/since$/);
});

const FILED = {
  by: "name" as const,
  word: "Salt Orchard",
  project: "PRJ-1",
  project_name: "Business",
  move_to: "PRJ-2",
  move_to_name: "Personal",
  same_message: 0,
  field: "project" as const,
  version: 3,
};
const ADDED_BY_WORDS = entry({ ref: "changeset:CS-9:0", act: "added", title: "Order the cider", record: { kind: "action", id: "ACT-9" }, changeset: "CS-9", filed: FILED });

test("an item filed by words says why on its row, and Move to the other side is in the menu", async () => {
  const user = userEvent.setup();
  open([ADDED_BY_WORDS, ADDED]);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  const [filed, plain] = rows();
  expect(filed).toHaveTextContent("Filed under Business: it names Salt Orchard");
  expect(plain).not.toHaveTextContent("Filed under");
  // The row keeps its one button; Move is a menu item.
  expect(within(filed).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual(["Undo: Order the cider", "More actions for Order the cider"]);
  await user.click(within(filed).getByRole("button", { name: /More actions for/ }));
  expect(await screen.findByRole("menuitem", { name: "Move to Personal" })).toBeInTheDocument();
});

test("a sender's domain that filed an item is said as where it is from", async () => {
  open([entry({ ...ADDED_BY_WORDS, filed: { ...FILED, by: "domain", word: "example.com" } })]);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  expect(rows()[0]).toHaveTextContent("Filed under Business: it's from example.com");
});

test("an item filed on a side reads as in the side and in no project", async () => {
  open([
    entry({ ...ADDED_BY_WORDS, filed: { ...FILED, side_name: "Business" } }),
    entry({ ...ADDED_BY_WORDS, ref: "changeset:CS-9:1", filed: { ...FILED, by: "domain", word: "example.com", side_name: "Business" } }),
  ]);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  expect(rows()[0]).toHaveTextContent("Filed in Business, not in a project: it names Salt Orchard");
  expect(rows()[1]).toHaveTextContent("Filed in Business, not in a project: it's from example.com");
});

test("Move edits the item's project as the person, says so with Undo, and the row no longer says why", async () => {
  const user = userEvent.setup();
  const { calls } = open([ADDED_BY_WORDS], {
    "POST records/edit": () => ({ changeset: "CS-20" }),
    "POST changesets/CS-20/undo": () => ({ restored: ["ACT-9"], skipped: [] }),
    // Personal is the other side, so moving there says only where it went.
    "GET setup/business": () => ({ business: true, name: "Business", personal: "PRJ-2", sides: [{ project: "PRJ-1", kind: "business", name: "Business", removable: false, filed: 0 }], chosen: "work" }),
  });
  await screen.findByRole("group", { name: "What changed since yesterday" });
  await user.click(within(rows()[0]).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Move to Personal" }));
  await waitFor(() => expect(body(calls, "POST records/edit")).toEqual({ kind: "action", id: "ACT-9", fields: { project: "PRJ-2" }, read_version: 3 }));
  expect(await screen.findByText("Moved to Personal.")).toBeInTheDocument();
  expect(rows()[0]).not.toHaveTextContent("Filed under");
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-20/undo")).toBe(true));
});

test("with several other sides the row's menu has Move to… over a list of them, and one moves the item there", async () => {
  const user = userEvent.setup();
  const many = {
    ...FILED,
    move_to: null,
    move_to_name: null,
    move_options: [
      { project: "PRJ-2", name: "Personal" },
      { project: "PRJ-3", name: "Lantern Works" },
    ],
  };
  const { calls } = open([entry({ ...ADDED_BY_WORDS, filed: many })], {
    "POST records/edit": () => ({ changeset: "CS-21" }),
    "POST changesets/CS-21/undo": () => ({ restored: ["ACT-9"], skipped: [] }),
  });
  await screen.findByRole("group", { name: "What changed since yesterday" });
  await user.click(within(rows()[0]).getByRole("button", { name: /More actions for/ }));
  // No "Move to Personal" or "Move to Lantern Works": one titled list holds them.
  expect(screen.queryByRole("menuitem", { name: /^Move to / })).toBeNull();
  expect(await screen.findByText("Move to…")).toBeInTheDocument();
  expect(screen.getAllByRole("menuitem").map((m) => m.textContent)).toEqual(expect.arrayContaining(["Personal", "Lantern Works"]));
  await user.click(screen.getByRole("menuitem", { name: "Lantern Works" }));
  await waitFor(() => expect(body(calls, "POST records/edit")).toEqual({ kind: "action", id: "ACT-9", fields: { project: "PRJ-3" }, read_version: 3 }));
  expect(await screen.findByText("Moved 1 item to Lantern Works. It is now visible with Lantern Works's work.")).toBeInTheDocument();
});

const JUDGED = {
  by: "judgment" as const,
  word: null,
  project: "PRJ-1",
  project_name: "Business",
  side_name: "Business",
  move_to: null,
  move_to_name: null,
  move_options: [{ project: "PRJ-2", name: "Personal" }],
  same_message: 2,
  field: "project" as const,
  version: 3,
};

test("an item Reginald filed by its own judgment says so, and Wrong side? moves it with its message, with Undo and what was learned", async () => {
  const user = userEvent.setup();
  const { calls } = open([entry({ ...ADDED_BY_WORDS, filed: JUDGED })], {
    "POST filing/wrong-side": () => ({ changeset: "CS-30", count: 3, lesson: "LES-1" }),
    "POST changesets/CS-30/undo": () => ({ restored: ["ACT-9"], skipped: [] }),
  });
  await screen.findByRole("group", { name: "What changed since yesterday" });
  expect(rows()[0]).toHaveTextContent("Filed in Business by");
  expect(rows()[0]).not.toHaveTextContent("it names");
  await user.click(within(rows()[0]).getByRole("button", { name: /More actions for/ }));
  expect(await screen.findByText("Wrong side?")).toBeInTheDocument();
  expect(screen.getByRole("menuitem", { name: "It belongs on Personal" })).toBeInTheDocument();
  await user.click(screen.getByRole("menuitem", { name: "All 3 from this message belong on Personal" }));
  await waitFor(() => expect(body(calls, "POST filing/wrong-side")).toEqual({ kind: "action", id: "ACT-9", side: "PRJ-2", read_version: 3, with_message: true }));
  expect(await screen.findByText(/Moved 3 items to Personal\..*will file mail like this on Personal/)).toBeInTheDocument();
  expect(rows()[0]).not.toHaveTextContent("Filed in");
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-30/undo")).toBe(true));
});

test("Wrong side? with nothing else from the message offers only the sides, and moves just the item", async () => {
  const user = userEvent.setup();
  const { calls } = open([entry({ ...ADDED_BY_WORDS, filed: { ...JUDGED, same_message: 0 } })], {
    "POST filing/wrong-side": () => ({ changeset: "CS-31", count: 1, lesson: null }),
  });
  await screen.findByRole("group", { name: "What changed since yesterday" });
  await user.click(within(rows()[0]).getByRole("button", { name: /More actions for/ }));
  expect(screen.queryByRole("menuitem", { name: /from this message/ })).toBeNull();
  await user.click(await screen.findByRole("menuitem", { name: "It belongs on Personal" }));
  await waitFor(() => expect(body(calls, "POST filing/wrong-side")).toMatchObject({ with_message: false }));
});

const listBody = (entries: Entry[]) => ({ as_of: "2026-10-19T07:00:00Z", since: "2026-10-17T00:00:00Z", unseen: 0, entries });

test("the list says how many changes and how many closes are unseen, and is grouped by the day each was done", async () => {
  const one = entry({ ref: "a", act: "added", seen: true });
  const two = entry({ ref: "b", when: "2026-10-17T19:00:00Z", seen: false });
  fakeApi({ "GET since-yesterday": () => listBody([one, two]) });
  renderApp(<SinceYesterday onOpenRecord={vi.fn()} />);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  expect(screen.getByText("1 change")).toBeInTheDocument();
  expect(screen.getByText("1 you have already seen")).toBeInTheDocument();
  expect(screen.getByText(/1 closed since you last looked/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Show 1 you have already seen" }));
  expect(document.querySelectorAll("[data-since-day]")).toHaveLength(1);
});

test("what is new stands first, together and above everything else, and what was already seen waits in a fold", async () => {
  const seen = entry({ ref: "a", title: "Seen this morning", when: "2026-10-19T06:00:00Z", seen: true });
  const fresh = entry({ ref: "b", act: "news", title: "The new one", when: "2026-10-17T19:00:00Z", seen: false });
  fakeApi({ "GET since-yesterday": () => listBody([seen, { ...SORTED, seen: true }, fresh]) });
  renderApp(<SinceYesterday onOpenRecord={vi.fn()} />);
  const group = await screen.findByRole("region", { name: "Since you last looked" });
  expect(within(group).getByText(/The new one/)).toBeInTheDocument();
  const aside = document.querySelector("[data-since-set-aside]") as HTMLElement;
  expect(group.compareDocumentPosition(aside) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.queryByText(/Seen this morning/)).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Show 1 you have already seen" }));
  expect(screen.getByText(/Seen this morning/)).toBeInTheDocument();
});

test("Since yesterday comes in pages that run through its days, and a day's count is the whole day's", async () => {
  const many = Array.from({ length: 7 }, (_, n) => entry({ ref: `r${n}`, seen: true }));
  fakeApi({ "GET since-yesterday": () => listBody(many) });
  renderApp(<SinceYesterday onOpenRecord={vi.fn()} />, {}, { listRows: 5 });
  await screen.findByRole("group", { name: "What changed since yesterday" });
  const drawn = () => document.querySelectorAll("[data-since-entry]");
  const count = () => document.querySelector("[data-since-day] [data-group-count]")?.textContent;
  expect(drawn()).toHaveLength(5);
  expect(count()).toBe("7");
  await userEvent.click(screen.getByRole("button", { name: "Next page" }));
  expect(drawn()).toHaveLength(2);
  expect(count()).toBe("7");
});

test("what is new and what was seen each have pages of their own", async () => {
  const fresh = Array.from({ length: 7 }, (_, n) => entry({ ref: `n${n}`, seen: false }));
  const seen = Array.from({ length: 8 }, (_, n) => entry({ ref: `s${n}`, seen: true }));
  fakeApi({ "GET since-yesterday": () => listBody([...fresh, ...seen]) });
  renderApp(<SinceYesterday onOpenRecord={vi.fn()} />, {}, { listRows: 5 });
  const news = await screen.findByRole("region", { name: "Since you last looked" });
  await userEvent.click(screen.getByRole("button", { name: "Next page" }));
  expect(news.querySelectorAll("[data-since-entry]")).toHaveLength(2);
  await userEvent.click(screen.getByRole("button", { name: "Show 8 you have already seen" }));
  expect(document.querySelectorAll("[data-since-day] [data-since-entry]")).toHaveLength(5);
  expect(screen.getAllByText(/^Page \d of 2$/).map((p) => p.textContent)).toEqual(["Page 2 of 2", "Page 1 of 2"]);
});

test("each kind of act has its own glyph", async () => {
  const kinds = (["added", "closed", "moved", "news"] as const).map((act, n) => entry({ ref: `k${n}`, act, seen: true }));
  fakeApi({ "GET since-yesterday": () => listBody(kinds) });
  renderApp(<SinceYesterday onOpenRecord={vi.fn()} />);
  await screen.findByRole("group", { name: "What changed since yesterday" });
  const glyphs = Array.from(document.querySelectorAll("[data-since-entry] [data-row-lead] svg")).map((svg) => svg.innerHTML);
  expect(new Set(glyphs).size).toBe(4);
});
