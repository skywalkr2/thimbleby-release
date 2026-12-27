import { PANE_QUERY } from "../lib/widths";
import "@testing-library/jest-dom/vitest";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { addDays, fullDay, monthYear } from "../lib/dates";
import { allDay, clash, entry, scheduleRoutes, TODAY, WEEK, type Content } from "../lib/schedule-fixtures";
import { fakeApi, pickSide as pickHeaderSide, renderApp, type Routes } from "../test-utils";
import { SideControl } from "../shell/SideControl";
import { Schedule } from "./Schedule";

// The calendar page (design 7.7): the four views, the keys, the arrows, overlapping entries, the details beside the calendar,
// the side filter, due dates and the fall back to Day in a narrow space.

const WIDTH = Object.getOwnPropertyDescriptor(Element.prototype, "clientWidth");

/** The window as these tests draw it: whether the pane fits beside the calendar, and how much room the calendar has. */
function room(over: { beside?: boolean; width?: number } = {}) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: !!over.beside && query === PANE_QUERY,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  if (over.width !== undefined) Object.defineProperty(Element.prototype, "clientWidth", { configurable: true, get: () => over.width });
}

// The hours a day shows reach the hour it is now, so every test here is at three in the afternoon, whenever it runs.
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(`${TODAY}T15:00:00`));
  window.localStorage.clear();
  room();
});
afterEach(() => {
  vi.useRealTimers();
  if (WIDTH) Object.defineProperty(Element.prototype, "clientWidth", WIDTH);
});

const requested = (calls: ReturnType<typeof fakeApi>) => calls.filter((c) => c.route.startsWith("GET schedule")).map((c) => c.route.replace("GET ", ""));
const lanes = () => Array.from(document.querySelectorAll("ul[data-day]")).map((el) => el.getAttribute("data-day"));
const cells = () => Array.from(document.querySelectorAll("section[data-day]")).map((el) => el.getAttribute("data-day"));
const radio = (name: string) => screen.getByRole("tab", { name });
/** Opens the Showing menu and picks a side in it (the sides and the calendars are one menu on the Schedule). */
/** The side is chosen in the header's Filter by side (drawn beside the screen here), never in the Schedule's own menu. */
const pickSide = (user: ReturnType<typeof userEvent.setup>, name: string) => pickHeaderSide(user, name);
const checked = () => screen.getAllByRole("tab").find((r) => r.getAttribute("aria-selected") === "true")?.textContent;

async function open(content: Content = WEEK, over: Partial<S["ScheduleView"]> = {}, extra: Routes = {}) {
  const calls = fakeApi(scheduleRoutes(content, over, extra));
  const view = renderApp(
    <>
      <SideControl />
      <Schedule />
    </>,
  );
  await screen.findByRole("heading", { level: 2, name: /–|2026/ });
  await waitFor(() => expect(document.querySelector("[data-grid], [data-month], [data-agenda]")).not.toBeNull());
  // The first page asked for is the computer's week; the server's today (the fixtures') follows. Waiting for its day
  // keeps the tests the same in any week the suite runs.
  await waitFor(() => expect(document.querySelector(`[data-day="${TODAY}"]`)).not.toBeNull());
  // The grid is also drawn for the computer's own week, before the server's today is known: the wait ends once the days asked for hold the fixtures' today.
  await waitFor(() => {
    const last = requested(calls).at(-1) ?? "";
    const from = /from=(\d{4}-\d{2}-\d{2})&days=(\d+)/.exec(last);
    expect(from !== null && from[1] <= TODAY && TODAY <= addDays(from[1], Number(from[2]) - 1)).toBe(true);
  });
  await waitFor(() => expect(document.querySelector(`[data-day="${TODAY}"]`)).not.toBeNull());
  return { calls, view };
}

