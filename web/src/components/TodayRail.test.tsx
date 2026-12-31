import { eventPageView, settingsView, viewHref } from "../lib/views";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { Refuse, fakeApi, rcFixture, renderApp, type Routes, snapshotOf, dayValue } from "../test-utils";
import { TodayRail } from "./TodayRail";
import { settingItem } from "../lib/settings-fixtures";
import { setSideChoice } from "../lib/sides";
import { useCheckConnections } from "./CameInCard";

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

function open(extra: Routes = {}, onView = vi.fn(), onAddSource?: () => void) {
  const calls = fakeApi(routes(extra));
  renderApp(<><TodayRail onView={onView} onAddSource={onAddSource} /><CheckNowControl /></>);
  return { calls, onView };
}

/** A card of Today by its name, once what it asks has answered (it stands in its place while it loads). */
const column = async (name: string) => {
  await waitFor(() => expect(screen.getByRole("region", { name }).querySelector("[data-skeleton]")).toBeNull());
  return screen.getByRole("region", { name });
};

/** Came in, opened from its one line. */
const cameIn = async () => {
  const card = await column("Came in");
  // The line has its words once the messages are in.
  const line = await within(card).findByRole("button", { name: /^Came in ./ });
  if (line.getAttribute("aria-expanded") === "false") fireEvent.click(line);
  return card;
};

/** The entries the Schedule card lists for a day, in the order they stand. */
const entries = async (day: "Today" | "Tomorrow" = "Today") => within(await within(await column("Schedule")).findByRole("list", { name: day })).getAllByRole("listitem");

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
  await within(await column("Came in")).findByText("1 message today");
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
    "GET today/agenda": () => [event({ title: "Standup", start: at(TODAY, 13), end: at(TODAY, 13, 30) }), ...agenda.slice(2)],
    "GET today/week": () => ({
      first: "2026-10-05",
      last: "2026-10-16",
      due: [{ action: "ACT-5", text: "Send the estimate", due: TOMORROW, project: null, owners: [], mine: true, kind: "due" }],
      waiting: [{ person: "PER-2", person_name: person, count: 2, due: null }],
      meetings: [event({ title: "Standup", start: at(TODAY, 13), end: at(TODAY, 13, 30) }), event({ title: "Offsite", start: at(LATER, 9), days: [LATER] })],
    }),
  });
  const col = await column("Schedule");
  expect(await within(col).findByText("Standup")).toBeInTheDocument();
  // The card is named after the day: no day heading and no line for the time it is.
  expect(within(col).queryByRole("heading", { name: "Today" })).toBeNull();
  expect(within(col).queryByText(/^Now/)).toBeNull();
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

test("the card opens on what comes next: all-day entries, then the next one on its band with its end and place, and what is over has left it", async () => {
  open({ "GET today/agenda": () => [...agenda.slice(0, 2), event({ title: "Design review", start: at(TODAY, 15), end: at(TODAY, 16), where: "Room 2" }), event({ title: "Print check", start: at(TODAY, 16), end: at(TODAY, 17), where: "Room 3" })] });
  const rows = await entries();
  expect(rows.map((r) => r.getAttribute("data-agenda"))).toEqual(["line", "next", "line"]);
  expect(rows[0]).toHaveTextContent(/^All day/);
  expect(rows[0]).toHaveTextContent("Quarterly planning");
  expect(rows[1]).toHaveTextContent("Next: Design review");
  expect(rows[1]).toHaveTextContent(/Until (4:00\sPM|16:00) · Room 2/);
  // The others are one line: a time and a title, whose whole is its tooltip.
  expect(rows[2]).toHaveTextContent(/^(5:00|4:00\sPM|16:00)\s?Print check$/);
  expect(within(rows[2]).getByText("Print check").parentElement).toHaveAttribute("title", "Print check");
  // Standup ended at half past nine.
  expect(screen.queryByText("Standup")).toBeNull();
});

test("an entry going on now is the next one", async () => {
  open({ "GET today/agenda": () => [event({ title: "Workshop", start: at(TODAY, 11), end: at(TODAY, 13) }), event({ title: "Print check", start: at(TODAY, 16) })] });
  const rows = await entries();
  expect(rows[0]).toHaveAttribute("data-agenda", "next");
  expect(rows[0]).toHaveTextContent("Next: Workshop");
});

