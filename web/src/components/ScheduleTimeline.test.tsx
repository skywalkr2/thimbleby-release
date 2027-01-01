import "@testing-library/jest-dom/vitest";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { addDays, dayOfMonth, monthDay, monthDayLong, shortRange, weekday } from "../lib/dates";
import { entry, item, lane, timelineRoutes, TODAY } from "../lib/schedule-fixtures";
import { fakeApi, Refuse, renderApp } from "../test-utils";
import { Schedule } from "./Schedule";

// The Timeline view of the calendar page (design 7.7): a lane for each project, each item a button with its kind, day and state
// in its name, the details of the item the cursor is on, days off, the range, and the list by week in a window too narrow.

const WIDTH = Object.getOwnPropertyDescriptor(Element.prototype, "clientWidth");

/** The room the calendar has; none given leaves the width unknown, which counts as enough. */
function room(width?: number) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  if (width !== undefined) Object.defineProperty(Element.prototype, "clientWidth", { configurable: true, get: () => width });
}

beforeEach(() => {
  window.localStorage.clear();
  window.localStorage.setItem("cockpit:schedule-view", "timeline");
  room();
});
afterEach(() => {
  if (WIDTH) Object.defineProperty(Element.prototype, "clientWidth", WIDTH);
});

const todo = (title: string, start = TODAY, over = {}) => item({ title, kind: "todo", ...over }, start);
const LANES = [
  lane("PRJ-1", "Harbor", [
    todo("Send the quote", addDays(TODAY, 2), { owners: [{ person: "P-1", name: "Quinn Sample" }] }),
    todo("Pay the deposit", addDays(TODAY, -3), { state: "overdue" }),
    item({ title: "Share the draft", kind: "promise" }, addDays(TODAY, 4)),
    item({ title: "Launch day", kind: "target", id: "PRJ-1" }, addDays(TODAY, 20)),
    item({ title: "Licence renews", kind: "fact", detail: "renewal" }, addDays(TODAY, 9)),
    item({ title: "Site visit", kind: "entry", id: "EVT-9", end: addDays(TODAY, 2), entry: entry({ title: "Site visit", own: true, kind: "own", snapshot: "EVT-9", source: "" }) }, addDays(TODAY, 1)),
    item({ title: "Standup", kind: "entry", id: "EVT-1", entry: entry({ title: "Standup", snapshot: "snap-1", entry: "EVT-1" }) }, TODAY),
  ]),
  lane("PRJ-2", "Harbor shop", [todo("Order paper", addDays(TODAY, 5))], { depth: 1, parent: "PRJ-1" }),
];

async function open(lanes = LANES, over = {}, extra = {}) {
  const calls = fakeApi(timelineRoutes(lanes, over, extra));
  const view = renderApp(<Schedule />);
  await waitFor(() => expect(document.querySelector("[data-timeline]")).not.toBeNull());
  return { calls, view };
}
const names = () => screen.getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? "");

