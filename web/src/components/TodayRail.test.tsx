import { day } from "../lib/dates";
import { settingsView, viewHref } from "../lib/views";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { Refuse, fakeApi, rcFixture, renderApp, type Routes, snapshotOf, dayValue } from "../test-utils";
import { TodayRail } from "./TodayRail";
import { settingItem } from "../lib/settings-fixtures";
import { setSideChoice } from "../lib/sides";
import { useCheckConnections } from "./CameInCard";
import { ThisWeekInspector } from "./ThisWeek";

/** Made-up addresses are built from this, so no address is written out whole. */
const WEB = "https" + "://";

// Midday on a made-up Sunday, on this computer's clock; only the date is faked so waiting still works.
const NOW = new Date(2026, 9, 11, 12, 0);
const TODAY = "2026-10-11";
const TOMORROW = "2026-10-12";
const LATER = "2026-10-14";

/** An ISO time with this computer's offset, so the clock the page shows is the clock written here. */
function at(date: string, hour: number, minute = 0): string {
  const [y, m, d] = date.split("-").map(Number);
  const offset = -new Date(y, m - 1, d, hour, minute).getTimezoneOffset();
  const sign = offset < 0 ? "-" : "+";
  const pad = (n: number) => String(Math.abs(n)).padStart(2, "0");
  return `${date}T${pad(hour)}:${pad(minute)}:00${sign}${pad(Math.trunc(Math.abs(offset) / 60))}:${pad(Math.abs(offset) % 60)}`;
}

function event(extra: Partial<S["AgendaItemView"]> & Pick<S["AgendaItemView"], "title">): S["AgendaItemView"] {
  return { snapshot: `snap-${extra.title}`, source: "cal-1", start: at(TODAY, 15), all_day: false, cancelled: false, own: false, open_items: 0, days: [TODAY], ...extra };
}

function message(extra: Partial<S["ArrivedView"]> & Pick<S["ArrivedView"], "title">): S["ArrivedView"] {
  return { snapshot: `snap-${extra.title}`, source: "mail-1", received: at(TODAY, 9, 14), version: 1, ...extra };
}

const agenda: S["AgendaItemView"][] = [
  event({ title: "Quarterly planning", all_day: true, start: TODAY, days: [TODAY, TOMORROW] }),
  event({ title: "Standup", start: at(TODAY, 9), end: at(TODAY, 9, 30), where: "Room A" }),
  event({
    title: "Design review",
    start: at(TODAY, 15),
    end: at(TODAY, 16),
    link: `${WEB}meet.example.com/room/42`,
  }),
  event({ title: "Budget call", start: at(TOMORROW, 10), end: at(TOMORROW, 11), days: [TOMORROW], cancelled: true }),
  event({ title: "Workshop", start: at(LATER, 13), days: [LATER] }),
];

const inbox: S["InboxView"] = {
  items: [
    message({ title: "Proof is ready", sender: "Robin Sample", unread: true, link: `${WEB}mail.example.com/m/1` }),
    message({ title: "Invoice attached", sender: "Pat Example", unread: false, received: at("2026-10-09", 16, 40) }),
  ],
  total: 2,
  mailboxes: [{ source: "mail", count: 2 }],
  left_out: 3,
  set_aside: 2,
  quiet: 0,
};

function routes(extra: Routes = {}): Routes {
  return {
    "GET today/week": () => ({ first: "2026-10-05", last: "2026-10-09", due: [], waiting: [], meetings: [] }),
    "GET today/agenda": () => agenda,
    "GET today/agenda-span": () => ({ first: "2026-10-09", last: "2026-10-15" }),
    "GET today/arrived": () => inbox,
    "GET watch": () => [],
    "GET setup": () => ({ finished: true, steps: [], settled: 0, total: 0 }),
    ...extra,
  };
}

/** The one control that checks every connection now lives in the status menu; the rail's tests press it through the same hook. */
function CheckNowControl() {
  const check = useCheckConnections();
  return (
    <button type="button" disabled={check.checking} aria-busy={check.checking} onClick={() => void check.run()}>
      {check.checking ? "Checking…" : "Check now"}
    </button>
  );
}

function open(extra: Routes = {}, onView = vi.fn(), onAddSource?: () => void, queueEmpty = false) {
  const calls = fakeApi(routes(extra));
  renderApp(<><TodayRail onView={onView} onAddSource={onAddSource} queueEmpty={queueEmpty} /><CheckNowControl /></>);
  return { calls, onView };
}

/** A card of Today by its name, once what it asks has answered (it stands in its place while it loads). */
const column = async (name: string) => {
  await waitFor(() => expect(screen.getByRole("region", { name }).querySelector("[data-skeleton]")).toBeNull());
  return screen.getByRole("region", { name });
};

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});
afterEach(() => {
  vi.useRealTimers();
  document.documentElement.removeAttribute("data-today");
  document.documentElement.removeAttribute("data-narrow");
});

test("the rail has at most three cards: Schedule and Came in here, and no Top priorities, Your to-dos, This week or Agenda", async () => {
  open();
  const schedule = await column("Schedule");
  expect(await within(schedule).findByText("3 entries today")).toBeInTheDocument();
  await within(await column("Came in")).findByText("2 messages");
  const names = screen
    .getAllByRole("region")
    .map((r) => r.parentElement?.getAttribute("data-col"))
    .filter(Boolean);
  expect(names).toEqual(["schedule", "arrived"]);
  for (const gone of ["Top priorities", "Your to-dos", "This week", "Agenda"]) {
    expect(screen.queryByRole("heading", { name: gone })).toBeNull();
  }
  // What needs the person is the queue, which has its own tests; the rail never draws it.
  expect(screen.queryByRole("heading", { name: "Needs you" })).toBeNull();
  expect(screen.queryByRole("heading", { name: "What changed" })).toBeNull();
});

test("the Schedule card is today's view: the agenda's days only, and none of the week's list", async () => {
  const person = "Dev Sample";
  open({
    "GET today/week": () => ({
      first: "2026-10-05",
      last: "2026-10-16",
      due: [{ action: "ACT-5", text: "Send the estimate", due: TOMORROW, project: null, owners: [], mine: true, kind: "due" }],
      waiting: [{ person: "PER-2", person_name: person, count: 2, due: null }],
      meetings: [event({ title: "Standup", start: at(TODAY, 9), end: at(TODAY, 9, 30) }), event({ title: "Offsite", start: at(LATER, 9), days: [LATER] })],
    }),
  });
  const col = await column("Schedule");
  // Standup has ended (it is 9:00, the clock says midday): it is folded into one line of what has passed.
  await userEvent.click(await within(col).findByRole("button", { name: "1 earlier today" }));
  expect(await within(col).findByText("Standup")).toBeInTheDocument();
  expect(within(col).getByRole("heading", { name: "Today" })).toBeInTheDocument();
  // What is due, who waits and the meetings beyond the agenda's days are the week's, which the inspector shows.
  expect(within(col).queryByText("Send the estimate")).toBeNull();
  expect(within(col).queryByText(new RegExp(person))).toBeNull();
  expect(within(col).queryByText("Offsite")).toBeNull();
  expect(within(col).queryByText(/^Through /)).toBeNull();
  expect(within(col).getAllByText("Standup")).toHaveLength(1);
  expect(screen.getAllByRole("region", { name: "Schedule" })).toHaveLength(1);
});