describe("the views", () => {
  test("the calendar opens on the week with its working days: a lane for each, today named in words, and the range as the heading", async () => {
    const { calls } = await open();
    const first = "2026-10-26";
    expect(lanes()).toEqual([0, 1, 2, 3, 4].map((n) => addDays(first, n)));
    expect(checked()).toBe("Week");
    expect(screen.getByRole("heading", { level: 2, name: "Oct 26 – 30" })).toBeInTheDocument();
    // Today is a word in its heading and on its lane, not only a tint.
    expect(screen.getByRole("heading", { level: 3, name: /^Today · / })).toBeInTheDocument();
    expect(screen.getByRole("list", { name: /^Today · / })).toHaveAttribute("data-today");
    expect(requested(calls)).toContain(`schedule?from=${first}&days=7`);
  });

  test("when today is a day off the week holds all seven days and its Show weekends switch is on, so the switch matches the days shown (S-1135, S-1381)", async () => {
    // Monday is a day off here, so the week shows the whole week with today in it.
    await open(WEEK, { work_days: [1, 2, 3, 4, 5] });
    expect(lanes()).toHaveLength(7);
    expect(checked()).toBe("Week");
    expect(screen.getByRole("switch", { name: "Show weekends" })).toBeChecked();
  });

  test("the Show weekends switch adds Saturday and Sunday to the one Week tab and is remembered on this browser (S-1381)", async () => {
    const user = userEvent.setup();
    const { view } = await open();
    expect(lanes()).toHaveLength(5);
    expect(screen.getAllByRole("tab").map((r) => r.textContent)).toEqual(["Day", "Week", "Month", "Timeline"]);
    const toggle = screen.getByRole("switch", { name: "Show weekends" });
    expect(toggle).not.toBeChecked();
    await user.click(toggle);
    await waitFor(() => expect(lanes()).toHaveLength(7));
    expect(window.localStorage.getItem("cockpit:schedule-weekends")).toBe("1");
    view.unmount();
    await open();
    expect(lanes()).toHaveLength(7);
    expect(screen.getByRole("switch", { name: "Show weekends" })).toBeChecked();
    await user.click(screen.getByRole("switch", { name: "Show weekends" }));
    await waitFor(() => expect(lanes()).toHaveLength(5));
    expect(window.localStorage.getItem("cockpit:schedule-weekends")).toBe("0");
  });

  // The Saturday and Sunday of the fixtures' week, which Week leaves out until the person asks for them.
  const SATURDAY = addDays(TODAY, 5);
  const SUNDAY = addDays(TODAY, 6);
  const market = entry({ title: "Market", source: "cal-home" }, SATURDAY);
  const visit = allDay("Visit", SATURDAY, { days: [SATURDAY, SUNDAY] });
  const BUSY_WEEKEND: Content = (date) => (date === SATURDAY ? { timed: [market], all_day: [visit] } : date === SUNDAY ? { all_day: [visit] } : WEEK(date));
  const holds = () => document.querySelector("[data-weekend-holds]");

  test("a hidden weekend that holds something is said above the days, with how many, and one press shows it (S-2644)", async () => {
    const user = userEvent.setup();
    await open(BUSY_WEEKEND);
    expect(lanes()).toHaveLength(5);
    // An entry over both days is one entry.
    expect(holds()).toHaveTextContent("The weekend has 2 entries that aren't shown.");
    expect(holds()!.compareDocumentPosition(document.querySelector("ul[data-day]")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Show the weekend" }));
    await waitFor(() => expect(lanes()).toHaveLength(7));
    expect(screen.getByRole("button", { name: /Market/ })).toBeInTheDocument();
    expect(holds()).toBeNull();
    expect(screen.getByRole("switch", { name: "Show weekends" })).toBeChecked();
    expect(screen.getByRole("switch", { name: "Show weekends" })).toHaveFocus();
  });

  test("a weekend with nothing says nothing, and one whose entries are all of a hidden calendar says nothing either (S-2644)", async () => {
    const { view } = await open();
    expect(lanes()).toHaveLength(5);
    expect(holds()).toBeNull();
    view.unmount();
    window.localStorage.setItem("cockpit:schedule:hidden-calendars", JSON.stringify(["cal-home"]));
    await open((date) => (date === SATURDAY ? { timed: [market] } : WEEK(date)));
    expect(holds()).toBeNull();
  });

  test("a week with nothing on its working days still says what its weekend holds (S-2644)", async () => {
    await open((date) => (date === SUNDAY ? { timed: [entry({ title: "Lunch" }, SUNDAY)] } : {}));
    expect(holds()).toHaveTextContent("The weekend has 1 entry that isn't shown.");
  });

  test("without room for seven days the press opens the day that holds something (S-2644)", async () => {
    room({ width: 600 });
    const user = userEvent.setup();
    await open(BUSY_WEEKEND);
    await user.click(screen.getByRole("button", { name: `Open ${fullDay(SATURDAY)}` }));
    await waitFor(() => expect(lanes()).toEqual([SATURDAY]));
    expect(screen.getByRole("button", { name: /Market/ })).toBeInTheDocument();
  });

  test("a view saved as the old Work week opens as Week (S-1381)", async () => {
    window.localStorage.setItem("cockpit:schedule-view", "work_week");
    await open();
    expect(checked()).toBe("Week");
    expect(lanes()).toHaveLength(5);
  });

  test("the week's card never says nothing is dated while the days shown hold entries (S-1135)", async () => {
    await open(WEEK, {}, { "GET week-ahead": () => ({ first: TODAY, last: addDays(TODAY, 6), state: "empty", sentence: null, rows: [], read_again: true, days_off: [], working_days: 0 }) });
    await waitFor(() => expect(document.querySelector(`[data-day="${TODAY}"]`)).not.toBeNull());
    // The Schedule's card is one line drawn only when it has something to say: with nothing to say it is not there, so it cannot say nothing is dated.
    expect(document.querySelector("[data-week-ahead-line]")).toBeNull();
    expect(screen.queryByText("Nothing dated this week.")).toBeNull();
  });

  test("Day shows one day with its all-day strip on top and its timed entries in the lane", async () => {
    const user = userEvent.setup();
    await open();
    await user.click(radio("Day"));
    await waitFor(() => expect(lanes()).toEqual([TODAY]));
    expect(screen.getByRole("heading", { level: 2, name: fullDay(TODAY) })).toBeInTheDocument();
    const strip = screen.getByRole("list", { name: /^All day, Today/ });
    expect(within(strip).getByRole("button", { name: /Offsite/ })).toBeInTheDocument();
    expect(within(strip).getByRole("button", { name: /Due: Send the figures/ })).toBeInTheDocument();
    const lane = screen.getByRole("list", { name: /^Today$/ });
    expect(within(lane).getAllByRole("button").map((b) => /Standup|Dentist|Design review/.exec(b.textContent ?? "")?.[0])).toEqual(["Standup", "Dentist", "Design review"]);
    expect(within(lane).queryByRole("button", { name: /Offsite/ })).toBeNull();
  });

  test("Week with weekends shown holds all seven days, from the day the week starts on", async () => {
    const user = userEvent.setup();
    await open(WEEK, { week_starts_on: 6 });
    await user.click(screen.getByRole("switch", { name: "Show weekends" }));
    await waitFor(() => expect(lanes()).toEqual([0, 1, 2, 3, 4, 5, 6].map((n) => addDays("2026-10-25", n))));
  });

  test("Month shows six weeks, lists a few entries a day and opens the rest in place from 'N more entries' (S-1374)", async () => {
    const user = userEvent.setup();
    await open();
    await user.click(radio("Month"));
    await waitFor(() => expect(cells()).toHaveLength(42));
    expect(cells()[0]).toBe("2026-09-28");
    expect(screen.getByRole("heading", { level: 2, name: monthYear(TODAY) })).toBeInTheDocument();
    const today = document.querySelector(`section[data-day="${TODAY}"]`) as HTMLElement;
    expect(today).toHaveAttribute("data-today");
    expect(within(today).getByRole("button", { name: /Offsite/ })).toBeInTheDocument();
    // Five entries, three listed (the setting), the rest counted.
    expect(within(today).getAllByRole("listitem")).toHaveLength(4);
    expect(within(today).getByRole("button", { name: "2 more entries" })).toBeInTheDocument();
    expect(within(today).getByRole("button", { name: /^Open .*: 3 entries, 1 all day, 1 due$/ })).toBeInTheDocument();
    // "2 more entries" lists them in the same cell, with no change of view; the day's number is what opens Day.
    await user.click(within(today).getByRole("button", { name: "2 more entries" }));
    expect(within(today).getAllByRole("listitem")).toHaveLength(6);
    expect(checked()).toBe("Month");
    await user.click(within(today).getByRole("button", { name: "Show fewer" }));
    expect(within(today).getAllByRole("listitem")).toHaveLength(4);
    await user.click(within(today).getByRole("button", { name: /^Open .*: 3 entries, 1 all day, 1 due$/ }));
    await waitFor(() => expect(lanes()).toEqual([TODAY]));
    expect(checked()).toBe("Day");
  });

  test("Month writes a to-do's due date as its title alone, the whole title with Due on hover, and marks days off in words", async () => {
    const user = userEvent.setup();
    await open(WEEK, { off_days: [{ day: TODAY, kind: "holiday", reason: "Thanksgiving" }, { day: addDays(TODAY, 1), kind: "weekend", reason: "" }] });
    await user.click(radio("Month"));
    await waitFor(() => expect(cells()).toHaveLength(42));
    const today = document.querySelector(`section[data-day="${TODAY}"]`) as HTMLElement;
    const names = Array.from(today.querySelectorAll("[data-kind=due] [class*=name], [data-kind=due]")).map((el) => el.textContent ?? "");
    expect(names.some((n) => n.includes("Send the figures"))).toBe(true);
    expect(names.every((n) => !n.includes("Due:"))).toBe(true);
    // A day off says so in words (never colour alone), with its reason when it has one; the hatch is the stylesheet's.
    expect(today.querySelector("[data-day-off]")).toHaveTextContent("Day off · Thanksgiving");
    expect(today).toHaveAttribute("data-off");
    const next = document.querySelector(`section[data-day="${addDays(TODAY, 1)}"]`) as HTMLElement;
    expect(next.querySelector("[data-day-off]")).toHaveTextContent(/^Day off$/);
    expect(next.querySelector("[data-day-off]")).toHaveAttribute("title", "Day off");
    expect(within(today).getByRole("button", { name: /^Open .*Day off · Thanksgiving/ })).toBeInTheDocument();
    // The whole title, "Due:" included, is on hover and focus.
    await user.hover(today.querySelector("[data-kind=due]") as HTMLElement);
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Due: Send the figures");
  });

  test("a Month tile's long own all-day title is its whole accessible name and is on hover and focus (S-1135)", async () => {
    const user = userEvent.setup();
    const long = "Demo: Review project plan at Maple Cafe";
    await open((date) => (date === TODAY ? { all_day: [entry({ title: long, own: true, kind: "own", slot: "all_day", all_day: true, source: "", snapshot: "EVT-LONG", begins: undefined, start: TODAY })] } : {}));
    await user.click(radio("Month"));
    await waitFor(() => expect(cells()).toHaveLength(42));
    const tile = within(document.querySelector(`section[data-day="${TODAY}"]`) as HTMLElement).getByRole("button", { name: new RegExp(long) });
    await user.hover(tile);
    expect(await screen.findByRole("tooltip")).toHaveTextContent(long);
  });

  test("Month never shows a date written in a to-do's own words as year-month-day", async () => {
    const user = userEvent.setup();
    const later = addDays(TODAY, 3);
    const written = (date: string) =>
      date === TODAY ? { all_day: [entry({ title: `Send the headcount by ${TODAY}.`, kind: "due", action: "ACT-1", slot: "all_day", all_day: true, source: "", snapshot: "ACT-1" }), entry({ title: `Lend us the trailer on ${later}`, kind: "due", action: "ACT-2", slot: "all_day", all_day: true, source: "", snapshot: "ACT-2" })] } : {};
    await open(written);
    await user.click(radio("Month"));
    await waitFor(() => expect(cells()).toHaveLength(42));
    const today = document.querySelector(`section[data-day="${TODAY}"]`) as HTMLElement;
    await waitFor(() => expect(today).toHaveTextContent("Send the headcount"));
    expect(today.textContent ?? "").not.toMatch(/\b\d{4}-\d{2}-\d{2}\b/);
  });

  test("a day with nothing on it is the ordinary empty grid, with no notice over it (S-0525)", async () => {
    const user = userEvent.setup();
    await open(() => ({}));
    await user.click(radio("Day"));
    await waitFor(() => expect(checked()).toBe("Day"));
    await waitFor(() => expect(document.querySelector("[data-grid]")).not.toBeNull());
    expect(document.querySelector("[data-schedule-empty]")).toBeNull();
    expect(document.querySelector("[inert] [data-grid]")).toBeNull();
    expect(screen.queryByText(/^Nothing on this day/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Look at tomorrow" })).toBeNull();
  });

  test("the pick is remembered on this browser, and a browser that keeps nothing opens on the work week", async () => {
    const user = userEvent.setup();
    const { view } = await open();
    await user.click(radio("Month"));
    expect(window.localStorage.getItem("cockpit:schedule-view")).toBe("month");
    view.unmount();
    await open();
    expect(checked()).toBe("Month");
    window.localStorage.clear();
    const blocked = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    document.body.innerHTML = "";
    await open();
    expect(checked()).toBe("Week");
    blocked.mockRestore();
  });
});

describe("a new range on its way", () => {
  test("while the answer for a new range is on its way the screen shows its placeholder: no day is drawn bare, and none is said to be empty", async () => {
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => (release = resolve));
    let hold = false;
    const routes = scheduleRoutes(WEEK);
    const answer = routes["GET schedule"];
    routes["GET schedule"] = async (body, query) => {
      if (hold) await held;
      return answer(body, query);
    };
    fakeApi(routes);
    renderApp(<Schedule />);
    await screen.findByRole("heading", { level: 3, name: /^Today · / });
    await waitFor(() => expect(document.querySelector(`ul[data-day="${TODAY}"] [data-entry-key]`)).not.toBeNull());
    fireEvent.keyDown(document.body, { key: "1" });
    await waitFor(() => expect(checked()).toBe("Day"));
    await waitFor(() => expect(lanes()).toEqual([TODAY]));
    hold = true;
    fireEvent.click(screen.getByRole("button", { name: "Next day" }));
    await waitFor(() => expect(document.querySelector("[data-skeleton]")).not.toBeNull());
    expect(lanes()).toEqual([]);
    release();
    // The next day holds nothing in the fixtures: its ordinary empty grid replaces the skeleton, with no notice.
    await waitFor(() => expect(document.querySelector("[data-skeleton]")).toBeNull());
    expect(document.querySelector("[data-grid]")).not.toBeNull();
    expect(document.querySelector("[data-schedule-empty]")).toBeNull();
  });
});

describe("the keys and the arrows", () => {
  test("1 to 4 pick Day, Week, Month and the Timeline, but never while the cursor is in a field", async () => {
    fakeApi(scheduleRoutes());
    renderApp(
      <>
        <input aria-label="Typing here" />
        <Schedule />
      </>,
    );
    await screen.findByRole("heading", { level: 3, name: /^Today · / });
    fireEvent.keyDown(document.body, { key: "1" });
    await waitFor(() => expect(checked()).toBe("Day"));
    fireEvent.keyDown(document.body, { key: "3" });
    await waitFor(() => expect(checked()).toBe("Month"));
    fireEvent.keyDown(document.body, { key: "4" });
    await waitFor(() => expect(checked()).toBe("Timeline"));
    fireEvent.keyDown(document.body, { key: "2" });
    await waitFor(() => expect(checked()).toBe("Week"));
    fireEvent.keyDown(screen.getByLabelText("Typing here"), { key: "1" });
    fireEvent.keyDown(document.body, { key: "1", ctrlKey: true });
    expect(checked()).toBe("Week");
  });

  test("the view keys work with the cursor on the page's heading outside the calendar, where it lands when the screen opens", async () => {
    fakeApi(scheduleRoutes());
    renderApp(
      <>
        <h1 tabIndex={-1}>Page heading</h1>
        <Schedule />
      </>,
    );
    await screen.findByRole("heading", { level: 3, name: /^Today · / });
    const top = screen.getByRole("heading", { name: "Page heading" });
    top.focus();
    fireEvent.keyDown(top, { key: "3" });
    await waitFor(() => expect(checked()).toBe("Month"));
  });

  test("the arrows and the Today button move a day, a week or a month, by the view", async () => {
    const user = userEvent.setup();
    const { calls } = await open();
    await user.click(radio("Day"));
    await user.click(screen.getByRole("button", { name: "Next day" }));
    await waitFor(() => expect(requested(calls)).toContain(`schedule?from=${addDays(TODAY, 1)}&days=1`));
    expect(await screen.findByRole("heading", { level: 2, name: fullDay(addDays(TODAY, 1)) })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Today" }));
    expect(await screen.findByRole("heading", { level: 2, name: fullDay(TODAY) })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Previous day" }));
    await screen.findByRole("heading", { level: 2, name: fullDay(addDays(TODAY, -1)) });

    await user.click(radio("Week"));
    await user.click(screen.getByRole("button", { name: "Next week" }));
    await waitFor(() => expect(requested(calls)).toContain("schedule?from=2026-10-19&days=7"));
    await user.click(screen.getByRole("button", { name: "Today" }));
    await user.click(screen.getByRole("button", { name: "Next week" }));
    await waitFor(() => expect(requested(calls)).toContain("schedule?from=2026-11-02&days=7"));

    await user.click(radio("Month"));
    await user.click(screen.getByRole("button", { name: "Today" }));
    await user.click(screen.getByRole("button", { name: "Next month" }));
    expect(await screen.findByRole("heading", { level: 2, name: monthYear("2026-11-26") })).toBeInTheDocument();
    await waitFor(() => expect(requested(calls)).toContain("schedule?from=2026-10-26&days=42"));
    await user.click(screen.getByRole("button", { name: "Previous month" }));
    expect(await screen.findByRole("heading", { level: 2, name: monthYear(TODAY) })).toBeInTheDocument();
  });

  test("the left and right keys move by the view's unit, Shift moves a week in Day, and a field keeps its own arrows", async () => {
    const user = userEvent.setup();
    const { calls } = await open();
    fireEvent.keyDown(document.body, { key: "ArrowRight" });
    await waitFor(() => expect(requested(calls)).toContain("schedule?from=2026-11-02&days=7"));
    await user.click(radio("Day"));
    await user.click(screen.getByRole("button", { name: "Today" }));
    fireEvent.keyDown(document.body, { key: "ArrowLeft", shiftKey: true });
    await waitFor(() => expect(requested(calls)).toContain(`schedule?from=${addDays(TODAY, -7)}&days=1`));
    const before = requested(calls).length;
    fireEvent.keyDown(document.body, { key: "ArrowRight", ctrlKey: true });
    expect(requested(calls)).toHaveLength(before);
  });
});

describe("the grid", () => {
  // The hours drawn take in the hour now when today is in view, so the clock is the fixture's day at 3 PM: the lanes are measured on the same
  // grid whatever the time the tests run.
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(`${TODAY}T15:00:00`));
  });
  afterEach(() => vi.useRealTimers());
  test("meetings the engine pairs are one clash card naming them, and one alone takes the whole lane", async () => {
    const user = userEvent.setup();
    const planning = (date: string) => entry({ title: "Planning", begins: `${date}T09:15:00+00:00`, ends: `${date}T10:00:00+00:00` });
    const standup = (WEEK(TODAY).timed ?? [])[0];
    await open((date) => (date === TODAY ? { timed: [planning(date), ...(WEEK(date).timed ?? [])] } : {}), { clashes: [clash(standup, planning(TODAY))] });
    await user.click(radio("Day"));
    const card = await screen.findByRole("group", { name: /^Clash: 2 things overlap, .+ to .+$/ });
    // The word and an icon say it, and both meetings are in it, each one a button that opens it.
    expect(within(card).getByText(/^Clash · they overlap by \d+ min$/)).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: /Standup/ })).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: /Planning/ })).toBeInTheDocument();
    const clashStyle = (card.closest("li") as HTMLElement).style;
    const dentist = ((await screen.findByRole("button", { name: /Dentist/ })).closest("li") as HTMLElement).style;
    // The card starts at the first start (09:00, two hours after the working day's 07:00) and is exactly the span to the last end (10:00); its rows scroll inside it.
    expect([clashStyle.left, clashStyle.width]).toEqual(["0px", "100%"]);
    expect(clashStyle.top).toBe("calc(2 * var(--hour))");
    expect(clashStyle.height).toBe("calc(1 * var(--hour))");
    expect([dentist.left, dentist.width]).toEqual(["0%", "100%"]);
  });

  test("only the pairs the engine lists are drawn as a clash: an overlap it does not list (marked fine, not attended) is two ordinary entries", async () => {
    const user = userEvent.setup();
    room({ width: 1200 });
    const at = (title: string, from: string, to: string, date = TODAY) => entry({ title, begins: `${date}T${from}:00+00:00`, ends: `${date}T${to}:00+00:00`, start: `${date}T${from}:00+00:00` });
    const [one, two, three, four, five, six] = [at("Kickoff", "08:00", "09:00"), at("Intro", "08:30", "09:30"), at("Lunch", "12:00", "13:00"), at("Errand", "12:30", "13:30"), at("Site visit", "15:00", "16:00"), at("Supplier call", "16:10", "17:00")];
    await open((date) => (date === TODAY ? { timed: [one, two, three, four, five, six] } : {}), { clashes: [clash(one, two), clash(five, six, { kind: "travel", minutes: 20, travel_minutes: 30 })] });
    await user.click(radio("Day"));
    // Kickoff and Intro are listed: one card. Lunch and Errand overlap but are not: two entries side by side, in no card.
    expect(await screen.findByRole("group", { name: /^Clash: 2 things overlap, 8:00 AM to 9:30 AM$/ })).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: /Lunch|Errand/ })).toBeNull();
    for (const title of ["Lunch", "Errand"]) expect((await screen.findByRole("button", { name: new RegExp(title) })).closest("[data-clash]")).toBeNull();
    // Two entries with no overlap that the engine lists for travel are a card that says it is about travel and the minutes asked for.
    const travel = await screen.findByRole("group", { name: /^Clash: not enough time to get there, .+ to .+$/ });
    expect(within(travel).getAllByText("Clash · 20 min short to get there")[0]).toBeInTheDocument();
    expect(travel.querySelector("[data-clash-open]")).toHaveAttribute("title", "Clash · travel: you need 30 min to get from one place to the other");
    expect(document.querySelectorAll("[data-clash]")).toHaveLength(2);
  });

  test("entries that are not meetings and overlap sit side by side", async () => {
    const user = userEvent.setup();
    room({ width: 1200 });
    await open((date) =>
      date === TODAY
        ? { timed: [entry({ title: "Parcel one", kind: "delivery", begins: `${date}T09:00:00+00:00`, ends: `${date}T10:00:00+00:00` }), entry({ title: "Parcel two", kind: "delivery", begins: `${date}T09:15:00+00:00`, ends: `${date}T10:00:00+00:00` })] }
        : {},
    );
    await user.click(radio("Day"));
    const slot = async (title: string) => ((await screen.findByRole("button", { name: new RegExp(title) })).closest("li") as HTMLElement).style;
    const [one, two] = [await slot("Parcel one"), await slot("Parcel two")];
    expect([one.left, one.width, two.left, two.width]).toEqual(["0%", "50%", "50%", "50%"]);
    expect(one.top).toBe("calc(2 * var(--hour))");
    expect(document.querySelector("[data-clash]")).toBeNull();
  });

  test("the grid shows the working day, grown to the earliest entry's hour and the hour after the last; an all-day-only view with today in it shows the working day", async () => {
    const user = userEvent.setup();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 9, 26, 10, 15));
    try {
    await open((date) => (date === TODAY ? { all_day: [entry({ title: "Stock count", slot: "all_day" })] } : {}));
    await user.click(radio("Day"));
    await waitFor(() => expect(document.querySelector("[data-grid]")?.getAttribute("style") ?? "").toContain("--rows: 12"));
    document.body.innerHTML = "";
    await open();
    await waitFor(() => expect(document.querySelector("[data-grid]")?.getAttribute("style")).toContain("--rows: 12"));
    document.body.innerHTML = "";
    await open((date) => (date === TODAY ? { timed: [entry({ title: "Early flight", begins: `${date}T05:30:00+00:00`, ends: `${date}T06:30:00+00:00` })] } : {}));
    await waitFor(() => expect(document.querySelector("[data-grid]")?.getAttribute("style")).toContain("--rows: 14"));
    expect(screen.getByRole("button", { name: /Early flight/ })).toBeInTheDocument();
  } finally {
      vi.useRealTimers();
    }
  });

  test("a line marks now on today's column only", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 9, 26, 10, 15));
    try {
      await open();
      const now = document.querySelectorAll("[data-now]");
      expect(now).toHaveLength(1);
      expect(now[0].closest("ul")).toHaveAttribute("data-today");
      // 10:15 is 3 hours and a quarter after the grid's first hour (the working day's 07:00).
      expect((now[0] as HTMLElement).style.top).toBe("calc(3.25 * var(--hour))");
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("an entry's details", () => {
  test("a long title and a long place wrap inside the pane, and an entry with no place (or a blank one) has no Where row", async () => {
    room({ beside: true });
    const user = userEvent.setup();
    const long = "Annual planning review with the whole leadership group and every regional partner";
    const place = "Conference Room 4, Building B, North Campus, 1200 Harborview Avenue, Suite 300";
    await open((date) => (date === TODAY ? { timed: [entry({ title: long, where: place }, date), entry({ title: "Blank place", where: "   ", begins: `${date}T13:00:00+00:00` }, date), entry({ title: "No place", begins: `${date}T15:00:00+00:00` }, date)] } : {}));
    await user.click(screen.getByRole("button", { name: new RegExp(long) }));
    const pane = await screen.findByRole("complementary", { name: long });
    expect(within(pane).getByText(place)).toBeInTheDocument();
    expect(within(pane).getByText("Where")).toBeInTheDocument();
    for (const title of ["Blank place", "No place"]) {
      await user.click(screen.getByRole("button", { name: new RegExp(title) }));
      const next = await screen.findByRole("complementary", { name: title });
      expect(within(next).queryByText("Where")).toBeNull();
    }
  });

  test("beside the calendar on a wide window: what it is, when, where, its calendar and its page, and Escape returns the cursor", async () => {
    room({ beside: true });
    const user = userEvent.setup();
    await open();
    const button = screen.getByRole("button", { name: /Standup/ });
    expect(button).toHaveAccessibleName(/Work calendar/);
    await user.click(button);
    const pane = await screen.findByRole("complementary", { name: "Standup" });
    expect(within(pane).getByText("Room A")).toBeInTheDocument();
    expect(within(pane).getByText("Work calendar")).toBeInTheDocument();
    expect(pane).toHaveTextContent(/9:00.*9:30/);
    expect(within(pane).getByRole("link", { name: "Open the entry" })).toHaveAttribute("href", expect.stringMatching(/#records\/event\/EVT-1$/));
    expect(button).toHaveAttribute("data-selected");
    fireEvent.keyDown(button, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("complementary", { name: "Standup" })).toBeNull());
    await waitFor(() => expect(screen.getByRole("button", { name: /Standup/ })).toHaveFocus());
  });

  test("on a narrow window the details take the screen, the cursor is on their heading and Back returns it to the entry", async () => {
    const user = userEvent.setup();
    await open();
    await user.click(screen.getByRole("button", { name: /Dentist/ }));
    const dialog = await screen.findByRole("dialog");
    const heading = within(dialog).getByRole("heading", { name: "Dentist" });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(within(dialog).getByText("The app's own calendar")).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: "Open the entry" })).toHaveAttribute("href", expect.stringMatching(/#records\/event\/EVT-7$/));
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(screen.getByRole("button", { name: /Dentist/ })).toHaveFocus());
  });

  test("an event the app keeps no entry for opens a read-only page, and its calendar's address stays beside it with the real domain", async () => {
    room({ beside: true });
    const user = userEvent.setup();
    const address = `${"https"}://meet.example.com/room/42`;
    await open((date) => (date === TODAY ? { timed: [entry({ title: "Design review", source: "cal-home", link: address })] } : {}));
    await user.click(screen.getByRole("button", { name: /Design review/ }));
    const pane = await screen.findByRole("complementary", { name: "Design review" });
    expect(within(pane).getByText("Home calendar")).toBeInTheDocument();
    expect(within(pane).getByRole("link", { name: "Open the entry" })).toHaveAttribute("href", expect.stringMatching(/#records\/calendar-event\/snap-Design%20review%40/));
    expect(within(pane).getByRole("link", { name: "Open in your calendar" })).toHaveAttribute("href", address);
    expect(pane).toHaveTextContent("meet.example.com");
  });

  test("the person's own entry is cancelled from its details at once, with Undo; an event with no entry of the app's says to change it in its calendar app", async () => {
    room({ beside: true });
    const user = userEvent.setup();
    const address = `${"https"}://meet.example.com/room/42`;
    const own = entry({ title: "Dentist", snapshot: "EVT-7", own: true, source: "" });
    const { calls } = await open(
      (date) => (date === TODAY ? { timed: [own, entry({ title: "Design review", source: "cal-home", link: address })] } : {}),
      {},
      {
        "GET acts/options?record=EVT-7": () => ({ record: "EVT-7", kind: "event", acting: false, can_act: false, folders_listed: false, event_own: true, event_actions: [] }),
        "GET record?kind=event&id=EVT-7": () => ({ kind: "event", id: "EVT-7", version: 4, fields: { id: "EVT-7", title: "Dentist", start: own.start }, long_text: [] }),
        "POST events/EVT-7/cancel": () => ({ changeset: "CS-3", refused: null }),
        "POST changesets/CS-3/undo": () => ({ restored: [0], skipped: [] }),
      },
    );
    await user.click(screen.getByRole("button", { name: /Dentist/ }));
    const pane = await screen.findByRole("complementary", { name: "Dentist" });
    await user.click(await within(pane).findByRole("button", { name: /More actions for Dentist/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Remove this entry" }));
    await waitFor(() => expect(calls.filter((c) => c.route === "POST events/EVT-7/cancel")).toHaveLength(1));
    expect(calls.find((c) => c.route === "POST events/EVT-7/cancel")?.body).toEqual({ read_version: 4 });
    await user.click(await screen.findByRole("button", { name: "Undo" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-3/undo")).toBe(true));

    await user.click(screen.getByRole("button", { name: /Design review/ }));
    const other = await screen.findByRole("complementary", { name: "Design review" });
    expect(within(other).getByText("Change it in your calendar app.")).toBeInTheDocument();
    expect(within(other).getByRole("link", { name: "Open in your calendar" })).toHaveAttribute("href", address);
  });

  test("a due date links to its to-do", async () => {
    room({ beside: true });
    const user = userEvent.setup();
    await open();
    await user.click(screen.getByRole("button", { name: /Due: Send the figures/ }));
    const pane = await screen.findByRole("complementary", { name: "Due: Send the figures" });
    expect(within(pane).getByRole("link", { name: "Open the to-do" })).toHaveAttribute("href", expect.stringMatching(/#records\/action\/ACT-Send%20the%20figures$/));
    expect(within(pane).getByText("A to-do you own")).toBeInTheDocument();
  });

  test("a delivery's pane gives its range, carrier, Track link and status in words, and one with no date yet is listed under On its way", async () => {
    room({ beside: true });
    const user = userEvent.setup();
    const parcel = (title: string, over: Partial<S["ScheduleEntryView"]>): S["ScheduleEntryView"] =>
      allDay(title, TODAY, {
        own: true,
        kind: "delivery",
        source: "",
        snapshot: `EVT-${title}`,
        end: addDays(TODAY, 2),
        delivery: { order: "ORD-1", track: `${"https"}://tracking.example.com/track?number=TRK000123`, carrier: "Example Freight", status: "out_for_delivery", dated: true },
        ...over,
      });
    const waiting = parcel("Order shipped", { start: TODAY, end: null, days: [], delivery: { order: "ORD-2", track: null, carrier: null, status: "on_its_way", dated: false } });
    await open((date) => (date === TODAY ? { all_day: [parcel("Parcel from the corner shop", {})] } : {}), { on_its_way: [waiting] });
    await user.click(screen.getByRole("button", { name: /Parcel from the corner shop/ }));
    const pane = await screen.findByRole("complementary", { name: "Parcel from the corner shop" });
    expect(pane).toHaveTextContent("Out for delivery");
    expect(pane).toHaveTextContent("Carried by Example Freight");
    expect(within(pane).getByRole("link", { name: "Track" })).toHaveAttribute("href", `${"https"}://tracking.example.com/track?number=TRK000123`);
    expect(pane).toHaveTextContent("tracking.example.com");
    expect(pane).not.toHaveTextContent("TRK000123");
    expect(pane).toHaveTextContent("Order ORD-1");
    const section = screen.getByRole("region", { name: "On its way" });
    await user.click(within(section).getByRole("button", { name: /Order shipped/ }));
    const second = await screen.findByRole("complementary", { name: "Order shipped" });
    expect(second).toHaveTextContent("No date yet");
  });

  test("a cancelled entry keeps its struck title and its pill", async () => {
    const user = userEvent.setup();
    await open((date) => (date === TODAY ? { timed: [entry({ title: "Called off talk", cancelled: true })] } : {}));
    await user.click(radio("Day"));
    // A called-off entry does not stretch the hours, so it is drawn where the hours shown reach it, here all of them.
    await user.click(await screen.findByRole("button", { name: "Earlier" }));
    const button = await screen.findByRole("button", { name: /Called off talk/ });
    expect(within(button).getByText("Called off")).toBeInTheDocument();
    expect(within(button).getByText("Called off talk").className).toMatch(/struck/);
  });

  test("every entry says which calendar it is on in words, and a calendar's color is a mark beside it that is hidden from a screen reader", async () => {
    await open(WEEK, {}, { "GET watch": () => [{ id: "cal-work", label: "Work calendar", color: "teal" }, { id: "cal-home", label: "Home calendar" }] });
    expect(screen.getByRole("button", { name: /Standup/ })).toHaveAccessibleName(/From Work calendar/);
    expect(screen.getByRole("button", { name: /Design review/ })).toHaveAccessibleName(/From Home calendar/);
    expect(screen.getByRole("button", { name: /Dentist/ })).toHaveAccessibleName(/Added by you/);
    // The block carries its calendar's color on its edge and in its fill (the color is named on the block itself); the words say which calendar.
    expect(screen.getByRole("button", { name: /Standup/ })).toHaveAttribute("data-color", "teal");
    expect(screen.getByRole("button", { name: /Standup/ })).toHaveTextContent(/Work calendar/);
    expect(screen.getByRole("button", { name: /Design review/ })).not.toHaveAttribute("data-color");
    expect(screen.getByRole("button", { name: /Dentist/ })).not.toHaveAttribute("data-color");
  });
});

describe("the side filter", () => {
  const FIRST: S["SideView"] = { project: "PRJ-first", kind: "business", name: "Orchard Press", removable: false, filed: 0 };
  const SECOND: S["SideView"] = { project: "PRJ-second", kind: "job", name: "Lantern Works", removable: false, filed: 0 };
  const sides: Routes = { "GET setup/business": () => ({ business: true, name: FIRST.name, personal: "PRJ-personal", sides: [FIRST, SECOND], chosen: "work" }), "GET views": () => [] };
  const onSides: Content = (date) =>
    date === TODAY
      ? {
          timed: [
            entry({ title: "On the first side", side: FIRST.project }),
            entry({ title: "On the second side", side: SECOND.project }),
            entry({ title: "On neither side", side: null }),
          ],
        }
      : {};

  test("a side narrows the entries, and an entry on no side shows under every choice", async () => {
    const user = userEvent.setup();
    await open(onSides, {}, sides);
    await user.click(radio("Day"));
    expect(await screen.findByRole("button", { name: /On the first side/ })).toBeInTheDocument();
    await pickSide(user, FIRST.name);
    await waitFor(() => expect(screen.queryByRole("button", { name: /On the second side/ })).toBeNull());
    expect(screen.getByRole("button", { name: /On the first side/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /On neither side/ })).toBeInTheDocument();
    await pickSide(user, SECOND.name);
    await waitFor(() => expect(screen.queryByRole("button", { name: /On the first side/ })).toBeNull());
    expect(screen.getByRole("button", { name: /On the second side/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /On neither side/ })).toBeInTheDocument();
    await pickSide(user, "All");
    expect(await screen.findByRole("button", { name: /On the first side/ })).toBeInTheDocument();
  });

  test("an entry of a calendar serving two sides shows under each of them and under no other side", async () => {
    const user = userEvent.setup();
    const shared: Content = (date) => (date === TODAY ? { timed: [entry({ title: "On two sides", side: null, sides: [FIRST.project, SECOND.project] })] } : {});
    await open(shared, {}, sides);
    await user.click(radio("Day"));
    for (const side of [FIRST, SECOND]) {
      await pickSide(user, side.name);
      expect(await screen.findByRole("button", { name: /On two sides/ })).toBeInTheDocument();
    }
    await pickSide(user, "Personal");
    await waitFor(() => expect(screen.queryByRole("button", { name: /On two sides/ })).toBeNull());
    await pickSide(user, "All");
  });

  test("the details name the entry's side", async () => {
    room({ beside: true });
    const user = userEvent.setup();
    await open(onSides, {}, sides);
    await user.click(await screen.findByRole("button", { name: /On the second side/ }));
    const pane = await screen.findByRole("complementary", { name: "On the second side" });
    expect(within(pane).getByText(SECOND.name)).toBeInTheDocument();
  });

  test("with no side set up the filter isn't offered", async () => {
    await open(onSides);
    expect(screen.queryByRole("button", { name: /^Showing: / })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Filter by side/ })).toBeNull();
  });
});

describe("a narrow space", () => {
  test("Week falls back to Day below the room its columns need, and Month stays", async () => {
    room({ width: 400 });
    const user = userEvent.setup();
    await open();
    expect(lanes()).toEqual([TODAY]);
    expect(checked()).toBe("Day");
    expect(screen.queryByRole("tab", { name: "Week" })).toBeNull();
    // The key for a view that doesn't fit does nothing; Month works.
    fireEvent.keyDown(document.body, { key: "2" });
    expect(lanes()).toEqual([TODAY]);
    await user.click(radio("Month"));
    await waitFor(() => expect(cells()).toHaveLength(42));
  });

  test("with room for five columns but not seven, Week is offered with its working days and asking for the weekend says it is left out (S-1381)", async () => {
    room({ width: 600 });
    const user = userEvent.setup();
    await open();
    expect(lanes()).toHaveLength(5);
    expect(screen.getByRole("tab", { name: "Week" })).toBeInTheDocument();
    await user.click(screen.getByRole("switch", { name: "Show weekends" }));
    await waitFor(() => expect(document.querySelector("[data-weekdays-only]")).not.toBeNull());
    expect(lanes()).toHaveLength(5);
  });

  test("with room for seven columns every view is offered", async () => {
    room({ width: 900 });
    await open();
    expect(screen.getAllByRole("tab").map((r) => r.textContent)).toEqual(["Day", "Week", "Month", "Timeline"]);
  });
});

test("a schedule that can't be loaded says so and tries again", async () => {
  const user = userEvent.setup();
  const routes = scheduleRoutes();
  delete routes["GET schedule"];
  fakeApi(routes);
  renderApp(<Schedule />);
  expect(await screen.findByText("Your schedule couldn't be loaded.")).toBeInTheDocument();
  fakeApi(scheduleRoutes());
  await act(async () => {
    await user.click(screen.getByRole("button", { name: "Try again" }));
  });
  await screen.findByRole("heading", { level: 3, name: /^Today · / });
});

test("the Add drawer's Add is never disabled: pressing it with no name puts the cursor on What and says why beside it", async () => {
  const user = userEvent.setup();
  await open(() => ({}));
  await user.click(screen.getByRole("button", { name: /Add to schedule/ }));
  const drawer = await screen.findByRole("dialog");
  const add = within(drawer).getByRole("button", { name: "Add entry" });
  expect(add).toBeEnabled();
  await user.click(add);
  expect(drawer).toHaveTextContent("Say what it is first.");
  expect(within(drawer).getByLabelText("What")).toHaveFocus();
});

describe("an empty calendar and the details pane", () => {
  test("a week with nothing on it is the list by day, a month or a day is its ordinary empty grid or month, with no card, notice or button over it (S-0525)", async () => {
    const user = userEvent.setup();
    await open(() => ({}));
    const bare = () => {
      expect(document.querySelector("[data-schedule-empty], [data-empty-over], [inert]")).toBeNull();
      expect(screen.queryByText(/^Nothing (this|on this)/)).toBeNull();
      expect(screen.queryByRole("button", { name: /^Look at / })).toBeNull();
    };
    // The work week with no meeting is the list by day (S-0743): "No entries" once, a row a day, and no empty hours.
    expect(document.querySelector("[data-agenda]")).not.toBeNull();
    expect(document.querySelector("[data-grid]")).toBeNull();
    expect(screen.getByText("No entries")).toBeInTheDocument();
    expect(screen.getAllByText("Nothing planned").length).toBeGreaterThan(0);
    bare();
    await user.click(radio("Month"));
    await waitFor(() => expect(document.querySelector("[data-month]")).not.toBeNull());
    bare();
    await user.click(radio("Day"));
    await waitFor(() => expect(document.querySelector("[data-grid]")).not.toBeNull());
    bare();
  });

  test("the details are a card beside the entry that leaves the week its whole width, however narrow the room", async () => {
    const user = userEvent.setup();
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) {
      return this.hasAttribute("data-split") ? 900 : 0;
    });
    vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockImplementation(function (this: HTMLElement) {
      return this.hasAttribute("data-detail-pane") ? 420 : 0;
    });
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === PANE_QUERY, addEventListener: () => undefined, removeEventListener: () => undefined }));
    await open();
    await user.click(screen.getByRole("button", { name: /Standup/ }));
    await screen.findByRole("complementary", { name: "Standup" });
    expect(document.querySelector("[data-split]")).toHaveAttribute("data-pane", "floating");
    vi.restoreAllMocks();
  });
});