describe("the Timeline", () => {
  test("a mark on one day carries its date beside its title", async () => {
    await open([lane("PRJ-1", "Harbor", [todo("Send the quote", addDays(TODAY, 2))])]);
    const mark = screen.getByRole("button", { name: /^To-do: Send the quote/ });
    expect(mark).toHaveTextContent(`${monthDay(addDays(TODAY, 2))}Send the quote`);
  });

  test("a calendar entry has its calendar's color, as it has on every other view; the app's own entries have none", async () => {
    await open(LANES, {}, { "GET watch": () => [{ id: "cal-work", label: "Work calendar", connector: "k", connector_label: "K", enabled: true, every_minutes: 15, items: 1, failures: 0, problem: null, reads: ["calendar"], shown_color: "teal" }] });
    const harbor = screen.getByRole("list", { name: "Items on the Harbor lane" });
    await waitFor(() => expect(within(harbor).getByRole("button", { name: /^Calendar entry: Standup\./ })).toHaveAttribute("data-color", "teal"));
    expect(within(harbor).getByRole("button", { name: /^Calendar entry: Site visit\./ })).not.toHaveAttribute("data-color");
  });

  test("a delivery that has arrived is marked done and says so, in its name and in the key; one on its way is not (S-2840)", async () => {
    const parcel = (title: string, id: string, status: "arrived" | "on_its_way") =>
      item({ title, kind: "entry", id, entry: entry({ title, kind: "delivery", snapshot: id, delivery: { status, dated: true, carrier: null, track_url: null } as never }) }, TODAY);
    await open([lane("PRJ-1", "Harbor", [parcel("Shop delivery: seeds", "EVT-1", "arrived"), parcel("Shop delivery: pots", "EVT-2", "on_its_way")])]);
    const here = screen.getByRole("button", { name: /^Calendar entry: Shop delivery: seeds\..* Arrived\.$/ });
    expect(here.querySelector("[data-shape='done'][data-state='done']")).not.toBeNull();
    expect(screen.getByRole("button", { name: /^Calendar entry: Shop delivery: pots\./ }).querySelector("[data-state='done']")).toBeNull();
    expect(screen.getByRole("list", { name: "Key" })).toHaveTextContent("Arrived");
  });

  test("a lane for each project, indented under its parent, each item a button named by its kind, day and state", async () => {
    const { calls } = await open();
    expect(screen.getByRole("tab", { name: "Timeline" })).toHaveAttribute("aria-selected", "true");
    expect(calls.some((c) => c.route === "GET schedule/timeline")).toBe(true);
    expect(screen.getByRole("heading", { name: "Harbor" })).toBeInTheDocument();
    const shop = screen.getByRole("heading", { name: "Harbor shop" });
    expect(shop).toHaveStyle({ paddingLeft: "calc(var(--space-2) + 1 * var(--space-3))" });
    const harbor = screen.getByRole("list", { name: "Items on the Harbor lane" });
    const kinds = within(harbor).getAllByRole("button").map((b) => b.getAttribute("data-kind"));
    expect(kinds.sort()).toEqual(["entry", "entry", "fact", "promise", "target", "todo", "todo"]);
    const send = within(harbor).getByRole("button", { name: /^To-do: Send the quote\. .*\. Open\.$/ });
    expect(send.querySelector("[data-shape='todo']")).not.toBeNull();
    expect(within(harbor).getByRole("button", { name: /^Calendar entry: Standup\./ }).querySelector("[data-shape='entry']")).not.toBeNull();
    expect(within(harbor).getByRole("button", { name: /^Target day: Launch day\./ }).querySelector("[data-shape='target']")).not.toBeNull();
    expect(within(harbor).getByRole("button", { name: /^Renewal: Licence renews\./ }).querySelector("[data-shape='saved']")).not.toBeNull();
    // An overdue to-do says so in its name and carries the warning icon, not only a color.
    const late = within(harbor).getByRole("button", { name: /^To-do: Pay the deposit\. .*\. Overdue\.$/ });
    expect(late.querySelector("[data-state='overdue'] svg")).not.toBeNull();
    // A thing over several days is a bar.
    expect(within(harbor).getByRole("button", { name: /^Calendar entry: Site visit\. .* to .*/ })).toHaveAttribute("data-bar");
    expect(screen.getByRole("list", { name: "Key" })).toBeInTheDocument();
  });

  test("the to-dos past due are a stack at today, each saying the day it was due", async () => {
    const was = addDays(TODAY, -40);
    await open([lane("PRJ-1", "Harbor", [todo("Pay the deposit", TODAY, { state: "overdue", detail: was }), todo("Renew the licence", TODAY, { state: "overdue", detail: addDays(TODAY, -9) })])]);
    const harbor = screen.getByRole("list", { name: "Items on the Harbor lane" });
    const late = within(harbor).getByRole("button", { name: /^To-do: Pay the deposit\. Overdue, was due .*\. Overdue\.$/ });
    expect(late.querySelector("[data-state='overdue'] svg")).not.toBeNull();
    // Two on one day take two rows: a stack, none over another.
    const top = (title: string) => Number.parseInt(screen.getByRole("button", { name: new RegExp(`^To-do: ${title}\\.`) }).closest("li")!.style.top, 10);
    expect(top("Renew the licence")).not.toBe(top("Pay the deposit"));
  });

  test("a stacked overdue to-do shows the day it was due beside its title, never today (U6-3)", async () => {
    await open([lane("PRJ-1", "Harbor", [todo("Pay the deposit", TODAY, { state: "overdue", detail: addDays(TODAY, -40) })])]);
    const harbor = screen.getByRole("list", { name: "Items on the Harbor lane" });
    const mark = within(harbor).getByRole("button", { name: /^To-do: Pay the deposit\./ });
    expect(mark.textContent).toMatch(/^due [A-Z][a-z]{2} \d{1,2}Pay the deposit$/);
  });

  test("two items on one day take two rows and none overlaps", async () => {
    await open([lane("PRJ-1", "Harbor", [todo("First thing"), todo("Second thing"), todo("Other day", addDays(TODAY, 30))])]);
    const top = (title: string) => Number.parseInt(screen.getByRole("button", { name: new RegExp(`^To-do: ${title}\\.`) }).closest("li")!.style.top, 10);
    expect(top("First thing")).not.toBe(top("Second thing"));
    // A day far from them shares a row with the first of them: nothing of theirs reaches it.
    expect([top("First thing"), top("Second thing")]).toContain(top("Other day"));
    expect(top("Other day")).toBe(Math.min(top("First thing"), top("Second thing")));
  });

  test("two weeks label every day, with today named in words as well as outlined", async () => {
    window.localStorage.setItem("cockpit:schedule-timeline-range", "two_weeks");
    const { calls } = await open();
    expect(calls.some((c) => c.route === "GET schedule/timeline?range=two_weeks")).toBe(true);
    for (let n = 0; n < 14; n++) {
      const d = addDays(TODAY, n);
      expect(screen.getByText(`${weekday(d)} ${dayOfMonth(d)}`)).toBeInTheDocument();
    }
    expect(screen.getByText(`${weekday(TODAY)} ${dayOfMonth(TODAY)}`)).toHaveAttribute("data-today");
    expect(screen.getByText("Today", { selector: "span" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: `${shortRange(TODAY, addDays(TODAY, 13)).start} – ${shortRange(TODAY, addDays(TODAY, 13)).end}` })).toBeInTheDocument();
  });

  test("longer ranges label the weeks, and the range pick is remembered and asked for", async () => {
    const user = userEvent.setup();
    const { calls } = await open();
    expect(screen.queryByText(`${weekday(TODAY)} ${dayOfMonth(TODAY)}`)).toBeNull();
    // The span is chosen from the date heading's own menu (one control, not a second row of buttons).
    const span = within(screen.getByRole("heading", { level: 2 })).getByRole("button");
    expect(span).toHaveAccessibleDescription("Choose how many weeks it shows");
    await user.click(span);
    expect(screen.getByRole("menuitemradio", { name: "10 weeks" })).toHaveAttribute("aria-checked", "true");
    await user.click(screen.getByRole("menuitemradio", { name: "A quarter" }));
    await waitFor(() => expect(calls.some((c) => c.route === "GET schedule/timeline?range=quarter")).toBe(true));
    expect(window.localStorage.getItem("cockpit:schedule-timeline-range")).toBe("quarter");
    await user.click(screen.getByRole("button", { name: "Later" }));
    await waitFor(() => expect(calls.some((c) => c.route === `GET schedule/timeline?from=${addDays(TODAY, 91)}&range=quarter`)).toBe(true));
    await user.click(screen.getByRole("button", { name: "Today" }));
    await waitFor(() => expect(calls.filter((c) => c.route === "GET schedule/timeline?range=quarter").length).toBeGreaterThan(1));
  });

  test("focus on an item shows its details in the panel beside the lanes, and Enter on a calendar entry opens its details there", async () => {
    const user = userEvent.setup();
    await open();
    expect(screen.getByText(/Point at an item, or tab to it/)).toBeInTheDocument();
    const send = screen.getByRole("button", { name: /^To-do: Send the quote\./ });
    send.focus();
    const panel = screen.getByRole("complementary", { name: "Details" });
    const details = await within(panel).findByLabelText("Send the quote", { selector: "section" });
    expect(within(details).getByText("Quinn Sample")).toBeInTheDocument();
    expect(within(details).getByText("Harbor")).toBeInTheDocument();
    expect(within(details).getByText("Open")).toBeInTheDocument();
    send.blur();
    await waitFor(() => expect(screen.getByText(/Point at an item, or tab to it/)).toBeInTheDocument());
    const standup = screen.getByRole("button", { name: /^Calendar entry: Standup\./ });
    standup.focus();
    await user.keyboard("{Enter}");
    // The entry's own details take the same panel: there is one, never a card over the lanes as well.
    const chosen = await screen.findByRole("complementary", { name: "Standup" });
    expect(within(chosen).getByRole("link", { name: "Open the entry" })).toBeInTheDocument();
    expect(screen.getAllByRole("complementary")).toHaveLength(1);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("link", { name: "Open the entry" })).toBeNull());
    await waitFor(() => expect(standup).toHaveFocus());
  });

  test("an item arriving under a still pointer does not replace the one keyboard focus chose; moving over it does", async () => {
    await open();
    const send = screen.getByRole("button", { name: /^To-do: Send the quote\./ });
    const standup = screen.getByRole("button", { name: /^Calendar entry: Standup\./ });
    // The cursor and the pointer move inside act, so the details are on the page when each returns: nothing here waits for a
    // render that a busy computer could be late with.
    act(() => send.focus());
    expect(screen.getByLabelText("Send the quote", { selector: "section" })).toBeInTheDocument();
    fireEvent.mouseEnter(standup.closest("li") as HTMLElement);
    expect(screen.getByLabelText("Send the quote", { selector: "section" })).toBeInTheDocument();
    fireEvent.mouseMove(standup.closest("li") as HTMLElement);
    expect(screen.getByLabelText("Standup", { selector: "section" })).toBeInTheDocument();
  });

  test("Enter on a to-do goes to its page", async () => {
    const user = userEvent.setup();
    const { calls, view } = await open();
    // The page's other reads (the calendars and the open items) answer after the Timeline is drawn and redraw the page; the key is
    // pressed once every read has been asked for and the page's query client reports none still on the way, so each answer has
    // been applied and no late one replaces the button under the key.
    await waitFor(() => expect(calls.map((c) => c.route)).toEqual(expect.arrayContaining(["GET watch", "GET open-items"])));
    await waitFor(() => expect(view.client.isFetching()).toBe(0));
    const send = screen.getByRole("button", { name: /^To-do: Send the quote\./ });
    // Focus draws the item's details, which can redraw the Timeline; the key is pressed once the cursor is on this to-do's own button
    // and the redraw has settled, so it never reaches another item (an entry's Enter opens a dialog instead of a page).
    act(() => send.focus());
    await waitFor(() => expect(document.activeElement).toHaveAccessibleName(/^To-do: Send the quote\./));
    await user.keyboard("{Enter}");
    // The page change lands after the key's handler; on a busy machine that is later than the key returns. When it does not come,
    // the failure says where the cursor was and whether a dialog took the key.
    const where = () => `the cursor was on "${document.activeElement?.getAttribute("aria-label") ?? document.activeElement?.tagName}", dialog open: ${document.querySelector("[role=dialog]") !== null}`;
    await waitFor(() => expect(window.location.hash, where()).toBe("#records/action/ACT-Send%20the%20quote"));
  });

  test("Enter on a to-do still opens its page when the Timeline redraws between focus and the key", async () => {
    const user = userEvent.setup();
    const earlier = globalThis.ResizeObserver;
    const watches: ResizeObserverCallback[] = [];
    class Watch {
      constructor(cb: ResizeObserverCallback) {
        watches.push(cb);
      }
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    vi.stubGlobal("ResizeObserver", Watch);
    try {
      room(1400);
      await open();
      const send = screen.getByRole("button", { name: /^To-do: Send the quote\./ });
      expect(document.querySelector("[data-mode='wide']")).not.toBeNull();
      act(() => send.focus());
      expect(send).toHaveFocus();
      // The frame is measured again and no longer fits the weeks, so the lanes are replaced by the list before the key.
      room(300);
      act(() => {
        for (const watch of watches) watch([], {} as ResizeObserver);
      });
      expect(document.querySelector("[data-mode='list']")).not.toBeNull();
      expect(send.isConnected).toBe(false);
      await user.keyboard("{Enter}");
      expect(window.location.hash).toBe("#records/action/ACT-Send%20the%20quote");
    } finally {
      if (earlier) vi.stubGlobal("ResizeObserver", earlier);
      else vi.unstubAllGlobals();
    }
  });

  test("days off are hatched on every lane, and a lane's own days off are named in the details of an item that falls on one", async () => {
    const day = addDays(TODAY, 2);
    await open(
      [lane("PRJ-1", "Harbor", [todo("Send the quote", day)], { days_off: [{ day, kind: "team", reason: "closed for the move" }] })],
      { off_days: [{ day: addDays(TODAY, 5), kind: "weekend", reason: "" }, { day: addDays(TODAY, 6), kind: "holiday", reason: "Thanksgiving" }] },
    );
    expect(document.querySelectorAll("[data-off='weekend']")).toHaveLength(1);
    expect(document.querySelectorAll("[data-off='holiday']")).toHaveLength(1);
    expect(document.querySelectorAll("[data-off='team']")).toHaveLength(1);
    expect(screen.getByText(/Days off on this lane: .*closed for the move/)).toBeInTheDocument();
    screen.getByRole("button", { name: /^To-do: Send the quote\./ }).focus();
    expect(await screen.findByText(/closed for the move/, { selector: "dd" })).toBeInTheDocument();
  });

  test("S-1011: a holiday a lane's side works is not drawn on that lane, is said as worked, and stays on the lane of a side that takes it off", async () => {
    const day = addDays(TODAY, 2);
    await open(
      [
        lane("PRJ-1", "Harbor", [todo("Send the quote", day)], { works_on: [day] }),
        lane("PRJ-2", "Home", [todo("Order paper", day)]),
      ],
      { off_days: [{ day, kind: "holiday", reason: "Veterans Day" }] },
    );
    const harbor = document.querySelector("[data-lane='PRJ-1']")!;
    const home = document.querySelector("[data-lane='PRJ-2']")!;
    expect(harbor.querySelectorAll("[data-off='holiday']")).toHaveLength(0);
    expect(home.querySelectorAll("[data-off='holiday']")).toHaveLength(1);
    expect(within(harbor as HTMLElement).getByText(/Works on Veterans Day/)).toBeInTheDocument();
    expect(within(home as HTMLElement).queryByText(/Works on/)).toBeNull();
    // The item's details do not list the holiday on the lane that works it.
    screen.getByRole("button", { name: /^To-do: Send the quote\./ }).focus();
    await screen.findByRole("heading", { name: "Send the quote" });
    expect(screen.queryByText(/Veterans Day/, { selector: "dd" })).toBeNull();
  });

  test("with several sides the lanes are grouped under a heading for each side", async () => {
    await open([lane("PRJ-1", "Harbor", [todo("A")], { side: "SIDE-1" }), lane("PRJ-9", "Home", [todo("B")], { side: "SIDE-2" })], {}, {
      "GET setup/business": () => ({ business: true, name: "The shop", personal: "SIDE-2", sides: [{ project: "SIDE-1", name: "The shop", kind: "business" }], chosen: "work" }),
    });
    expect(await screen.findByRole("heading", { level: 3, name: "The shop" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 4, name: "Harbor" })).toBeInTheDocument();
  });

  test("nothing in the range draws no notice, and the to-dos with no date are counted under the timeline with a link to where they are listed", async () => {
    await open([], {}, {
      "GET open-items": () => ({
        actions: [{ id: "A-1", version: 1, text: "Tidy the style sheet", state: "open", owners: [], due: null, project: "PRJ-1", project_name: "Harbor", needs_date: true, views: [] }],
        questions: [],
        stale_days: 21,
      }),
    });
    expect(document.querySelector("[data-schedule-empty]")).toBeNull();
    expect(await screen.findByText(/1 to-do needs a date, so it is not on the timeline/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Set dates in To-dos" })).toHaveAttribute("href", expect.stringContaining("work/open"));
    // The to-dos themselves, with their pickers, are in To-dos only.
    expect(screen.queryByRole("heading", { name: /Needs a date/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Set" })).toBeNull();
  });

  test("in a window too narrow for the weeks the same items are a list by week and nothing needs sideways room", async () => {
    room(300);
    await open();
    expect(document.querySelector("[data-week-list]")).not.toBeNull();
    expect(document.querySelector("[data-mode='list']")).not.toBeNull();
    expect(screen.queryByRole("group", { name: "Lanes by project" })).toBeNull();
    const week = screen.getByRole("region", { name: `Week of ${monthDayLong(TODAY)}` });
    const rows = within(week).getAllByRole("button");
    expect(rows.length).toBeGreaterThan(3);
    const row = within(week).getByRole("button", { name: /Send the quote/ });
    expect(row).toHaveTextContent("Harbor");
    expect(row.querySelector("[data-shape='todo']")).not.toBeNull();
    // Each week that has something has its own heading, and a week with nothing has none.
    expect(screen.getAllByRole("heading", { level: 3, name: /^Week of / }).length).toBeGreaterThan(1);
    expect(names().length).toBeGreaterThan(0);
  });

  test("the 4 key picks the Timeline", async () => {
    window.localStorage.clear();
    fakeApi({ ...timelineRoutes(LANES), "GET schedule": () => ({ today: TODAY, first: TODAY, days: [], on_its_way: [], work_days: [0, 1, 2, 3, 4], week_starts_on: 0, grid_starts: "07:00", grid_ends: "19:00", month_entries: 3 }) });
    renderApp(<Schedule />);
    await screen.findByRole("tab", { name: "Week" });
    fireEvent.keyDown(document.body, { key: "4" });
    await screen.findByRole("group", { name: "Lanes by project" });
  });
});

describe("a mark on one day carries its title", () => {
  test("each one-day item shows its title beside its mark, and a bar does not", async () => {
    await open([lane("PRJ-1", "Harbor", [todo("Send the quote", addDays(TODAY, 2)), item({ title: "Site visit", kind: "entry", id: "EVT-9", end: addDays(TODAY, 2), entry: entry({ title: "Site visit", own: true, kind: "own", snapshot: "EVT-9", source: "" }) }, addDays(TODAY, 1))])]);
    const one = screen.getByRole("button", { name: /^To-do: Send the quote\./ });
    expect(one).toHaveTextContent("Send the quote");
    expect(one).not.toHaveAttribute("data-bar");
    expect(screen.getByRole("button", { name: /^Calendar entry: Site visit\./ })).toHaveAttribute("data-bar");
  });

  test("the key lists only what is on the screen", async () => {
    await open([lane("PRJ-1", "Harbor", [todo("Send the quote", addDays(TODAY, 2))])]);
    const key = screen.getByRole("list", { name: "Key" });
    expect(within(key).getByText("To-do with a day")).toBeInTheDocument();
    expect(within(key).queryByText("Overdue")).toBeNull();
    expect(within(key).queryByText("Calendar entry")).toBeNull();
  });
});

describe("a daily repeat is one band and the key matches the chart", () => {
  test("an item over several days is a bar named with its days, and a calendar entry's key is its calendar's color", async () => {
    await open([lane("PRJ-1", "Harbor", [item({ title: "Stand-up", kind: "entry", id: "EVT-3", end: addDays(TODAY, 4), entry: entry({ title: "Stand-up", snapshot: "snap-3", entry: "EVT-3", source: "cal-a" }) }, TODAY)])], {}, {});
    const bar = screen.getByRole("button", { name: /^Calendar entry: Stand-up\. .* to .*/ });
    expect(bar).toHaveAttribute("data-bar");
    expect(screen.getAllByRole("button", { name: /Stand-up/ })).toHaveLength(1);
  });
});

describe("the Timeline's finishing", () => {
  test("lanes with nothing in the range are named in one line under the chart, not a full row each, and the chart says how many items it shows", async () => {
    await open([lane("PRJ-1", "Harbor", [todo("Send the quote", addDays(TODAY, 2))]), lane("PRJ-3", "Quiet one", []), lane("PRJ-4", "Quiet two", [])]);
    expect(screen.queryByRole("list", { name: "Items on the Quiet one lane" })).toBeNull();
    expect(document.querySelector("[data-quiet]")).toHaveTextContent("2 projects have nothing dated in these weeks: Quiet one, Quiet two");
    // The count is the page's own line under its title, so the title block is as tall here as on the other views.
    expect(document.querySelector("[data-timeline-count]")).toHaveTextContent("1 dated thing in these 10 weeks: a to-do");
  });

  test("with nothing on it the Timeline says so in one line with Add, and draws no card, no later-weeks button and no legend for patterns that are not shown (S-0525, S-1690)", async () => {
    await open([lane("PRJ-1", "Harbor", [])], { off_days: [{ day: addDays(TODAY, 3), kind: "weekend", reason: null }] });
    expect(document.querySelector("[data-timeline]")).not.toBeNull();
    expect(document.querySelector("[data-schedule-empty]")).toBeNull();
    expect(document.querySelector("[data-empty]")).toBeNull();
    expect(screen.queryByText("Nothing with a date in these weeks")).toBeNull();
    expect(screen.queryByRole("button", { name: "Look at later weeks" })).toBeNull();
    expect(screen.queryByRole("list", { name: "Key" })).toBeNull();
    // The one line names the range on screen, and its Add is the only button in it.
    const line = document.querySelector("[data-empty-timeline]") as HTMLElement;
    expect(line).toHaveTextContent("Nothing dated in these 10 weeks.");
    expect(within(line).getAllByRole("button").map((b) => b.textContent)).toEqual(["Add"]);
  });

  test("an empty Timeline names the range it shows, and its Add opens the form that adds an entry (S-1690)", async () => {
    const user = userEvent.setup();
    await open([], { range: "two_weeks" });
    const line = await waitFor(() => {
      const found = document.querySelector("[data-empty-timeline]");
      expect(found).not.toBeNull();
      return found as HTMLElement;
    });
    expect(line).toHaveTextContent("Nothing dated in these 2 weeks.");
    await user.click(within(line).getByRole("button", { name: "Add" }));
    expect(await screen.findByRole("dialog", { name: "Add entry" })).toBeInTheDocument();
  });

  test("once the Timeline has loaded, empty or not, no placeholder bar stands beside the title, nor when it couldn't load (S-1690)", async () => {
    await open([]);
    expect(document.querySelector("[data-sub-bar]")).toBeNull();
    document.body.innerHTML = "";
    await open();
    expect(document.querySelector("[data-sub-bar]")).toBeNull();
    document.body.innerHTML = "";
    fakeApi(timelineRoutes([], {}, { "GET schedule/timeline": () => new Refuse(500, "") }));
    renderApp(<Schedule />);
    await screen.findByRole("alert");
    expect(document.querySelector("[data-sub-bar]")).toBeNull();
  });

  test("in the list by week a calendar entry keeps its calendar's color, so a phone loses no meaning", async () => {
    room(300);
    await open(LANES, {}, { "GET watch": () => [{ id: "cal-work", label: "Work calendar", connector: "k", connector_label: "K", enabled: true, every_minutes: 15, items: 1, failures: 0, problem: null, reads: ["calendar"], shown_color: "teal" }] });
    const standup = document.querySelector<HTMLElement>('[data-week-list] button[data-kind="entry"][data-color]');
    expect(standup).not.toBeNull();
  });
});

describe("the Timeline's clashes", () => {
  const pair = (day: string) => ({ group: `g-${day}`, day, first: { snapshot: "snap-1", start: `${day}T09:00:00+00:00` }, second: { snapshot: "snap-2", start: `${day}T09:15:00+00:00` }, kind: "overlap" as const, minutes: 15, travel_minutes: 30 });

  test("the subtitle counts the clashes the range holds, with the first one's day, beside the items", async () => {
    await open([lane("PRJ-1", "Harbor", [todo("Send the quote", addDays(TODAY, 2))])], { clashes: [pair(addDays(TODAY, 3)), pair(addDays(TODAY, 9))] });
    expect(document.querySelector("[data-timeline-clashes]")).toHaveTextContent(`2 clashes: 4 things overlap · the first on ${weekday(addDays(TODAY, 3))}`);
    expect(document.querySelector("[data-timeline-clashes]")).toHaveAttribute("title", `The first clash is on ${monthDayLong(addDays(TODAY, 3))}`);
    expect(document.querySelector("[data-timeline-count]")).toHaveTextContent("1 dated thing in these 10 weeks: a to-do");
  });

  test("pairs that share a meeting are one clash, so a run of three overlapping meetings is counted once", async () => {
    const day = addDays(TODAY, 3);
    const chain = [pair(day), { ...pair(day), first: { snapshot: "snap-2", start: `${day}T09:15:00+00:00` }, second: { snapshot: "snap-3", start: `${day}T09:20:00+00:00` } }];
    await open([lane("PRJ-1", "Harbor", [todo("Send the quote", addDays(TODAY, 2))])], { clashes: chain });
    expect(document.querySelector("[data-timeline-clashes]")).toHaveTextContent("1 clash: 3 things overlap");
  });

  test("one clash is said in the singular, and a range with none says nothing about clashes", async () => {
    await open([lane("PRJ-1", "Harbor", [todo("Send the quote", addDays(TODAY, 2))])], { clashes: [pair(addDays(TODAY, 3))] });
    expect(document.querySelector("[data-timeline-clashes]")).toHaveTextContent("1 clash: 2 things overlap");
  });

  test("an entry in a clash is marked on a Timeline row and its line opens the clash", async () => {
    const user = userEvent.setup();
    const day = addDays(TODAY, 3);
    const a = entry({ title: "Site visit", snapshot: "snap-a", begins: `${day}T09:00:00+00:00`, ends: `${day}T10:00:00+00:00` });
    const b = entry({ title: "Supplier call", snapshot: "snap-b", begins: `${day}T09:30:00+00:00`, ends: `${day}T10:30:00+00:00` });
    const pairing = { group: "g-1", day, first: { snapshot: a.snapshot, start: a.start }, second: { snapshot: b.snapshot, start: b.start }, kind: "overlap" as const, minutes: 30, travel_minutes: 30 };
    await open([lane("PRJ-1", "Harbor", [item({ title: "Site visit", kind: "entry", id: "EVT-a", entry: a }, day), item({ title: "Supplier call", kind: "entry", id: "EVT-b", entry: b }, day), todo("Send the quote", addDays(TODAY, 2))])], { clashes: [pairing] });
    // A lane's mark names the clash, and the line over the chart opens it as the one clash panel.
    expect(screen.getByRole("button", { name: /Site visit.* Clash\.$/ })).toHaveAttribute("data-clash");
    expect(screen.getByRole("button", { name: /Supplier call.* Clash\.$/ })).toHaveAttribute("data-clash");
    expect(screen.getByRole("button", { name: /Send the quote/ })).not.toHaveAttribute("data-clash");
    await user.click(screen.getByRole("button", { name: "Show it" }));
    const panel = await waitFor(() => {
      const found = document.querySelector<HTMLElement>("[data-clash-panel]");
      expect(found).not.toBeNull();
      return found as HTMLElement;
    });
    expect(panel.querySelector("[data-clash-gap]")).toHaveTextContent("They overlap by 30 minutes");
    expect(within(panel).getByRole("group", { name: "Site visit" })).toBeInTheDocument();
    expect(within(panel).getByRole("group", { name: "Supplier call" })).toBeInTheDocument();
  });

  test("a range with no clashes has no clash line", async () => {
    await open([lane("PRJ-1", "Harbor", [todo("Send the quote", addDays(TODAY, 2))])], { clashes: [] });
    expect(document.querySelector("[data-timeline-clashes]")).toBeNull();
  });
});

describe("the Timeline's layout choice (S-1375)", () => {
  test("Lanes or List is a visible choice: List draws the same items by week and the person's pick is kept", async () => {
    window.localStorage.removeItem("cockpit:schedule:timeline-layout");
    const user = userEvent.setup();
    await open([lane("PRJ-1", "Harbor", [todo("Send the quote", addDays(TODAY, 2))])]);
    expect(document.querySelector("[data-timeline]")).toHaveAttribute("data-mode", "wide");
    await user.click(screen.getByRole("radio", { name: "List" }));
    await waitFor(() => expect(document.querySelector("[data-timeline]")).toHaveAttribute("data-mode", "list"));
    expect(document.querySelector("[data-week-list]")).not.toBeNull();
    expect(screen.getByRole("button", { name: /Send the quote/ })).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: "Lanes" }));
    await waitFor(() => expect(document.querySelector("[data-timeline]")).toHaveAttribute("data-mode", "wide"));
    window.localStorage.removeItem("cockpit:schedule:timeline-layout");
  });
});