test("the agenda card leads to the full schedule, a real link that works in a new tab", async () => {
  open();
  const col = await column("Schedule");
  const link = await within(col).findByRole("link", { name: "Open the schedule" });
  expect(link).toHaveAttribute("href", expect.stringMatching(/#schedule$/));
});

test("the agenda groups by day, all-day first, with times, places, called-off labels and link domains", async () => {
  open();
  const col = await column("Schedule");
  const days = await within(col).findAllByRole("heading", { level: 3 });
  expect(days.map((h) => h.textContent)).toEqual(["Today"]);
  const today = within(within(col).getByRole("list", { name: "Today" })).getAllByRole("listitem");
  // All-day first, then what has ended as one folded line, then the "now" line, then what is to come, by time.
  expect(today[0]).toHaveTextContent("All day");
  expect(today[0]).toHaveTextContent("Quarterly planning");
  expect(today[1]).toHaveTextContent("1 earlier today");
  expect(today[2]).toHaveTextContent(/^Now · /);
  expect(today[3]).toHaveTextContent("Design review");
  const link = within(today[3]).getByRole("link", { name: "Design review" });
  expect(link).toHaveAttribute("target", "_blank");
  expect(link).toHaveAttribute("rel", expect.stringContaining("noopener"));
  expect(today[3]).toHaveTextContent("(meet.example.com)");
  // The folded line opens on what has passed, with its time and place.
  await userEvent.click(within(col).getByRole("button", { name: "1 earlier today" }));
  const opened = within(within(col).getByRole("list", { name: "Today" })).getAllByRole("listitem");
  expect(opened[2]).toHaveTextContent("Standup");
  expect(opened[2]).toHaveTextContent("Room A");
  expect(within(col).getByText("1 thing tomorrow")).toBeInTheDocument();
  expect(within(col).queryByText("Budget call")).toBeNull();
});

test("tomorrow's events are summarized in the Schedule footer, not listed as a second day", async () => {
  open();
  const col = await column("Schedule");
  expect(await within(col).findByText("1 thing tomorrow")).toBeInTheDocument();
  expect(within(col).queryByRole("heading", { name: "Tomorrow" })).toBeNull();
  expect(within(col).queryByText("Budget call")).toBeNull();
});

test("the app's own entries follow the calendar events on each day they cover, marked in words, all-day ones with no time", async () => {
  const own = (extra: Partial<S["AgendaItemView"]>) =>
    event({ title: "Delivery window", snapshot: "EVT-1", source: "", own: true, all_day: true, start: TODAY, end: TOMORROW, days: [TODAY, TOMORROW], ...extra });
  open({
    "GET today/agenda": () => [
      event({ title: "Standup", start: at(TODAY, 13), end: at(TODAY, 13, 30) }),
      event({ title: "Planning", all_day: true, start: TODAY, days: [TODAY] }),
      own({}),
    ],
  });
  const col = await column("Schedule");
  const today = within(await within(col).findByRole("list", { name: "Today" })).getAllByRole("listitem");
  const rowOf = (text: string) => today.findIndex((row) => row.textContent?.includes(text));
  // All-day entries come first, the app's own among them, then the timed ones in time order.
  expect(rowOf("Planning")).toBeLessThan(rowOf("Standup"));
  expect(rowOf("Delivery window")).toBeLessThan(rowOf("Standup"));
  expect(today[rowOf("Delivery window")]).toHaveTextContent("All day");
  expect(today.filter((row) => row.textContent?.includes("Added by you"))).toHaveLength(1);
  expect(today[rowOf("Delivery window")]).toHaveTextContent("Added by you");
  expect(within(col).getByText("1 thing tomorrow")).toBeInTheDocument();
});

test("an own entry the assistant found says so, and one the person added says Added by you (the screen reads who made it)", async () => {
  const own = (extra: Partial<S["AgendaItemView"]> & { title: string }) =>
    event({ source: "", own: true, all_day: true, start: TODAY, end: TODAY, days: [TODAY], ...extra });
  open({
    "GET today/agenda": () => [
      own({ title: "Found in the shipping notice", snapshot: "EVT-1", made_by: "assistant" }),
      own({ title: "Typed by the person", snapshot: "EVT-2", made_by: "person" }),
    ],
  });
  const col = await column("Schedule");
  const today = within(await within(col).findByRole("list", { name: "Today" })).getAllByRole("listitem");
  const found = today.find((row) => row.textContent?.includes("Found in the shipping notice"))!;
  const typed = today.find((row) => row.textContent?.includes("Typed by the person"))!;
  expect(found).toHaveTextContent(/Added by (your assistant|\S+)/);
  expect(found).not.toHaveTextContent("Added by you");
  expect(typed).toHaveTextContent("Added by you");
});

test("a meeting of a series says how many open items wait for it, linking to the series' page; with none it says nothing", async () => {
  const own = (extra: Partial<S["AgendaItemView"]>) =>
    event({ title: "Print sync", snapshot: "EVT-1", source: "", own: true, all_day: true, start: TODAY, days: [TODAY], series: "SER-1", ...extra });
  open({ "GET today/agenda": () => [own({ open_items: 3 }), own({ title: "Quiet sync", snapshot: "EVT-2", open_items: 0 }), event({ title: "Standup", start: at(TODAY, 13) })] });
  const col = await column("Schedule");
  const rows = within(await within(col).findByRole("list", { name: "Today" })).getAllByRole("listitem");
  const sync = rows.find((row) => row.textContent?.includes("Print sync"))!;
  expect(sync).toHaveTextContent("Print sync · 3 open");
  expect(within(sync).getByRole("link", { name: "3 open" }).getAttribute("href")).toMatch(/#records\/series\/SER-1$/);
  const quiet = rows.find((row) => row.textContent?.includes("Quiet sync"))!;
  expect(quiet).not.toHaveTextContent(/open/);
  expect(quiet).not.toHaveTextContent("0");
});

test("a plain entry that reads as a task is offered as a to-do in its menu, one click, with Undo; others have no menu", async () => {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  const { calls } = open(
    {
      "GET today/agenda": () => [event({ title: "Pay the deposit", entry: "EVT-9", todo_offer: "Pay the deposit" }), event({ title: "Standup", entry: "EVT-8", start: at(TODAY, 13) })],
      "POST events/EVT-9/todo": () => ({ action: "ACT-9", changeset: "CS-9" }),
      "POST changesets/CS-9/undo": () => ({ restored: [0] }),
    },
  );
  const col = await column("Schedule");
  const rows = within(await within(col).findByRole("list", { name: "Today" })).getAllByRole("listitem");
  const pay = rows.find((row) => row.textContent?.includes("Pay the deposit"))!;
  const standup = rows.find((row) => row.textContent?.includes("Standup"))!;
  expect(within(standup).queryByRole("button", { name: /More actions/ })).toBeNull();
  await user.click(within(pay).getByRole("button", { name: "More actions for Pay the deposit" }));
  await user.click(await screen.findByRole("menuitem", { name: "Add as a to-do" }));
  expect(await screen.findByText("Added a to-do: Pay the deposit")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST events/EVT-9/todo")).toBe(true);
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route.startsWith("POST changesets/CS-9/undo"))).toBe(true));
});

test("a date of an event read from a calendar links to its entry's page, where the people asked are listed", async () => {
  open({
    "GET today/agenda": () => [
      event({ title: "Harbor stand-up", start: at(TODAY, 13), entry: "EVT-7", series: "SER-2", open_items: 2 }),
      event({ title: "Standup", start: at(TODAY, 14) }),
    ],
  });
  const col = await column("Schedule");
  const rows = within(await within(col).findByRole("list", { name: "Today" })).getAllByRole("listitem");
  const linked = rows.find((row) => row.textContent?.includes("Harbor stand-up"))!;
  expect(within(linked).getByRole("link", { name: "Harbor stand-up" }).getAttribute("href")).toMatch(/#records\/event\/EVT-7$/);
  expect(within(linked).getByRole("link", { name: "2 open" }).getAttribute("href")).toMatch(/#records\/series\/SER-2$/);
  const plain = rows.find((row) => row.textContent?.includes("Standup") && !row.textContent?.includes("Harbor"))!;
  expect(within(plain).queryByRole("link")).toBeNull();
});

test("when everything has ended the list is one folded line and the now line, and the earlier entries open from the line (S-0342)", async () => {
  open({ "GET today/agenda": () => [event({ title: "Early", start: at(TODAY, 8), end: at(TODAY, 9) })] });
  const col = await column("Schedule");
  const rows = within(await within(col).findByRole("list", { name: "Today" })).getAllByRole("listitem");
  expect(rows[0]).toHaveTextContent("1 earlier today");
  expect(rows[1]).toHaveTextContent(/^Now · /);
  expect(within(col).queryByText("Early")).toBeNull();
});

test("entries are in time order whoever kept them, the app's own among the calendars', and what is past is not among what is to come (S-0342)", async () => {
  open({
    "GET today/agenda": () => [
      event({ title: "Evening class", start: at(TODAY, 17), end: at(TODAY, 18), source: "", own: true, entry: "EVT-3" }),
      event({ title: "Design review", start: at(TODAY, 15), end: at(TODAY, 16) }),
      event({ title: "Take the tablets", start: at(TODAY, 8), end: at(TODAY, 8, 15), source: "", own: true, entry: "EVT-1" }),
      event({ title: "Lunch with Robin", start: at(TODAY, 13), end: at(TODAY, 14), source: "", own: true, entry: "EVT-2" }),
    ],
  });
  const col = await column("Schedule");
  const rows = within(await within(col).findByRole("list", { name: "Today" })).getAllByRole("listitem");
  const text = rows.map((r) => r.textContent ?? "");
  expect(text[0]).toContain("1 earlier today");
  expect(text[1]).toMatch(/^Now · /);
  // The next three, in time order; the third one's place is the card's limit, so a "more" line says what is left.
  expect(text[2]).toContain("Lunch with Robin");
  expect(text[3]).toContain("Design review");
  expect(text[4]).toContain("Evening class");
  expect(text.some((t) => t.includes("Take the tablets"))).toBe(false);
});

test("came in: unread shows a New label, today's mail its time and older mail its weekday, and nothing about what was handled", async () => {
  open();
  const col = await column("Came in");
  const rows = await within(col).findAllByRole("listitem");
  expect(rows[0]).toHaveTextContent("New");
  expect(rows[0]).toHaveTextContent("Proof is ready");
  expect(rows[0]).toHaveTextContent("Robin Sample");
  expect(rows[0]).toHaveTextContent("(mail.example.com)");
  expect(within(rows[0]).getByRole("link", { name: "Proof is ready" })).toHaveAttribute("target", "_blank");
  expect(rows[0].querySelector("time")!.textContent).toMatch(/9:14|09:14/);
  expect(rows[1]).not.toHaveTextContent("New");
  expect(rows[1].querySelector("time")!.textContent).toBe("Fri");
  // Today lists what the person does: what was set aside or closed is counted on What changed, never here.
  expect(inbox.set_aside).toBeGreaterThan(0);
  expect(inbox.left_out).toBeGreaterThan(0);
  expect(within(col).queryByRole("button", { name: /set aside|closed by your rules/ })).toBeNull();
  expect(within(col).queryByText(/set aside|closed by your rules/)).toBeNull();
});

test("with a second source the rows name the side each meeting is on, never the account's address", async () => {
  const sides = [
    { project: "PRJ-w", kind: "business", name: "Work side", removable: false, filed: 0 },
    { project: "PRJ-h", kind: "job", name: "Home side", removable: false, filed: 0 },
  ];
  open({
    "GET setup/business": () => ({ business: true, name: "Work side", personal: "PRJ-0", sides, chosen: null }),
    "GET views": () => [],
    "GET watch": () => [
      { id: "cal-1", label: "Your calendar, avery@example.com" },
      { id: "cal-2", label: "Your calendar, avery.home@example.com" },
    ],
    "GET today/agenda": () => [
      event({ title: "Standup", source: "cal-1", side: "PRJ-w" }),
      event({ title: "Piano", source: "cal-2", side: "PRJ-h", start: at(TODAY, 17) }),
    ],
  });
  const col = await column("Schedule");
  expect(await within(col).findByText("Home side")).toBeInTheDocument();
  expect(within(col).getByText("Work side")).toBeInTheDocument();
  expect(col).not.toHaveTextContent("@example.com");
});

test("with nothing connected and setup finished, Schedule and Came in each offer to connect, and open Connections", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  const { onView } = open({
    "GET today/agenda": () => [],
    "GET today/arrived": () => ({ items: [], left_out: 0 }),
  });
  expect(await screen.findByText("Nothing on your calendar today.")).toBeInTheDocument();
  expect(await screen.findByText("No mail has come in lately.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Connect a calendar" }));
  expect(onView).toHaveBeenLastCalledWith(settingsView("connections"));
  await user.click(screen.getByRole("button", { name: "Connect a mailbox" }));
  expect(onView).toHaveBeenCalledTimes(2);
  expect(onView).toHaveBeenLastCalledWith(settingsView("connections"));
});

test("while setup is open the cards leave the connect lines out, and an empty rail with an empty queue says so once", async () => {
  open(
    { "GET today/agenda": () => [], "GET today/arrived": () => ({ items: [], left_out: 0 }), "GET setup": () => ({ finished: false, steps: [], settled: 0, total: 3 }) },
    vi.fn(),
    vi.fn(),
    true,
  );
  expect(await screen.findByText("Nothing else needs you today")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Connect a mailbox" })).toBeNull();
  expect(screen.queryByRole("region", { name: "Came in" })).toBeNull();
  // The Schedule card is always drawn: it says nothing is on today, and with no calendar connected it links to Connections
  // (the setup line offers the add form while setup is open).
  const schedule = await column("Schedule");
  expect(within(schedule).getByText(/^Nothing on your calendar/)).toBeInTheDocument();
  expect(within(schedule).getByRole("link", { name: "Connect a calendar" }).getAttribute("href")).toMatch(/#settings\/connections$/);
  expect(within(schedule).getByRole("link", { name: "Open the schedule" })).toBeInTheDocument();
});

test("the connect lines come back once setup is finished", async () => {
  open({ "GET today/agenda": () => [], "GET today/arrived": () => ({ items: [], left_out: 0 }) });
  expect(await screen.findByRole("button", { name: "Connect a calendar" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Connect a mailbox" })).toBeInTheDocument();
});

test("the empty line is said only when the queue is empty too", async () => {
  // A calendar source is on and nothing is in it: only Schedule is drawn, and the line waits for the queue to be empty as well.
  const { calls } = open({ "GET today/agenda": () => [], "GET today/arrived": () => ({ items: [], left_out: 0 }), "GET watch": () => [watched("a", { reads: ["calendar"] })] }, vi.fn(), vi.fn(), false);
  const rail = await screen.findByRole("group", { name: "Briefing, schedule and mail" });
  // Every card has answered once the rail has drawn nothing but Schedule and the queue is the only thing that could have been empty.
  await waitFor(() => expect(calls.some((c) => c.route === "GET watch")).toBe(true));
  expect(within(rail).getAllByRole("region")).toHaveLength(1);
  expect(screen.queryByText("Nothing else needs you today")).toBeNull();
});

function watched(id: string, extra: Partial<S["WatchSourceView"]> = {}): S["WatchSourceView"] {
  return {
    id,
    label: `Source ${id}`,
    connector: "kind-a",
    connector_label: "A kind",
    enabled: true,
    every_minutes: 15,
    items: 0,
    last: { outcome: "ok", started_at: at(TODAY, 11, 30), new: 0, changed: 0, removed: 0 },
    read_at: at(TODAY, 11, 30),
    failures: 0,
    problem: null,
    ...extra,
  };
}

const EMPTY: Routes = {
  "GET today/agenda": () => [],
  "GET today/arrived": () => ({ items: [], left_out: 0 }),
};

test("with no source set up, the empty cards offer Connect, which opens Connections on the add form", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  const onAddSource = vi.fn();
  const { onView } = open(EMPTY, vi.fn(), onAddSource);
  await user.click(await screen.findByRole("button", { name: "Connect a calendar" }));
  expect(onAddSource).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole("button", { name: "Connect a mailbox" }));
  expect(onAddSource).toHaveBeenCalledTimes(2);
  expect(onView).not.toHaveBeenCalled();
});

test("when every source is off, the cards still offer Connect", async () => {
  open({ ...EMPTY, "GET watch": () => [watched("a", { enabled: false }), watched("b", { enabled: false })] });
  expect(await screen.findByRole("button", { name: "Connect a calendar" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Connect a mailbox" })).toBeInTheDocument();
  expect(screen.queryByText(/^Checked /)).toBeNull();
});

test("with calendar sources reading and nothing in them, only Schedule is drawn, and nothing says checked or offers to connect", async () => {
  open(
    {
      ...EMPTY,
      "GET watch": () => [
        watched("a", { reads: ["calendar"], last: { outcome: "ok", started_at: at(TODAY, 8, 5), new: 0, changed: 0, removed: 0 }, read_at: at(TODAY, 8, 5) }),
        watched("c", { reads: ["calendar"], last: null, read_at: null }),
      ],
    },
    vi.fn(),
    undefined,
    true,
  );
  expect(await screen.findByText("Nothing else needs you today")).toBeInTheDocument();
  const regions = within(screen.getByRole("group", { name: "Briefing, schedule and mail" })).getAllByRole("region");
  expect(regions).toHaveLength(1);
  expect(within(regions[0]).getByText("No entries today or tomorrow")).toBeInTheDocument();
  expect(screen.queryByText(/^Checked /)).toBeNull();
  expect(screen.queryByText("Not checked yet")).toBeNull();
  expect(screen.queryByRole("link", { name: "Connect a calendar" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Connect a calendar" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Connect a mailbox" })).toBeNull();
});

test("cards that have rows show no connect button or checked line", async () => {
  open({ "GET watch": () => [] });
  await within(await column("Schedule")).findByText("Design review");
  expect(screen.queryByRole("button", { name: "Connect a calendar" })).toBeNull();
  expect(screen.queryByText(/^Checked /)).toBeNull();
});

test("a column that can't load says so and offers Try again without hiding the others", async () => {
  open({ "GET today/agenda": () => {
    throw new Error("down");
  } });
  expect(await screen.findByText("Your calendar couldn't be loaded.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  expect(await screen.findByText("Proof is ready")).toBeInTheDocument();
});

function checked(over: Partial<S["InboxCheckView"]> = {}): S["InboxCheckView"] {
  return { ...inbox, new_items: 0, changed_items: 0, removed_items: 0, older_found: 0, sources_read: 1, sources_failed: 0, sources_offline: 0, sources_throttled: 0, sources_busy: 0, problems: [], ...over };
}

test("the count is of everything that came in, and what the list leaves out is said by mailbox (S-2273)", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  const items = Array.from({ length: 50 }, (_, i) => message({ snapshot: `SNAP-${i}`, title: `Order ${i + 1}`, source: "shop" }));
  open({
    "GET watch": () => [watched("shop", { label: "Shop mail" }), watched("home", { label: "Home mail" })],
    "GET today/arrived": () => ({ ...inbox, items, total: 80, mailboxes: [{ source: "shop", count: 78 }, { source: "home", count: 2 }] }),
  });
  const col = await column("Came in");
  expect(await within(col).findByText("80 messages")).toBeInTheDocument();
  const listed = () => col.querySelectorAll("[data-came-in]").length;
  await user.click(within(col).getByRole("button", { name: `${80 - listed()} more` }));
  expect(listed()).toBe(50);
  expect(within(col).getByText("30 older messages aren’t listed here: Shop mail (28) and Home mail (2)")).toBeInTheDocument();
});

test("automatic mail with nothing for me is one line that opens exactly those messages (S-2751)", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  const quiet = ["This week in review", "New in the app"].map((title, i) => message({ snapshot: `SNAP-Q${i}`, title }));
  const { calls } = open({
    "GET today/arrived": () => ({ ...inbox, items: [message({ snapshot: "SNAP-1", title: "A letter" })], total: 1, quiet: 2 }),
    "GET today/arrived?quiet=true": () => ({ ...inbox, items: quiet, total: 2, quiet: 2 }),
  });
  const col = await column("Came in");
  const line = await within(col).findByRole("button", { name: "2 automatic messages with nothing for you" });
  expect(within(col).getByText("1 message")).toBeInTheDocument();
  expect(within(col).queryByText("New in the app")).toBeNull();
  expect(calls.some((c) => c.route.includes("quiet"))).toBe(false);
  await user.click(line);
  expect(await within(col).findByText("New in the app")).toBeInTheDocument();
  expect(col.querySelectorAll("[data-came-in-quiet] [data-came-in]").length).toBe(2);
  await user.click(line);
  expect(within(col).queryByText("New in the app")).toBeNull();
});

test("with only automatic mail the card says so, never that no mail came in (S-2751)", async () => {
  open({ "GET today/arrived": () => ({ ...inbox, items: [], total: 0, quiet: 1 }) });
  const col = await column("Came in");
  expect(await within(col).findByText("Only automatic mail has come in, with nothing for you.")).toBeInTheDocument();
  expect(within(col).getByRole("button", { name: "1 automatic message with nothing for you" })).toBeInTheDocument();
});

test("a check now also asks again for what a card narrowed to one side shows", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  setSideChoice("PRJ-orchard");
  const { calls } = open({
    "GET watch": () => [watched("a")],
    "GET setup/business": () => ({ business: true, name: "Orchard Press", personal: "PRJ-personal", sides: [{ project: "PRJ-orchard", kind: "business", name: "Orchard Press", removable: false }], chosen: "work" }),
    "GET views": () => [],
    "POST today/arrived/check": () => checked(),
  });
  const asked = () => calls.filter((c) => c.route === "GET today/arrived?side=PRJ-orchard").length;
  await waitFor(() => expect(asked()).toBe(1));
  await user.click(await screen.findByRole("button", { name: "Check now" }));
  await waitFor(() => expect(asked()).toBe(2));
  setSideChoice("all");
});

test("Check now reads the sources, shows the new list at once and says what arrived", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  const fresh = message({ title: "Fresh note", sender: "Jo Sample", unread: true });
  let current = inbox;
  const calls = fakeApi(
    routes({
      "GET watch": () => [watched("a")],
      "GET today/arrived": () => current,
      "POST today/arrived/check": () => {
        current = { ...inbox, items: [fresh, ...inbox.items], total: 3 };
        return checked({ items: current.items, total: 3, new_items: 1 });
      },
    }),
  );
  renderApp(<><TodayRail onView={vi.fn()} /><CheckNowControl /></>);
  const col = await column("Came in");
  expect(within(col).queryByText("Fresh note")).toBeNull();
  await user.click(await screen.findByRole("button", { name: "Check now" }));
  expect(await within(col).findByText("Fresh note")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST today/arrived/check")).toBe(true);
  expect(await screen.findByText("1 new item")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Check now" })).toBeEnabled();
});

test("Check now counts everything the sources handed in, even when none of it lists in Came in", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  open({
    "GET watch": () => [watched("a")],
    "POST today/arrived/check": () => checked({ items: inbox.items, new_items: 2 }),
  });
  await user.click(await screen.findByRole("button", { name: "Check now" }));
  expect(await screen.findByText("2 new items")).toBeInTheDocument();
  expect(screen.queryByText("Nothing new")).toBeNull();
});

test("Check now is disabled and says it is working while it reads, and can be used again after", async () => {
  open({ "GET watch": () => [watched("a")], "POST today/arrived/check": () => checked() });
  await column("Came in");
  const button = await screen.findByRole("button", { name: "Check now" });
  fireEvent.click(button);
  const working = screen.getByRole("button", { name: "Checking…" });
  expect(working).toBeDisabled();
  expect(working).toHaveAttribute("aria-busy", "true");
  expect(await screen.findByText("Nothing new")).toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole("button", { name: "Check now" })).toBeEnabled());
});

function acquisitionView(over: Partial<S["AcquisitionView"]> = {}): S["AcquisitionView"] {
  const none = { found: 0, done: 0, waiting: 0, running: 0, held: 0, failed: 0 };
  return {
    sources: [],
    standing: { phase: "none" },
    first_window: none,
    history: { counts: none, finding: false, active: false, complete: false, left: 0 },
    new_mail: { waiting: 0, running: 0, held: 0 },
    last_check: null,
    ...over,
  };
}

test("the last check stays on the card after its toast, with when it ran and what it found, apart from older mail", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  let kept: S["LastCheckView"] | null = null;
  open({
    "GET watch": () => [watched("a")],
    "GET today/acquisition": () => acquisitionView({ last_check: kept }),
    "POST today/arrived/check": () => {
      kept = { at: at(TODAY, 11, 40), new: 0, changed: 0, removed: 0, older_found: 6, read: 1, failed: 0, offline: 0, throttled: 0, busy: 0, problems: [] };
      return checked({ older_found: 6 });
    },
  });
  const col = await column("Came in");
  expect(col.querySelector("[data-last-check]")).toBeNull();
  await user.click(await screen.findByRole("button", { name: "Check now" }));
  expect(await screen.findByText("Nothing new. 6 older messages found.")).toBeInTheDocument();
  await waitFor(() => expect(col.querySelector("[data-last-check]")).not.toBeNull());
  const line = col.querySelector("[data-last-check]") as HTMLElement;
  expect(line).toHaveTextContent("Nothing new, 6 older messages found.");
  expect(line).toHaveTextContent(/^Checked /);
});

test("found mail still waiting for the assistant is said to be still being read", async () => {
  open({
    "GET watch": () => [watched("a")],
    "GET today/acquisition": () =>
      acquisitionView({
        new_mail: { waiting: 3, running: 0, held: 0 },
        last_check: { at: at(TODAY, 11, 40), new: 3, changed: 0, removed: 0, older_found: 0, read: 1, failed: 0, offline: 0, throttled: 0, busy: 0, problems: [] },
      }),
  });
  const col = await column("Came in");
  expect(await within(col).findByText(/Found mail is still being read\./)).toBeInTheDocument();
});

test("a mailbox with new messages still to be read in is named, and nothing is said once all are in", async () => {
  const seen = async (more: string[]) => {
    open({
      "GET watch": () => [watched("a")],
      "GET today/acquisition": () =>
        acquisitionView({
          new_mail: { waiting: 0, running: 0, held: 0, more },
          last_check: { at: at(TODAY, 11, 40), new: 50, changed: 0, removed: 0, older_found: 0, read: 1, failed: 0, offline: 0, throttled: 0, busy: 0, problems: [] },
        }),
    });
    const col = await column("Came in");
    await waitFor(() => expect(col.querySelector("[data-last-check]")).not.toBeNull());
    const said = col.querySelector("[data-more-coming]")?.textContent ?? null;
    cleanup();
    return said;
  };
  expect(await seen(["Inbox"])).toBe("More new mail in Inbox is still being read in, the newest first.");
  expect(await seen([])).toBeNull();
});

test("while a check runs the card says it is checking and a second press does nothing", async () => {
  let release: () => void = () => undefined;
  const { calls } = open({
    "GET watch": () => [watched("a")],
    "POST today/arrived/check": () => new Promise((resolve) => (release = () => resolve(checked()))),
  });
  const col = await column("Came in");
  const button = await screen.findByRole("button", { name: "Check now" });
  fireEvent.click(button);
  fireEvent.click(button);
  expect(await within(col).findByText("Checking your connections…")).toBeInTheDocument();
  expect(calls.filter((c) => c.route === "POST today/arrived/check")).toHaveLength(1);
  release();
  await waitFor(() => expect(within(col).queryByText("Checking your connections…")).toBeNull());
});

test("an empty Came in names the source that can't be read or is stale, instead of saying no mail came in", async () => {
  const none = { found: 0, done: 0, waiting: 0, running: 0, held: 0, failed: 0 };
  open({
    "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0 }),
    "GET watch": () => [watched("a")],
    "GET today/acquisition": () =>
      acquisitionView({
        sources: [{ source: "a", label: "Source a", reading: "first_window", discovery: "finished", first_window: none, history: none, read_state: "stale", last_read_at: at(TODAY, 1, 0), phase: "complete", taken: 0, window: "none" }],
      }),
  });
  const col = await column("Came in");
  expect(await within(col).findByText(/^Source a hasn't been read since .*, so this list may be missing messages\.$/)).toBeInTheDocument();
  expect(within(col).queryByText("No mail has come in lately.")).toBeNull();
});

test("Check now says when a source couldn't be read or was already being read", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  open({
    "GET watch": () => [watched("a"), watched("b")],
    "POST today/arrived/check": () => checked({ sources_failed: 1, sources_busy: 1 }),
  });
  await user.click(await screen.findByRole("button", { name: "Check now" }));
  expect(
    await screen.findByText("Nothing new. Couldn't read 1 connection. See Connections. Already reading 1 connection."),
  ).toBeInTheDocument();
});

// ---- Change this, and what was learned -------------------------------------------------------------------------------

test("an entry in the app's own calendar has Change this; an event read from a calendar does not", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  const { calls } = open({
    "GET today/agenda": () => [
      event({ title: "Standup", start: at(TODAY, 9), end: at(TODAY, 9, 30) }),
      event({ title: "Delivery window", snapshot: "EVT-1", source: "", own: true, all_day: true, start: TODAY, days: [TODAY] }),
    ],
    "POST items/event/EVT-1/change": () => ({ ok: "EVT-1", request: null, signal: "SIG-2" }),
  });
  const col = await column("Schedule");
  await within(col).findByText("Delivery window");
  expect(within(col).queryByRole("button", { name: "More actions for Standup" })).toBeNull();
  await user.click(within(col).getByRole("button", { name: "More actions for Delivery window" }));
  await user.click(screen.getByRole("menuitem", { name: "Change this" }));
  await user.type(await screen.findByRole("textbox", { name: "Your note" }), "It is a day later");
  await user.click(screen.getByRole("button", { name: "Ask for the change" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST items/event/EVT-1/change")?.body).toEqual({ note: "It is a day later" }));
});

const unread = (id: string, reads: S["WatchSourceView"]["reads"], outcome: "failed" | "offline", over: Partial<S["WatchSourceView"]> = {}) =>
  watched(id, {
    reads,
    last: { outcome, started_at: at(TODAY, 11, 45), new: 0, changed: 0, removed: 0 },
    read_at: null,
    failures: 1,
    ...over,
  });

test("an empty calendar card says the calendar couldn't be read, with why and what to do, never that it is empty or checked", async () => {
  open({
    ...EMPTY,
    "GET watch": () => [
      unread("cal", ["calendar"], "failed", {
        label: "Work calendar",
        problem: "Work calendar can't be read: the service refused the sign-in. Sign in to it again, then it is read on its next turn.",
      }),
      watched("mail", { reads: ["mail"] }),
    ],
  });
  const col = await column("Schedule");
  expect(await within(col).findByText("Your calendar couldn't be read, so this list may be missing events.")).toBeInTheDocument();
  // The rail says it in one short sentence naming the source, with one button to Connections; the whole text is there.
  expect(within(col).getByRole("alert")).toHaveTextContent("Work calendar couldn't be read.");
  expect(within(col).getByRole("alert")).not.toHaveTextContent("refused the sign-in");
  expect(within(col).getByRole("link", { name: "Open Connections" })).toHaveAttribute("href", viewHref(settingsView("connections")));
  expect(within(col).queryByText(/^Nothing on your calendar from .+ to .+\.$/)).toBeNull();
  expect(within(col).queryByText(/^Checked /)).toBeNull();
  // The mail source reads fine and nothing came in, so Came in is drawn for Check now, not as a problem.
  const mail = await column("Came in");
  expect(within(mail).getByText("No mail has come in lately.")).toBeInTheDocument();
  expect(within(mail).queryByRole("alert")).toBeNull();
});

test("an empty mail card says the mailbox wasn't read when there was no network, and the calendar card is unaffected", async () => {
  open({
    ...EMPTY,
    "GET watch": () => [unread("mail", ["mail"], "offline", { label: "Work mail" }), watched("cal", { reads: ["calendar"] })],
  });
  const col = await column("Came in");
  expect(await within(col).findByText("Your mail couldn't be read, so this list may be missing messages.")).toBeInTheDocument();
  expect(within(col).getByRole("alert")).toHaveTextContent("Work mail couldn't be checked without an internet connection. It will retry automatically.");
  expect(within(col).queryByText("No mail has come in lately.")).toBeNull();
  // The calendar card has no unread source of its own and nothing in it, so it says nothing is on today.
  expect(within(await column("Schedule")).getByText("No entries today or tomorrow")).toBeInTheDocument();
});

test("a source that is off is not reported, so a calendar with nothing in it says nothing is on today", async () => {
  open({ ...EMPTY, "GET watch": () => [unread("cal", ["calendar"], "failed", { enabled: false }), watched("b", { reads: ["calendar"] })] }, vi.fn(), vi.fn(), true);
  expect(await screen.findByText("Nothing else needs you today")).toBeInTheDocument();
  const schedule = await column("Schedule");
  expect(within(schedule).getByText("No entries today or tomorrow")).toBeInTheDocument();
  expect(within(schedule).queryByRole("alert")).toBeNull();
});

test("Check now says which source couldn't be read and why, in place of only a count", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  open({
    "GET watch": () => [watched("a"), watched("b")],
    "POST today/arrived/check": () =>
      checked({ sources_failed: 1, problems: [{ kind: "failed", source: "Source b", why: "the service refused the sign-in. Sign in to it again, then it is read on its next turn." }] }),
  });
  await user.click(await screen.findByRole("button", { name: "Check now" }));
  expect(
    await screen.findByText("Nothing new. Source b can't be read: the service refused the sign-in. Sign in to it again, then it is read on its next turn."),
  ).toBeInTheDocument();
});

test("the week's due items alone put nothing in the Schedule card, and no count of zero is shown", async () => {
  open({
    "GET watch": () => [watched("a", { reads: ["calendar"] })],
    "GET today/agenda": () => [],
    "GET today/week": () => ({
      first: "2026-10-05",
      last: "2026-10-16",
      due: [{ action: "ACT-5", text: "Send the estimate", due: TOMORROW, project: null, owners: [], mine: true, kind: "due" }],
      waiting: [],
      meetings: [],
    }),
  });
  await screen.findByRole("group", { name: "Briefing, schedule and mail" });
  // The card is one line once it has answered, so it is looked for by its words, not through the panel that stood there loading.
  expect(await screen.findByText("No entries today or tomorrow")).toBeInTheDocument();
  expect(document.body).not.toHaveTextContent(/\b0 (events|things|messages)/);
  expect(screen.queryByText("Send the estimate")).toBeNull();
});

// A meeting added from the agenda's drawer (design 7.7): what, the day and the time, opened by "Add".

const meetingRoutes = (answer: S["MeetingAdded"] = { entry: "EVT-9", changeset: "CS-9", merged: false }): Routes => ({
  "POST calendar/meetings": () => answer,
  "POST changesets/CS-9/undo": () => ({ restored: [0], skipped: [] }),
});

/** Opens the drawer from the agenda's button and returns the drawer. */
const addLine = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(await within(await column("Schedule")).findByRole("button", { name: "Add" }));
  return screen.findByRole("dialog", { name: "Add entry" });
};

/** Types a time into a time field of the drawer, in place of the one it starts with. */
const setTime = async (user: ReturnType<typeof userEvent.setup>, field: HTMLElement, value: string) => {
  await user.clear(field);
  await user.type(field, value);
  await user.tab();
};

/** Ticks "All day" in the drawer, so the entry has no time. */
const makeAllDay = async (user: ReturnType<typeof userEvent.setup>, drawer: HTMLElement) => {
  const box = within(drawer).getByRole("checkbox", { name: "All day" });
  if (!(box as HTMLInputElement).checked) await user.click(box);
};

test("the agenda has no form of its own: one button opens the drawer, with the cursor in its first field", async () => {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  open(meetingRoutes());
  const panel = await column("Schedule");
  expect(within(panel).queryByRole("textbox", { name: "What" })).toBeNull();
  const drawer = await addLine(user);
  await waitFor(() => expect(within(drawer).getByRole("textbox", { name: "What" })).toHaveFocus());
  expect(dayValue(within(drawer).getByLabelText("Day"))).toBe(TODAY);
  // Add is never disabled: pressed with no name it puts the cursor back on What and says why.
  expect(within(drawer).getByRole("button", { name: "Add entry" })).toBeEnabled();
});

test("the drawer: the title is one growing field that takes no new line, the day and the times are one group, and asking to add with the end before the start puts the cursor on the end", async () => {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  open(meetingRoutes());
  const drawer = await addLine(user);
  const what = within(drawer).getByRole("textbox", { name: "What" });
  expect(what.tagName).toBe("TEXTAREA");
  fireEvent.change(what, { target: { value: "Print\nsync" } });
  expect((what as HTMLTextAreaElement).value).toBe("Print sync");
  const group = drawer.querySelector(".meeting-times") as HTMLElement;
  for (const name of ["Day", "Starts at", "Ends at"]) expect(within(group).getByText(name)).toBeInTheDocument();
  await setTime(user, within(drawer).getByLabelText("Starts at"), "15:00");
  await setTime(user, within(drawer).getByLabelText("Ends at"), "14:00");
  expect(await within(drawer).findByText("It has to end after it starts.")).toBeInTheDocument();
  // The error carries an icon as well as its words and its color.
  expect(within(drawer).getByRole("alert").querySelector("svg")).not.toBeNull();
  await user.click(what);
  await user.keyboard("{Enter}");
  expect(within(drawer).getByLabelText("Ends at")).toHaveFocus();
});

test("a meeting is added from the drawer: what, the day (today until chosen) and the time, with Undo, and the drawer closes", async () => {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  const { calls } = open(meetingRoutes());
  const drawer = await addLine(user);
  await user.type(within(drawer).getByRole("textbox", { name: "What" }), "Print sync");
  fireEvent.change(within(drawer).getByLabelText("Day"), { target: { value: "2026-10-16" } });
  await setTime(user, within(drawer).getByLabelText("Starts at"), "15:00");
  await user.click(within(drawer).getByRole("button", { name: "Add entry" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST calendar/meetings")?.body).toEqual({ what: "Print sync", day: "2026-10-16", time: "15:00", until: "16:00", side: null, where: null, repeat: null, repeat_until: null, role: null }));
  expect(await screen.findByText("Print sync added to your calendar.")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add entry" })).toBeNull());
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-9/undo")).toBe(true));
});

test("the drawer starts timed with its end following the start, hides both under All day, and refuses an end that is not after the start", async () => {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  const { calls } = open(meetingRoutes());
  const drawer = await addLine(user);
  // A timed entry is the usual one: both times are there, and the end is already set.
  expect((within(drawer).getByLabelText("Starts at") as HTMLInputElement).value).not.toBe("");
  expect((within(drawer).getByLabelText("Ends at") as HTMLInputElement).value).not.toBe("");
  await user.click(within(drawer).getByRole("checkbox", { name: "All day" }));
  expect(within(drawer).queryByLabelText("Starts at")).toBeNull();
  expect(within(drawer).queryByLabelText("Ends at")).toBeNull();
  await user.click(within(drawer).getByRole("checkbox", { name: "All day" }));
  await user.type(within(drawer).getByRole("textbox", { name: "What" }), "Print sync");
  await setTime(user, within(drawer).getByLabelText("Starts at"), "15:00");
  // The end follows the start (an hour on, the setting's length) until the person chooses one.
  expect((within(drawer).getByLabelText("Ends at") as HTMLInputElement).value).not.toBe("");
  await setTime(user, within(drawer).getByLabelText("Ends at"), "14:00");
  expect(await within(drawer).findByText("It has to end after it starts.")).toBeInTheDocument();
  // Add stays pressable: pressed, it puts the cursor on the end field, which says why.
  await user.click(within(drawer).getByRole("button", { name: "Add entry" }));
  expect(within(drawer).getByLabelText("Ends at")).toHaveFocus();
  expect(calls.some((c) => c.route === "POST calendar/meetings")).toBe(false);
  // The error is the end field's own: it is marked and the field is described by it.
  const end = within(drawer).getByLabelText("Ends at");
  expect(end).toHaveAttribute("aria-invalid", "true");
  expect(end.getAttribute("aria-describedby")).toBe(within(drawer).getByRole("alert").id);
  await setTime(user, within(drawer).getByLabelText("Ends at"), "16:30");
  await user.click(within(drawer).getByRole("button", { name: "Add entry" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST calendar/meetings")?.body).toEqual({ what: "Print sync", day: TODAY, time: "15:00", until: "16:30", side: null, where: null, repeat: null, repeat_until: null, role: null }));
});

test("the drawer takes a place and how often it repeats, with a last day only when it does, and sends them", async () => {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  const { calls } = open(meetingRoutes());
  const drawer = await addLine(user);
  await user.type(within(drawer).getByRole("textbox", { name: "What" }), "Print sync");
  await user.type(within(drawer).getByRole("textbox", { name: "Place" }), "Room 2");
  await makeAllDay(user, drawer);
  // How often it repeats is behind More options; a list to pick from, never a box to type in; the last day is asked only once it repeats.
  await user.click(within(drawer).getByRole("button", { name: "More options" }));
  const repeat = within(drawer).getByRole("combobox", { name: "Repeats" });
  expect(within(await snapshotOf(repeat)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Does not repeat", "Every day", "Every week", "Every two weeks", "Every month"]);
  expect(within(drawer).queryByLabelText("Repeat until")).toBeNull();
  await user.selectOptions(repeat, "two_weeks");
  fireEvent.change(within(drawer).getByLabelText("Day"), { target: { value: "2026-10-16" } });
  fireEvent.change(within(drawer).getByLabelText("Repeat until"), { target: { value: "2026-10-01" } });
  expect(await within(drawer).findByText("It can't stop repeating before it starts.")).toBeInTheDocument();
  await user.click(within(drawer).getByRole("button", { name: "Add entry" }));
  expect(within(drawer).getByLabelText("Repeat until")).toHaveFocus();
  expect(calls.some((c) => c.route === "POST calendar/meetings")).toBe(false);
  fireEvent.change(within(drawer).getByLabelText("Repeat until"), { target: { value: "2026-12-18" } });
  await user.click(within(drawer).getByRole("button", { name: "Add entry" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST calendar/meetings")?.body).toEqual({ what: "Print sync", day: "2026-10-16", time: null, until: null, side: null, where: "Room 2", repeat: "two_weeks", repeat_until: "2026-12-18", role: null }));
});

test("with a side beside Personal the drawer asks which one the meeting belongs to, and sends it", async () => {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  const { calls } = open({
    ...meetingRoutes(),
    "GET setup/business": () => ({ business: true, name: "Orchard Press", personal: "PRJ-personal", sides: [{ project: "PRJ-orchard", kind: "business", name: "Orchard Press", removable: false }], chosen: "work" }),
  });
  const drawer = await addLine(user);
  await user.click(within(drawer).getByRole("button", { name: "More options" }));
  const side = await within(drawer).findByRole("combobox", { name: "Side" });
  expect(within(await snapshotOf(side)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Personal", "Orchard Press"]);
  await user.selectOptions(side, "PRJ-orchard");
  await makeAllDay(user, drawer);
  await user.type(within(drawer).getByRole("textbox", { name: "What" }), "Stock take{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST calendar/meetings")?.body).toEqual({ what: "Stock take", day: TODAY, time: null, until: null, side: "PRJ-orchard", where: null, repeat: null, repeat_until: null, role: null }));
});

test("an all-day entry is sent without a time, and Enter in the drawer adds it", async () => {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  const { calls } = open(meetingRoutes());
  const drawer = await addLine(user);
  await makeAllDay(user, drawer);
  await user.type(within(drawer).getByRole("textbox", { name: "What" }), "Offsite{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST calendar/meetings")?.body).toEqual({ what: "Offsite", day: TODAY, time: null, until: null, side: null, where: null, repeat: null, repeat_until: null, role: null }));
});

test("a meeting that is already there is merged into it and said so, with nothing to undo", async () => {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  open(meetingRoutes({ entry: null, changeset: null, merged: true, merged_with: "Print sync", where: "calendar" }));
  const drawer = await addLine(user);
  await makeAllDay(user, drawer);
  await user.type(within(drawer).getByRole("textbox", { name: "What" }), "print sync{Enter}");
  expect(await screen.findByText("Print sync is already on your calendar, so it was not added again.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
});

test("a refusal is told in the server's words and the drawer stays open with what was typed", async () => {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  open({ "POST calendar/meetings": () => new Refuse(409, "The day isn't one I can read; choose it from the calendar.") });
  const drawer = await addLine(user);
  await makeAllDay(user, drawer);
  await user.type(within(drawer).getByRole("textbox", { name: "What" }), "Print sync{Enter}");
  expect(await screen.findByText(/The day isn't one I can read/)).toBeInTheDocument();
  expect(within(drawer).getByRole("textbox", { name: "What" })).toHaveValue("Print sync");
});

test("on the phone a panel folded to one line says its source couldn't be read, never that it is empty", async () => {
  document.documentElement.setAttribute("data-narrow", "");
  open({
    ...EMPTY,
    "GET watch": () => [
      unread("cal", ["calendar"], "failed", { label: "Work calendar", problem: "Work calendar can't be read: the service refused the sign-in." }),
      unread("mail", ["mail"], "offline", { label: "Work mail" }),
    ],
  });
  expect(await screen.findByRole("button", { name: "Schedule · couldn't be read" })).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Came in · couldn't be read" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Schedule · nothing today" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Came in · nothing" })).toBeNull();
});

// ---- Check now when a source is on and nothing came in; the count of what was handled -------------------------------------

const NOTHING_CAME = { "GET today/arrived": () => ({ items: [], left_out: 0 }), "GET today/agenda": () => [] };

test("with a mailbox connected and nothing come in, Came in is drawn, and Check now works", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  const calls = fakeApi(
    routes({
      ...NOTHING_CAME,
      "GET watch": () => [watched("a", { reads: ["mail"] })],
      "POST today/arrived/check": () => ({ items: [], left_out: 0, set_aside: 0, new_items: 0, sources_read: 1, sources_failed: 0, sources_busy: 0, problems: [] }),
    }),
  );
  renderApp(<><TodayRail onView={vi.fn()} /><CheckNowControl /></>);
  const col = await column("Came in");
  expect(within(col).getByText("No mail has come in lately.")).toBeInTheDocument();
  const check = screen.getByRole("button", { name: "Check now" });
  await user.click(check);
  await waitFor(() => expect(calls.some((c) => c.route === "POST today/arrived/check")).toBe(true));
  expect(await screen.findByText("Nothing new")).toBeInTheDocument();
});

test("Came in draws no Check now button of its own: the one control is in the status menu", async () => {
  open({ "GET watch": () => [watched("a")] });
  const col = await column("Came in");
  await within(col).findByText("2 messages");
  expect(within(col).queryByRole("button", { name: /Check/ })).toBeNull();
});

test("one quiet line counts what was handled for the person today and opens Handled for you; with none it is left out", async () => {
  open({ "GET handled/counts": () => ({ set_aside: 9, read: 3, today: 12 }) });
  const col = await column("Came in");
  const link = await within(col).findByRole("link", { name: "12 taken care of today" });
  expect(link.getAttribute("href")).toMatch(/#work\/handled$/);
  cleanup();
  open({ "GET handled/counts": () => ({ set_aside: 9, read: 3, today: 0 }) });
  await within(await column("Came in")).findByText("2 messages");
  expect(screen.queryByRole("link", { name: /taken care of/ })).toBeNull();
});

test("handled mail alone is enough to draw Came in, since the count is there to read", async () => {
  open({ ...NOTHING_CAME, "GET watch": () => [], "GET handled/counts": () => ({ set_aside: 4, read: 0, today: 4 }) }, vi.fn(), undefined, true);
  expect(await screen.findByRole("link", { name: "4 taken care of today" })).toBeInTheDocument();
  expect(screen.queryByText("Nothing else needs you today")).toBeNull();
});

test("the week's list writes a date in a to-do's words as elsewhere, and drops the phrase the row's own day already says", async () => {
  fakeApi({
    "GET today/week": () => ({
      first: "2026-10-05",
      last: "2026-10-16",
      due: [
        { action: "ACT-5", text: `Send the venue list by ${TOMORROW}.`, due: TOMORROW, project: null, owners: [], mine: true, kind: "due" },
        { action: "ACT-6", text: `Plan the move, done on ${LATER}`, due: TOMORROW, project: null, owners: [], mine: true, kind: "due" },
      ],
      waiting: [],
      meetings: [],
    }),
  });
  const { container } = renderApp(<ThisWeekInspector />);
  expect(await screen.findByText("Send the venue list.")).toBeInTheDocument();
  expect(screen.getByText(`Plan the move, done on ${day(LATER)}`)).toBeInTheDocument();
  expect(container.textContent).not.toMatch(/2026-10-1[24]/);
});

test("came in: an unread message carries a dot, and a read one has none", async () => {
  open();
  const rows = within(await column("Came in")).getAllByRole("listitem");
  expect(rows[0].querySelector("[data-unread-dot]")).not.toBeNull();
  expect(rows[1].querySelector("[data-unread-dot]")).toBeNull();
});

// ---- The 4.6 `today` rail (section 316): calm, a few lines in each card ------------------------------------------------------

const calendar = (color: S["WatchSourceView"]["color"]): S["WatchSourceView"] => ({ ...watched("cal-1"), id: "cal-1", label: "Studio calendar", reads: ["calendar"], color });

test("the Schedule card is headed Today's schedule, with Open as a link and no count drawn; the region keeps its short name", async () => {
  open({ "GET watch": () => [calendar("teal")] });
  const card = await column("Schedule");
  expect(within(card).getByRole("heading", { level: 2, name: "Today's schedule" })).toBeInTheDocument();
  const link = await within(card).findByRole("link", { name: "Open the schedule" });
  expect(link).toHaveTextContent(/^Open$/);
  expect(link).toHaveAttribute("data-variant", "quiet");
  expect(card.querySelector("[data-group-count], [class*=count]:not(.sr)")).toBeNull();
});

test("a meeting stands on an edge in its calendar's color, and one named in a clash line says Clash", async () => {
  const meetings = [
    event({ title: "Standup", start: at(TODAY, 13), end: at(TODAY, 13, 30), entry: "EVT-1" }),
    event({ title: "Design review", start: at(TODAY, 15), end: at(TODAY, 16), entry: "EVT-2" }),
  ];
  open({
    "GET today/agenda": () => meetings,
    "GET watch": () => [calendar("teal")],
    "GET today/queue": () => [{ key: "clash:a:b", group: "risk", kind: "clash", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, entry: "EVT-1", other_entry: "EVT-2", text: "Standup", other: "Design review", state: "overlap", minutes: 15 }],
  });
  const card = await column("Schedule");
  const rows = await waitFor(() => {
    const found = card.querySelectorAll<HTMLElement>("[data-event]");
    expect(found).toHaveLength(2);
    return found;
  });
  expect(rows[0]).toHaveAttribute("data-calendar-color", "teal");
  await waitFor(() => expect(rows[0].querySelector("[data-clash]")).toHaveTextContent("Clash"));
  expect(rows[1].querySelector("[data-clash]")).toHaveTextContent("Clash");
});

test("a meeting named only as a further part of a run of clashes says Clash too", async () => {
  const meetings = [
    event({ title: "Standup", start: at(TODAY, 13), end: at(TODAY, 14), entry: "EVT-1" }),
    event({ title: "Design review", start: at(TODAY, 13), end: at(TODAY, 14), entry: "EVT-2" }),
    event({ title: "Budget check", start: at(TODAY, 13), end: at(TODAY, 14), entry: "EVT-3" }),
  ];
  open({
    "GET today/agenda": () => meetings,
    "GET watch": () => [calendar("teal")],
    "GET today/queue": () => [
      { key: "clash:a:b", group: "risk", kind: "clash", count: 3, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, entry: "EVT-1", other_entry: "EVT-2", text: "Standup", other: "Design review", state: "overlap", minutes: 60, items: [{ key: "clash:a:b#c", group: "risk", kind: "clash", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, entry: "EVT-3", text: "Budget check", items: [], parts: [] }], parts: [] },
    ],
  });
  const card = await column("Schedule");
  const rows = await waitFor(() => {
    const found = card.querySelectorAll<HTMLElement>("[data-event]");
    expect(found).toHaveLength(3);
    return found;
  });
  await waitFor(() => expect(rows[2].querySelector("[data-clash]")).toHaveTextContent("Clash"));
});

test("a connected calendar's meeting named in a clash line by its page says Clash too", async () => {
  const first = event({ title: "Walk-through", start: at(TODAY, 13), end: at(TODAY, 14), snapshot: "snap-a" });
  const second = event({ title: "Budget check-in", start: at(TODAY, 14), end: at(TODAY, 15), snapshot: "snap-b" });
  open({
    "GET today/agenda": () => [first, second],
    "GET watch": () => [calendar("teal")],
    "GET today/queue": () => [{ key: "clash:a:b", group: "risk", kind: "clash", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, event_page: `snap-a@${first.start}`, other_event_page: `snap-b@${second.start}`, text: "Walk-through", other: "Budget check-in", state: "travel", minutes: 0 }],
  });
  const card = await column("Schedule");
  const rows = await waitFor(() => {
    const found = card.querySelectorAll<HTMLElement>("[data-event]");
    expect(found).toHaveLength(2);
    return found;
  });
  await waitFor(() => expect(rows[0].querySelector("[data-clash]")).toHaveTextContent("Clash"));
  expect(rows[1].querySelector("[data-clash]")).toHaveTextContent("Clash");
});

test("the Schedule card holds the next three meetings and one line says how many more there are, linking to the schedule", async () => {
  const meetings = [13, 14, 15, 16, 17].map((hour) => event({ title: `Meeting at ${hour}`, start: at(TODAY, hour), end: at(TODAY, hour, 30), snapshot: `s-${hour}` }));
  open({ "GET today/agenda": () => meetings });
  const card = await column("Schedule");
  expect(await within(card).findByText("Meeting at 13")).toBeInTheDocument();
  expect(card.querySelectorAll("[data-event]")).toHaveLength(3);
  expect(within(card).queryByText("Meeting at 16")).toBeNull();
  const more = within(card).getByRole("link", { name: "2 more in the schedule" });
  expect(more.getAttribute("href")).toMatch(/#schedule$/);
});

test("Came in holds three messages and a quiet button for the rest, which opens them and puts them away", async () => {
  const user = userEvent.setup();
  const items = [1, 2, 3, 4, 5].map((n) => message({ title: `Mail ${n}`, sender: "Robin Sample", unread: false, snapshot: `m-${n}` }));
  open({ "GET today/arrived": () => ({ items, left_out: 0, set_aside: 0 }) });
  const card = await column("Came in");
  expect(await within(card).findByText("Mail 1")).toBeInTheDocument();
  expect(card.querySelectorAll("[data-came-in]")).toHaveLength(3);
  const more = within(card).getByRole("button", { name: "2 more" });
  expect(more).toHaveAttribute("data-variant", "quiet");
  await user.click(more);
  expect(card.querySelectorAll("[data-came-in]")).toHaveLength(5);
  await user.click(within(card).getByRole("button", { name: "Show fewer" }));
  expect(card.querySelectorAll("[data-came-in]")).toHaveLength(3);
});

// ---- the rows each card holds (ui.today.rail_rows) ----------------------------------------------------------------------

/** Opens the rail with the setting the app holds for the number of rows (the runtime configuration it started with). */
function openWithRows(rows: number, extra: Routes) {
  fakeApi(routes(extra));
  const { client } = renderApp(<TodayRail onView={vi.fn()} queueEmpty={false} />);
  client.setQueryData(["runtime-config"], rcFixture({ rail_rows: rows }));
}

test("ui.today.rail_rows sets how many meetings the Schedule card holds before its line for the rest", async () => {
  const meetings = [13, 14, 15, 16, 17].map((hour) => event({ title: `Meeting at ${hour}`, start: at(TODAY, hour), end: at(TODAY, hour, 30), snapshot: `s-${hour}` }));
  openWithRows(5, { "GET today/agenda": () => meetings });
  const card = await column("Schedule");
  expect(await within(card).findByText("Meeting at 17")).toBeInTheDocument();
  expect(card.querySelectorAll("[data-event]")).toHaveLength(5);
  expect(within(card).queryByRole("link", { name: /more in the schedule/ })).toBeNull();
});

test("a smaller ui.today.rail_rows holds fewer rows in each card and says how many more there are", async () => {
  const user = userEvent.setup();
  const meetings = [13, 14, 15, 16, 17].map((hour) => event({ title: `Meeting at ${hour}`, start: at(TODAY, hour), end: at(TODAY, hour, 30), snapshot: `s-${hour}` }));
  const items = [1, 2, 3, 4, 5].map((n) => message({ title: `Mail ${n}`, sender: "Robin Sample", unread: false, snapshot: `m-${n}` }));
  openWithRows(1, { "GET today/agenda": () => meetings, "GET today/arrived": () => ({ items, left_out: 0, set_aside: 0 }) });
  const schedule = await column("Schedule");
  expect(await within(schedule).findByText("Meeting at 13")).toBeInTheDocument();
  expect(schedule.querySelectorAll("[data-event]")).toHaveLength(1);
  expect(within(schedule).getByRole("link", { name: "4 more in the schedule" })).toBeInTheDocument();
  const came = await column("Came in");
  expect(await within(came).findByText("Mail 1")).toBeInTheDocument();
  expect(came.querySelectorAll("[data-came-in]")).toHaveLength(1);
  await user.click(within(came).getByRole("button", { name: "4 more" }));
  expect(came.querySelectorAll("[data-came-in]")).toHaveLength(5);
});

test("no button in the rail is filled", async () => {
  open({ "GET watch": () => [calendar("teal")] });
  await within(await column("Came in")).findByText("2 messages");
  expect(document.querySelectorAll('[data-weight="filled"]')).toHaveLength(0);
});

test("a source that was not read is named without its address in the rail, and said once when the card's own sentence names it", async () => {
  open({
    ...EMPTY,
    "GET watch": () => [unread("cal", ["calendar"], "failed", { label: "Your calendar, avery.lane@example.com", account: "avery.lane@example.com" }), watched("mail", { reads: ["mail"] })],
  });
  const col = await column("Schedule");
  expect(await within(col).findByText("Your calendar couldn't be read, so this list may be missing events.")).toBeInTheDocument();
  // The card's sentence already names the calendar: the short sentence is not drawn again, only the way to Connections.
  expect(within(col).queryByRole("alert")).toBeNull();
  expect(col.textContent?.match(/couldn't be read/g)).toHaveLength(1);
  expect(within(col).getByRole("link", { name: "Open Connections" })).toBeInTheDocument();
  expect(col.textContent).not.toMatch(/@|avery/i);
});

test("a source the card's own sentence does not name is named in a short sentence under it", async () => {
  open({ ...EMPTY, "GET watch": () => [unread("cal", ["calendar"], "failed", { label: "Studio calendar" }), watched("mail", { reads: ["mail"] })] });
  const col = await column("Schedule");
  expect(await within(col).findByRole("alert")).toHaveTextContent("Studio calendar couldn't be read.");
});

test("the Schedule is the rail's first card, before the Briefing, so the day is on the first screen (S-1330)", async () => {
  fakeApi(routes({ "GET brief": () => ({ form: "afternoon", day: "2026-10-11", forms: ["afternoon"], quiet: false, afternoon_from_hour: 12, on_today: 0, sections: [{ key: "changed", more: 0, lines: [{ key: "since:1", kind: "moved", ready: false, you: false, on_today_line: false, text: "Send the draft", change: "said", day: "2026-10-12" }] }] }) }));
  renderApp(<TodayRail onView={vi.fn()} workspace="Workspace" />);
  await column("Schedule");
  const rail = await screen.findByRole("group", { name: "Briefing, schedule and mail" });
  const brief = await within(rail).findByRole("heading", { name: /brief/i });
  const schedule = within(rail).getByRole("heading", { name: /schedule/i });
  expect(schedule.compareDocumentPosition(brief) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

describe("an entry with no end (S-2431)", () => {
  const lasting = (minutes: number): Routes => ({
    "GET settings": () => ({ fingerprint: "fp-1", items: [settingItem("ui.schedule.event_minutes", { type: "integer", value: minutes, default: 60 })] }),
    "GET today/agenda": () => [event({ title: "Open workshop", start: at(TODAY, 11, 30) })],
  });

  test("is still under way half an hour in, when a meeting usually lasts an hour", async () => {
    open(lasting(60));
    const col = await column("Schedule");
    expect(await within(col).findByText("Open workshop")).toBeInTheDocument();
    expect(within(col).queryByRole("button", { name: "1 earlier today" })).toBeNull();
  });

  test("is over after the length the calendar page uses, from the same setting", async () => {
    open(lasting(20));
    const col = await column("Schedule");
    expect(await within(col).findByRole("button", { name: "1 earlier today" })).toBeInTheDocument();
  });

  test("the entry added from Today lasts that length too", async () => {
    const { calls } = open({ ...lasting(20), "POST calendar/meetings": () => ({ changeset: "CS-1", record: "MTG-1", merged: false }) });
    const col = await column("Schedule");
    await within(col).findByRole("button", { name: "1 earlier today" });
    await userEvent.click(within(col).getByRole("button", { name: /Add/ }));
    const drawer = await screen.findByRole("dialog");
    await userEvent.type(within(drawer).getByLabelText("What"), "Call the printer{enter}");
    await waitFor(() => expect(calls.find((c) => c.route === "POST calendar/meetings")?.body).toMatchObject({ time: "13:00", until: "13:20" }));
  });
});