test("an entry's title opens its page in the app, and the next one's menu opens it in the calendar it came from, with the site it goes to", async () => {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  open({ "GET today/agenda": () => [agenda[2]] });
  const [row] = await entries();
  expect(within(row).getByRole("link", { name: "Design review" }).getAttribute("href")).toMatch(/#records\/event-page\/|#records\//);
  await user.click(within(row).getByRole("button", { name: "More actions for Design review" }));
  const item = await screen.findByRole("menuitem", { name: /Open in your calendar/ });
  expect(item).toHaveAttribute("href", agenda[2].link);
  expect(item).toHaveTextContent("meet.example.com");
});

test("a place that is an address is a link with its real site, never the raw address", async () => {
  open({ "GET today/agenda": () => [event({ title: "Design review", where: `${WEB}meet.example.com/room/42` })] });
  const [row] = await entries();
  expect(within(row).getByRole("link", { name: "Open the link" })).toHaveAttribute("href", `${WEB}meet.example.com/room/42`);
  expect(row).toHaveTextContent("(meet.example.com)");
  expect(row).not.toHaveTextContent("room/42");
});

test("an entry that was called off says so and why, and is never the next one", async () => {
  open({ "GET today/agenda": () => [event({ title: "Budget call", start: at(TODAY, 13), cancelled: true, called_off_why: "We can't make it today" }), event({ title: "Design review", start: at(TODAY, 15) })] });
  const rows = await entries();
  expect(rows[0]).toHaveTextContent("Called off: We can't make it today");
  expect(rows[0]).toHaveAttribute("data-agenda", "line");
  expect(rows[1]).toHaveTextContent("Next: Design review");
});

const breakfast = event({ title: "Team breakfast", start: at(TOMORROW, 8), end: at(TOMORROW, 9), days: [TOMORROW], where: "Room A" });
const review = event({ title: "Print review", start: at(TOMORROW, 11), days: [TOMORROW] });

test("with two entries or fewer left today the card goes on to tomorrow's first entry, and with three it does not", async () => {
  const left = [13, 14, 15].map((hour) => event({ title: `Meeting at ${hour}`, start: at(TODAY, hour) }));
  open({ "GET today/agenda": () => [...left.slice(0, 2), review, breakfast] });
  const rows = await entries("Tomorrow");
  expect(rows).toHaveLength(1);
  expect(rows[0]).toHaveTextContent("Team breakfast");
  expect(rows[0]).toHaveAttribute("data-agenda", "line");
  cleanup();
  open({ "GET today/agenda": () => [...left, breakfast] });
  await entries();
  expect(screen.queryByText("Tomorrow")).toBeNull();
  expect(screen.queryByText("Team breakfast")).toBeNull();
});

test("once today is done the card says so and lists up to three of tomorrow's entries, the first of them as the next", async () => {
  const more = [13, 14].map((hour) => event({ title: `Meeting at ${hour}`, start: at(TOMORROW, hour), days: [TOMORROW] }));
  open({ "GET today/agenda": () => [event({ title: "Standup", start: at(TODAY, 9), end: at(TODAY, 9, 30) }), breakfast, review, ...more] });
  const rows = await entries("Tomorrow");
  expect(rows.map((r) => within(r).getByRole("link").textContent)).toEqual(["Team breakfast", "Print review", "Meeting at 13"]);
  expect(rows[0]).toHaveTextContent("Next: Team breakfast");
  const card = await column("Schedule");
  expect(within(card).getByText("Nothing more today.")).toBeInTheDocument();
  expect(within(card).queryByRole("list", { name: "Today" })).toBeNull();
});

test("with nothing today or tomorrow the card says that and nothing else", async () => {
  open({ "GET today/agenda": () => [agenda[4]], "GET watch": () => [watched("cal", { reads: ["calendar"] })] });
  const card = await column("Schedule");
  expect(within(card).getByText("Nothing today or tomorrow.")).toBeInTheDocument();
  expect(within(card).queryByRole("listitem")).toBeNull();
  expect(within(card).queryByText("Nothing more today.")).toBeNull();
});

const week = (days_off: S["WeekAheadDayOffView"][]): S["WeekAheadView"] => ({ first: TOMORROW, last: "2026-10-16", state: "empty", sentence: null, rows: [], read_again: true, days_off, working_days: 4 });

test("a day off in the next seven days is the card's last line, several are one line, and today's and later ones are left out", async () => {
  open({ "GET week-ahead": () => week([{ day: TODAY, reason: "Founders' Day" }, { day: "2026-10-16", reason: "Harvest Day" }, { day: "2026-10-19", reason: "Too far" }]) });
  const card = await column("Schedule");
  await waitFor(() => expect(card.querySelector("[data-day-off]")).toHaveTextContent(/^Friday, October 16 is a day off \(Harvest Day\)$/));
  cleanup();
  open({ "GET week-ahead": () => week([{ day: "2026-10-15", reason: "Harvest Eve" }, { day: "2026-10-16", reason: "Harvest Day" }]) });
  const both = await column("Schedule");
  await waitFor(() => expect(both.querySelector("[data-day-off]")).toHaveTextContent(/^Days off: Thu, Oct 15 and Fri, Oct 16$/));
});

test("deliveries with no day are one line that opens the list in place, each with its carrier's page", async () => {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  const parcel = (n: number) => event({ title: `Paper parcel ${n}`, snapshot: `EVT-${n}`, source: "", own: true, all_day: true, days: [], start: TODAY, delivery: { dated: false, status: "on_its_way", carrier: "Parcel Co", track: `${WEB}track.example.com/${n}` } as S["DeliveryView"] });
  open({ "GET today/agenda": () => [event({ title: "Design review" }), parcel(1), parcel(2)] });
  const card = await column("Schedule");
  const line = await within(card).findByRole("button", { name: "On its way: 2" });
  expect(within(card).queryByText("Paper parcel 1")).toBeNull();
  await user.click(line);
  const rows = within(within(card).getByRole("list", { name: "On its way" })).getAllByRole("listitem");
  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent("No date yet · Parcel Co");
  expect(within(rows[0]).getByRole("link", { name: "Track" })).toHaveAttribute("href", `${WEB}track.example.com/1`);
  await user.click(line);
  expect(within(card).queryByText("Paper parcel 1")).toBeNull();
});

test("all-day entries come first, the app's own among them, then the timed ones", async () => {
  open({
    "GET today/agenda": () => [
      event({ title: "Standup", start: at(TODAY, 13), end: at(TODAY, 13, 30) }),
      event({ title: "Planning", all_day: true, start: TODAY, days: [TODAY] }),
      event({ title: "Delivery window", snapshot: "EVT-1", source: "", own: true, all_day: true, start: TODAY, end: TOMORROW, days: [TODAY, TOMORROW] }),
    ],
  });
  const rows = await entries();
  expect(rows.map((r) => within(r).getByRole("link").textContent)).toEqual(["Planning", "Delivery window", "Standup"]);
  expect(rows[1]).toHaveTextContent(/^All day/);
});

test("the next meeting, when it is one of a series, says how many open items wait for it, linking to the series' page; with none it says nothing", async () => {
  const sync = (extra: Partial<S["AgendaItemView"]>) => event({ title: "Print sync", start: at(TODAY, 13), series: "SER-1", ...extra });
  open({ "GET today/agenda": () => [sync({ open_items: 3 })] });
  const [row] = await entries();
  expect(within(row).getByRole("link", { name: "3 open" }).getAttribute("href")).toMatch(/#records\/series\/SER-1$/);
  cleanup();
  open({ "GET today/agenda": () => [sync({ open_items: 0 })] });
  expect((await entries())[0]).not.toHaveTextContent(/open/);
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

test("an entry's title opens the page kept for it, its own page for the app's own, or what its calendar says", async () => {
  open({
    "GET today/agenda": () => [
      event({ title: "Harbor stand-up", start: at(TODAY, 13), entry: "EVT-7" }),
      event({ title: "Take the tablets", start: at(TODAY, 14), snapshot: "EVT-8", source: "", own: true }),
      event({ title: "Standup", start: at(TODAY, 15) }),
    ],
  });
  const hrefs = (await entries()).map((r) => within(r).getByRole("link").getAttribute("href"));
  expect(hrefs[0]).toMatch(/#records\/event\/EVT-7$/);
  expect(hrefs[1]).toMatch(/#records\/event\/EVT-8$/);
  expect(hrefs[2]).toBe(viewHref(eventPageView("snap-Standup", at(TODAY, 15))));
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
  expect((await entries()).map((r) => within(r).getByRole("link").textContent)).toEqual(["Lunch with Robin", "Design review", "Evening class"]);
});

test("Came in is one line that says how many messages came in today, and opens to one line for each: who, what and when", async () => {
  open();
  const col = await column("Came in");
  const line = await within(col).findByRole("button", { name: "Came in 1 message today" });
  expect(line).toHaveAttribute("aria-expanded", "false");
  expect(within(col).queryByRole("listitem")).toBeNull();
  await cameIn();
  const rows = within(col).getAllByRole("listitem");
  expect(rows[0]).toHaveTextContent("Robin Sample");
  const link = within(rows[0]).getByRole("link", { name: "Proof is ready" });
  expect(link).toHaveAttribute("target", "_blank");
  expect(link.closest("[title]")).toHaveAttribute("title", "Proof is ready (mail.example.com)");
  expect(within(rows[0]).getByRole("button", { name: "More actions for Proof is ready" })).toBeInTheDocument();
  expect(rows[0].querySelector("time")!.textContent).toMatch(/9:14|09:14/);
  expect(rows[1].querySelector("time")!.textContent).toBe("Fri");
  // Unread mail is not marked, and what was set aside or closed is counted on What changed, never here.
  expect(col).not.toHaveTextContent(/New/);
  expect(within(col).queryByText(/set aside|closed by your rules/)).toBeNull();
});

test("the next meeting names the side it is on, and with a second calendar each row's mark names its calendar, never the account's address", async () => {
  const sides = [
    { project: "PRJ-w", kind: "business", name: "Work side", removable: false, filed: 0 },
    { project: "PRJ-h", kind: "job", name: "Home side", removable: false, filed: 0 },
  ];
  open({
    "GET setup/business": () => ({ business: true, name: "Work side", personal: "PRJ-0", sides, chosen: null }),
    "GET views": () => [],
    "GET watch": () => [watched("cal-1", { label: "Studio calendar, avery@example.com", reads: ["calendar"], color: "teal" }), watched("cal-2", { label: "Home calendar, avery.home@example.com", reads: ["calendar"], color: "orange" })],
    "GET today/agenda": () => [event({ title: "Standup", source: "cal-1", side: "PRJ-w", where: "Room A" }), event({ title: "Piano", source: "cal-2", side: "PRJ-h", start: at(TODAY, 17) })],
  });
  const col = await column("Schedule");
  expect(await within(col).findByText("Work side")).toBeInTheDocument();
  const rows = await entries();
  expect(rows[0].querySelector("[data-calendar]")).toHaveAttribute("data-calendar", "teal");
  expect(rows[1].querySelector("[data-calendar]")).toHaveTextContent("Home calendar");
  expect(rows[1].querySelector("[data-calendar]")).toHaveAttribute("title", "Home calendar");
  expect(col.outerHTML).not.toContain("@example.com");
});

test("with nothing connected and setup finished, the Schedule card offers to connect a calendar and Came in is not drawn", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  const { onView } = open({ "GET today/agenda": () => [], "GET today/arrived": () => ({ items: [], left_out: 0 }) });
  expect(await screen.findByText("Your day shows here once your calendar is connected.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Connect a calendar" }));
  expect(onView).toHaveBeenLastCalledWith(settingsView("connections"));
  await waitFor(() => expect(screen.queryByRole("region", { name: "Came in" })).toBeNull());
});

test("while setup is open the cards leave the connect lines out, and the empty schedule links to Connections", async () => {
  open(
    { "GET today/agenda": () => [], "GET today/arrived": () => ({ items: [], left_out: 0 }), "GET setup": () => ({ finished: false, steps: [], settled: 0, total: 3 }) },
    vi.fn(),
    vi.fn(),
  );
  expect(screen.queryByRole("region", { name: "Came in" })).toBeNull();
  // The Schedule card is always drawn, and with no calendar connected it links to Connections
  // (the setup line offers the add form while setup is open).
  const schedule = await column("Schedule");
  expect(within(schedule).getByText("Your day shows here once your calendar is connected.")).toBeInTheDocument();
  expect(within(schedule).getByRole("link", { name: "Connect a calendar" }).getAttribute("href")).toMatch(/#settings\/connections$/);
  expect(within(schedule).getByRole("link", { name: "Open the schedule" })).toBeInTheDocument();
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

test("with no source set up, the Schedule card offers Connect, which opens Connections on the add form", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  const onAddSource = vi.fn();
  const { onView } = open(EMPTY, vi.fn(), onAddSource);
  await user.click(await screen.findByRole("button", { name: "Connect a calendar" }));
  expect(onAddSource).toHaveBeenCalledTimes(1);
  expect(onView).not.toHaveBeenCalled();
});

test("when every calendar is off, or only a mailbox is connected, the Schedule card still offers Connect", async () => {
  open({ ...EMPTY, "GET watch": () => [watched("a", { enabled: false }), watched("b", { enabled: false })] });
  expect(await screen.findByRole("button", { name: "Connect a calendar" })).toBeInTheDocument();
  cleanup();
  open({ ...EMPTY, "GET watch": () => [watched("a", { reads: ["mail"] })] });
  expect(await screen.findByRole("button", { name: "Connect a calendar" })).toBeInTheDocument();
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
  );
  expect(await screen.findByText("Nothing today or tomorrow.")).toBeInTheDocument();
  const regions = within(screen.getByRole("group", { name: "Schedule and mail" })).getAllByRole("region");
  expect(regions).toHaveLength(1);
  expect(within(regions[0]).getByText("Nothing today or tomorrow.")).toBeInTheDocument();
  expect(screen.queryByText(/^Checked /)).toBeNull();
  expect(screen.queryByText("Not checked yet")).toBeNull();
  expect(screen.queryByRole("link", { name: "Connect a calendar" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Connect a calendar" })).toBeNull();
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
  expect(await screen.findByRole("button", { name: "Came in 1 message today" })).toBeInTheDocument();
});

function checked(over: Partial<S["InboxCheckView"]> = {}): S["InboxCheckView"] {
  return { ...inbox, new_items: 0, changed_items: 0, removed_items: 0, older_found: 0, sources_read: 1, sources_failed: 0, sources_offline: 0, sources_throttled: 0, sources_busy: 0, problems: [], ...over };
}

test("the count is of everything that came in, and what the list leaves out is said by mailbox (S-2273)", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  const items = Array.from({ length: 50 }, (_, i) => message({ snapshot: `SNAP-${i}`, title: `Order ${i + 1}`, source: "shop" }));
  open({
    "GET watch": () => [watched("shop", { label: "Shop mail" }), watched("home", { label: "Home mail" })],
    // Every message listed is today's, so the whole day's count is asked for by the day's own two ends.
    "GET today/arrived": (_body: unknown, query?: URLSearchParams) => (query?.get("from") ? { ...inbox, items: [], total: new Date(query.get("from")!).getTime() === new Date(2026, 9, 11).getTime() ? 64 : 0 } : { ...inbox, items, total: 80, mailboxes: [{ source: "shop", count: 78 }, { source: "home", count: 2 }] }),
  });
  const col = await cameIn();
  expect(await within(col).findByText("64 messages today")).toBeInTheDocument();
  const listed = () => col.querySelectorAll("[data-message]").length;
  // The button says how many of what it opens are not among today's (S-3203).
  await user.click(await within(col).findByRole("button", { name: "See all 80: 64 today, 16 before" }));
  expect(listed()).toBe(50);
  expect(within(col).getByText("30 older messages aren’t listed here: Shop mail (28) and Home mail (2)")).toBeInTheDocument();
});

test("See all says how many of its messages are from before today, and only the number when every one is today's (S-3203)", async () => {
  const some = (n: number, received: string) => Array.from({ length: n }, (_, i) => message({ snapshot: `${received}-${i}`, title: `Letter ${i} of ${received}`, received }));
  const [now, before] = [at("2026-10-11", 8), at("2026-10-10", 20)];
  for (const [items, says] of [
    [[...some(4, now), ...some(3, before)], "See all 7: 4 today, 3 before"],
    [some(4, now), "See all 4"],
  ] as const) {
    open({ "GET today/arrived": () => ({ ...inbox, items: [...items], total: items.length }) });
    const col = await cameIn();
    expect(await within(col).findByText("4 messages today")).toBeInTheDocument();
    expect(within(col).getByRole("button", { name: /^See all/ })).toHaveTextContent(new RegExp(`^${says}$`));
    cleanup();
  }
});

test("automatic mail with nothing for me is one line that opens exactly those messages (S-2751)", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  const quiet = ["This week in review", "New in the app"].map((title, i) => message({ snapshot: `SNAP-Q${i}`, title }));
  const { calls } = open({
    "GET today/arrived": () => ({ ...inbox, items: [message({ snapshot: "SNAP-1", title: "A letter" })], total: 1, quiet: 2 }),
    "GET today/arrived?quiet=true": () => ({ ...inbox, items: quiet, total: 2, quiet: 2 }),
  });
  const col = await cameIn();
  const line = await within(col).findByRole("button", { name: "2 automatic messages with nothing for you" });
  expect(within(col).getByText("1 message today")).toBeInTheDocument();
  expect(within(col).queryByText("New in the app")).toBeNull();
  expect(calls.some((c) => c.route.includes("quiet"))).toBe(false);
  await user.click(line);
  expect(await within(col).findByText("New in the app")).toBeInTheDocument();
  expect(col.querySelectorAll("[data-came-in-quiet] [data-message]").length).toBe(2);
  await user.click(line);
  expect(within(col).queryByText("New in the app")).toBeNull();
});

test("with only automatic mail Came in is not drawn, and where found mail is still being read it says what has come in (S-2751)", async () => {
  const quiet = { "GET today/arrived": () => ({ ...inbox, items: [], total: 0, quiet: 1 }), "GET watch": () => [watched("a", { reads: ["mail"] })] };
  open(quiet);
  await column("Schedule");
  await waitFor(() => expect(screen.queryByRole("region", { name: "Came in" })).toBeNull());
  cleanup();
  open({ ...quiet, "GET today/acquisition": () => acquisitionView({ new_mail: { waiting: 3, running: 0, held: 0 } }) });
  const col = await cameIn();
  expect(await within(col).findByRole("button", { name: "Came in still being read" })).toBeInTheDocument();
  expect(within(col).getByText("Only automatic mail has come in, with nothing for you.")).toBeInTheDocument();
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
  const col = await cameIn();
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
  const col = await cameIn();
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
  const col = await cameIn();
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
    const col = await cameIn();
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
  const col = await cameIn();
  const button = await screen.findByRole("button", { name: "Check now" });
  fireEvent.click(button);
  fireEvent.click(button);
  expect(await within(col).findByText("Checking your connections…")).toBeInTheDocument();
  expect(calls.filter((c) => c.route === "POST today/arrived/check")).toHaveLength(1);
  release();
  await waitFor(() => expect(within(col).queryByText("Checking your connections…")).toBeNull());
});

test("a mailbox that can't be read is said on the folded line itself, by its name without the address, and inside with why", async () => {
  const none = { found: 0, done: 0, waiting: 0, running: 0, held: 0, failed: 0 };
  const source = (read_state: "stale" | "failed", id = "a"): S["AcquisitionView"]["sources"][number] => ({ source: id, label: `Studio mail ${id}, avery@example.com`, reading: "first_window", discovery: "finished", first_window: none, history: none, read_state, last_read_at: at(TODAY, 1, 0), phase: "complete", taken: 0, window: "none" });
  const said = async (...sources: S["AcquisitionView"]["sources"]) => {
    cleanup();
    open({ "GET watch": () => [watched("a")], "GET today/acquisition": () => acquisitionView({ sources }) });
    return column("Came in");
  };
  expect(await within(await said(source("failed"))).findByRole("button", { name: "Came in · Couldn't read Studio mail a" })).toHaveAttribute("aria-expanded", "false");
  expect(await within(await said(source("failed"), source("failed", "b"))).findByRole("button", { name: "Came in · Couldn't read 2 mailboxes" })).toBeInTheDocument();
  const stale = await said(source("stale"));
  expect(await within(stale).findByRole("button", { name: "Came in · Studio mail a not read lately" })).toBeInTheDocument();
  await cameIn();
  // The messages that are there are still listed under it.
  expect(within(stale).getByText(/hasn't been read since .*, so this list may be missing messages\.$/)).toBeInTheDocument();
  expect(within(stale).getByText("Proof is ready")).toBeInTheDocument();
});

test("mail that couldn't be loaded is said on the folded line", async () => {
  open({ "GET today/arrived": () => new Refuse(500, "down") });
  expect(await screen.findByRole("button", { name: "Came in · Couldn't load your mail" })).toBeInTheDocument();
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

// ---- Correct, and what was learned -------------------------------------------------------------------------------

test("an entry in the app's own calendar has Correct; an event read from a calendar does not", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  const { calls } = open({
    "GET today/agenda": () => [
      event({ title: "Standup", start: at(TODAY, 13), end: at(TODAY, 13, 30) }),
      event({ title: "Delivery window", snapshot: "EVT-1", source: "", own: true, all_day: true, start: TODAY, days: [TODAY] }),
    ],
    "POST items/event/EVT-1/change": () => ({ ok: "EVT-1", request: null, signal: "SIG-2" }),
  });
  const col = await column("Schedule");
  await within(col).findByText("Delivery window");
  expect(within(col).queryByRole("button", { name: "More actions for Standup" })).toBeNull();
  await user.click(within(col).getByRole("button", { name: "More actions for Delivery window" }));
  await user.click(screen.getByRole("menuitem", { name: "Correct Helper" }));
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
  expect(within(col).queryByText(/^Nothing (more )?today/)).toBeNull();
  // The mail source reads fine and nothing came in, so Came in has nothing to say.
  expect(screen.queryByRole("region", { name: "Came in" })).toBeNull();
});

test("a mailbox that wasn't read for want of a network is said on Came in's line and inside, and the calendar card is unaffected", async () => {
  open({ ...EMPTY, "GET watch": () => [unread("mail", ["mail"], "offline", { label: "Work mail" }), watched("cal", { reads: ["calendar"] })] });
  const col = await cameIn();
  expect(await within(col).findByRole("button", { name: "Came in · Couldn't read Work mail" })).toBeInTheDocument();
  expect(within(col).getByText("Your mail couldn't be read, so this list may be missing messages.")).toBeInTheDocument();
  expect(await within(col).findByRole("alert")).toHaveTextContent("Work mail couldn't be checked without an internet connection. It will retry automatically.");
  expect(within(col).queryByText("No mail has come in lately.")).toBeNull();
  // The calendar card has no unread source of its own and nothing in it, so it says nothing is on.
  expect(within(await column("Schedule")).getByText("Nothing today or tomorrow.")).toBeInTheDocument();
});

test("a source that is off is not reported, so a calendar with nothing in it says nothing is on today", async () => {
  open({ ...EMPTY, "GET watch": () => [unread("cal", ["calendar"], "failed", { enabled: false }), watched("b", { reads: ["calendar"] })] }, vi.fn(), vi.fn());
  const schedule = await column("Schedule");
  expect(within(schedule).getByText("Nothing today or tomorrow.")).toBeInTheDocument();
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
  await screen.findByRole("group", { name: "Schedule and mail" });
  // The card is one line once it has answered, so it is looked for by its words, not through the panel that stood there loading.
  expect(await screen.findByText("Nothing today or tomorrow.")).toBeInTheDocument();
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
  await user.click(await within(await column("Schedule")).findByRole("button", { name: "Add an entry" }));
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
  expect(await screen.findByRole("button", { name: "Came in · Couldn't read Work mail" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Schedule · nothing today" })).toBeNull();
});

// ---- Check now when a source is on and nothing came in; the count of what was handled -------------------------------------

const NOTHING_CAME = { "GET today/arrived": () => ({ items: [], left_out: 0 }), "GET today/agenda": () => [] };

test("with a mailbox connected and nothing come in today, Came in is not drawn, and Check now works without it", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  const { calls } = open({
    ...NOTHING_CAME,
    "GET watch": () => [watched("a", { reads: ["mail"] })],
    "POST today/arrived/check": () => ({ items: [], left_out: 0, set_aside: 0, new_items: 0, sources_read: 1, sources_failed: 0, sources_busy: 0, problems: [] }),
  });
  await column("Schedule");
  await waitFor(() => expect(screen.queryByRole("region", { name: "Came in" })).toBeNull());
  await user.click(screen.getByRole("button", { name: "Check now" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST today/arrived/check")).toBe(true));
  expect(await screen.findByText("Nothing new")).toBeInTheDocument();
});

test("mail from an earlier day alone does not draw Came in", async () => {
  open({ "GET today/arrived": () => ({ ...inbox, items: [inbox.items[1]], total: 1 }), "GET watch": () => [watched("a", { reads: ["mail"] })] });
  await column("Schedule");
  await waitFor(() => expect(screen.queryByRole("region", { name: "Came in" })).toBeNull());
});

test("Came in draws no Check now button of its own: the one control is in the status menu", async () => {
  open({ "GET watch": () => [watched("a")] });
  const col = await cameIn();
  await within(col).findByText("1 message today");
  expect(within(col).queryByRole("button", { name: /Check/ })).toBeNull();
});

test("opened, Came in is three messages and one line for the rest: the automatic mail and the last check come with all of them (S-3187)", async () => {
  const user = userEvent.setup({ advanceTimers: () => {} });
  const five = Array.from({ length: 5 }, (_, i) => message({ snapshot: `SNAP-${i}`, title: `Letter ${i}`, sender: "Northfield Storage", sender_known: false, sender_address: "billing@mail.example.com" }));
  open({
    "GET today/arrived": () => ({ ...inbox, items: five, total: 5, quiet: 1 }),
    "GET today/acquisition": () => acquisitionView({ last_check: { at: "2026-10-11T08:00:00", read: 1, new: 0, changed: 0, removed: 0, older_found: 0, failed: 0, offline: 0, throttled: 0, busy: 0, problems: [] } as unknown as S["LastCheckView"] }),
    "GET handled/counts": () => ({ set_aside: 9, read: 3, today: 12 }),
  });
  const col = await cameIn();
  const all = await within(col).findByRole("button", { name: "See all 5" });
  expect(col.querySelectorAll("[data-message]").length).toBe(3);
  expect(within(col).getAllByText(/· Northfield Storage \(mail\.example\.com\)$/).length).toBe(3);
  expect(within(col).queryByText(/billing@/)).toBeNull();
  expect(col.querySelector("[data-came-in-quiet]")).toBeNull();
  expect(col.querySelector("[data-last-check]")).toBeNull();
  expect(within(col).queryByText(/taken care of/)).toBeNull();
  await user.click(all);
  expect(col.querySelectorAll("[data-message]").length).toBe(5);
  expect(within(col).getByRole("button", { name: "1 automatic message with nothing for you" })).toBeInTheDocument();
  expect(col.querySelector("[data-last-check]")).not.toBeNull();
  expect(within(col).getByRole("button", { name: "Show fewer" })).toBeInTheDocument();
});

test("handled mail alone does not draw Came in: the way to it is the greeting's own line", async () => {
  open({ ...NOTHING_CAME, "GET watch": () => [], "GET handled/counts": () => ({ set_aside: 4, read: 0, today: 4 }) }, vi.fn(), undefined);
  await column("Schedule");
  await waitFor(() => expect(screen.queryByRole("region", { name: "Came in" })).toBeNull());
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
  // Beside it, a plus that adds an entry.
  expect(within(card).getByRole("button", { name: "Add an entry" })).toBeInTheDocument();
  expect(card.querySelector("[data-group-count], [class*=count]:not(.sr)")).toBeNull();
});

test("one calendar alone gives its rows no color mark, and a meeting named in a clash line says Clash", async () => {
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
    const found = card.querySelectorAll<HTMLElement>("[data-agenda]");
    expect(found).toHaveLength(2);
    return found;
  });
  expect(card.querySelector("[data-calendar]")).toBeNull();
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
    const found = card.querySelectorAll<HTMLElement>("[data-agenda]");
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
    const found = card.querySelectorAll<HTMLElement>("[data-agenda]");
    expect(found).toHaveLength(2);
    return found;
  });
  await waitFor(() => expect(rows[0].querySelector("[data-clash]")).toHaveTextContent("Clash"));
  expect(rows[1].querySelector("[data-clash]")).toHaveTextContent("Clash");
});

test("the Schedule card holds the next meeting and three more, and one press shows the rest in place and puts them away", async () => {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  const meetings = [13, 14, 15, 16, 17, 18].map((hour) => event({ title: `Meeting at ${hour}`, start: at(TODAY, hour), end: at(TODAY, hour, 30), snapshot: `s-${hour}` }));
  open({ "GET today/agenda": () => meetings });
  const card = await column("Schedule");
  expect(await entries()).toHaveLength(4);
  expect(within(card).queryByText("Meeting at 17")).toBeNull();
  await user.click(within(card).getByRole("button", { name: "Show 2 more" }));
  expect(await entries()).toHaveLength(6);
  await user.click(within(card).getByRole("button", { name: "Show fewer" }));
  expect(await entries()).toHaveLength(4);
});

test("however many all-day entries there are, the next meeting stays on the card", async () => {
  const days = [1, 2, 3, 4].map((n) => event({ title: `Fair day ${n}`, all_day: true, start: TODAY, snapshot: `d-${n}` }));
  open({ "GET today/agenda": () => [...days, event({ title: "Design review" })] });
  const rows = await entries();
  expect(rows.map((r) => within(r).getByRole("link").textContent)).toEqual(["Fair day 1", "Fair day 2", "Fair day 3", "Design review"]);
  expect(screen.getByRole("button", { name: "Show 1 more" })).toBeInTheDocument();
});

test("Came in holds three messages and a quiet button for the rest, which opens them and puts them away", async () => {
  const user = userEvent.setup();
  const items = [1, 2, 3, 4, 5].map((n) => message({ title: `Mail ${n}`, sender: "Robin Sample", unread: false, snapshot: `m-${n}` }));
  open({ "GET today/arrived": () => ({ items, left_out: 0, set_aside: 0 }) });
  const card = await cameIn();
  expect(await within(card).findByText("Mail 1")).toBeInTheDocument();
  expect(card.querySelectorAll("[data-message]")).toHaveLength(3);
  const more = within(card).getByRole("button", { name: "See all 5" });
  await user.click(more);
  expect(card.querySelectorAll("[data-message]")).toHaveLength(5);
  await user.click(within(card).getByRole("button", { name: "Show fewer" }));
  expect(card.querySelectorAll("[data-message]")).toHaveLength(3);
});

// ---- the rows each card holds (ui.today.rail_rows) ----------------------------------------------------------------------

/** Opens the rail with the setting the app holds for the number of rows (the runtime configuration it started with). */
function openWithRows(rows: number, extra: Routes) {
  fakeApi(routes(extra));
  const { client } = renderApp(<TodayRail onView={vi.fn()} />);
  client.setQueryData(["runtime-config"], rcFixture({ rail_rows: rows }));
}

test("ui.today.rail_rows sets how many meetings the Schedule card holds beside the next one", async () => {
  const meetings = [13, 14, 15, 16, 17, 18].map((hour) => event({ title: `Meeting at ${hour}`, start: at(TODAY, hour), end: at(TODAY, hour, 30), snapshot: `s-${hour}` }));
  openWithRows(5, { "GET today/agenda": () => meetings });
  await waitFor(async () => expect(await entries()).toHaveLength(6));
  expect(within(await column("Schedule")).queryByRole("button", { name: /^Show / })).toBeNull();
});

test("a smaller ui.today.rail_rows holds fewer rows in each card and says how many more there are", async () => {
  const user = userEvent.setup();
  const meetings = [13, 14, 15, 16, 17].map((hour) => event({ title: `Meeting at ${hour}`, start: at(TODAY, hour), end: at(TODAY, hour, 30), snapshot: `s-${hour}` }));
  const items = [1, 2, 3, 4, 5].map((n) => message({ title: `Mail ${n}`, sender: "Robin Sample", unread: false, snapshot: `m-${n}` }));
  openWithRows(1, { "GET today/agenda": () => meetings, "GET today/arrived": () => ({ items, left_out: 0, set_aside: 0 }) });
  const schedule = await column("Schedule");
  expect(await within(schedule).findByText("Meeting at 13")).toBeInTheDocument();
  await waitFor(() => expect(schedule.querySelectorAll("[data-agenda]")).toHaveLength(2));
  expect(within(schedule).getByRole("button", { name: "Show 3 more" })).toBeInTheDocument();
  const came = await cameIn();
  expect(await within(came).findByText("Mail 1")).toBeInTheDocument();
  expect(came.querySelectorAll("[data-message]")).toHaveLength(1);
  await user.click(within(came).getByRole("button", { name: "See all 5" }));
  expect(came.querySelectorAll("[data-message]")).toHaveLength(5);
});

test("no button in the rail is filled", async () => {
  open({ "GET watch": () => [calendar("teal")] });
  await within(await cameIn()).findByText("1 message today");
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

test("the Schedule is the rail's first card, so the day is on the first screen (S-1330)", async () => {
  open();
  await column("Came in");
  const cards = within(screen.getByRole("group", { name: "Schedule and mail" })).getAllByRole("region");
  expect(cards[0]).toBe(await column("Schedule"));
  expect(cards.length).toBeGreaterThan(1);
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
  });

  test("is over after the length the calendar page uses, from the same setting", async () => {
    open(lasting(20));
    const col = await column("Schedule");
    expect(await within(col).findByText("Nothing more today.")).toBeInTheDocument();
    expect(within(col).queryByText("Open workshop")).toBeNull();
  });

  test("the entry added from Today lasts that length too", async () => {
    const { calls } = open({ ...lasting(20), "POST calendar/meetings": () => ({ changeset: "CS-1", record: "MTG-1", merged: false }) });
    const col = await column("Schedule");
    await within(col).findByText("Nothing more today.");
    await userEvent.click(within(col).getByRole("button", { name: /Add/ }));
    const drawer = await screen.findByRole("dialog");
    await userEvent.type(within(drawer).getByLabelText("What"), "Call the printer{enter}");
    await waitFor(() => expect(calls.find((c) => c.route === "POST calendar/meetings")?.body).toMatchObject({ time: "13:00", until: "13:20" }));
  });
});
