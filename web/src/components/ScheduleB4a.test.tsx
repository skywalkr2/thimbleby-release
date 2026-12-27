import { PANE_QUERY } from "../lib/widths";
import "@testing-library/jest-dom/vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { allDay, clash, entry, lane, scheduleRoutes, TODAY, timelineRoutes, WEEK, type Content } from "../lib/schedule-fixtures";
import { fakeApi, renderApp, type Routes } from "../test-utils";
import { firstStart } from "./ScheduleCard";
import { Schedule } from "./Schedule";

// The Schedule's one-row header and Showing menu (S-1369), its counts (S-1306), the working day that fits and the empty day that invites an
// add (S-1371), the one entry panel (S-1372) and the quicker Add (S-1373).

const WIDTH = Object.getOwnPropertyDescriptor(Element.prototype, "clientWidth");
beforeEach(() => {
  window.localStorage.clear();
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === PANE_QUERY, addEventListener: () => undefined, removeEventListener: () => undefined }));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  if (WIDTH) Object.defineProperty(Element.prototype, "clientWidth", WIDTH);
});

const calendar = (id: string, label: string, over: Partial<S["WatchSourceView"]> = {}) =>
  ({ id, label, connector: "k/calendar", connector_label: "Calendar service", enabled: true, every_minutes: 15, items: 1, last: null, read_at: null, failures: 0, problem: null, reads: ["calendar"], ...over }) as unknown as S["WatchSourceView"];

async function open(view: string, content: Content = WEEK, extra: Routes = {}, over: Partial<S["ScheduleView"]> = {}) {
  window.localStorage.setItem("cockpit:schedule-view", view);
  fakeApi(scheduleRoutes(content, over, extra));
  renderApp(<Schedule />);
  await screen.findByRole("heading", { level: 2, name: /–|2026/ });
  await waitFor(() => expect(document.querySelector(`[data-day="${TODAY}"]`)).not.toBeNull());
}

describe("the counts agree with what the grid shows (S-1306)", () => {
  test("an all-day entry that runs three days is one in the count, not three", async () => {
    const days = [TODAY, "2026-10-27", "2026-10-28"];
    const conference = (date: string) => allDay("Conference", date, { snapshot: "conf", start: TODAY, days });
    await open("week", (date) => (days.includes(date) ? { all_day: [conference(date)] } : {}));
    await waitFor(() => expect(document.querySelector("[data-meetings]")).toHaveTextContent(/^1 all day$/));
  });

  test("a Timeline with nothing on it names no clash and no count, even when the page holds clashes", async () => {
    window.localStorage.setItem("cockpit:schedule-view", "timeline");
    fakeApi(timelineRoutes([lane("PRJ-1", "Harbor", [])], { clashes: [{ group: "g", day: TODAY, first: { snapshot: "a", start: `${TODAY}T10:00:00+00:00` }, second: { snapshot: "b", start: `${TODAY}T10:30:00+00:00` }, kind: "overlap", minutes: 15, travel_minutes: 0 }] } as never));
    renderApp(<Schedule />);
    await screen.findByRole("tab", { name: "Timeline" });
    await waitFor(() => expect(document.querySelector("[data-timeline-count]")).toBeNull());
    expect(document.querySelector("[data-timeline-clashes]")).toBeNull();
  });
});

describe("the Showing menu is the one place for the sides and the calendars (S-1369)", () => {
  const two = { "GET watch": () => [calendar("cal-a", "Home calendar", { shown_color: "blue" } as never), calendar("cal-b", "Clinic calendar", { shown_color: "teal" } as never)] };

  test("its button names what is shown, and hiding a calendar says how many of them are", async () => {
    const user = userEvent.setup();
    await open("week", WEEK, two);
    const button = await screen.findByRole("button", { name: /^Showing: / });
    expect(button).toHaveTextContent("All");
    await user.click(button);
    const list = await screen.findByRole("list", { name: "Calendars" });
    await user.click(within(list).getByRole("button", { name: /Home calendar/ }));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.getByRole("button", { name: /^Showing: / })).toHaveTextContent("2 of 3 calendars"));
  });

  test("it is not drawn when there is nothing to choose: one calendar and no sides", async () => {
    await open("week", (date) => (date === TODAY ? { timed: [entry({ title: "Standup", source: "cal-a" })] } : {}), { "GET watch": () => [calendar("cal-a", "Home calendar")] });
    await screen.findByRole("button", { name: /Standup/ });
    expect(screen.queryByRole("button", { name: /^Showing: / })).toBeNull();
  });
});

describe("a day with nothing invites an add, and an empty place on the day starts one there (S-1371, S-1373)", () => {
  test("Day with nothing says so beside an Add that opens the form on that day", async () => {
    const user = userEvent.setup();
    await open("day", () => ({}));
    const note = await waitFor(() => {
      const found = document.querySelector<HTMLElement>("[data-empty-day]");
      expect(found).not.toBeNull();
      return found as HTMLElement;
    });
    expect(note).toHaveTextContent("Nothing today.");
    await user.click(within(note).getByRole("button", { name: "Add" }));
    const drawer = await screen.findByRole("dialog", { name: "Add entry" });
    expect(within(drawer).getByLabelText("Day")).toBeInTheDocument();
  });

  test("pressing an empty place on a lane opens the form with that day and the half hour pressed", async () => {
    const user = userEvent.setup();
    await open("day", WEEK);
    const lane = document.querySelector<HTMLElement>(`ul[data-day="${TODAY}"]`) as HTMLElement;
    const hours = document.querySelectorAll("[data-hour]").length;
    // The lane is drawn 100 px an hour from its top at 0: 150 px down is an hour and a half after the grid's first hour (so on a half hour).
    vi.spyOn(lane, "getBoundingClientRect").mockReturnValue({ top: 0, left: 0, bottom: hours * 100, right: 100, width: 100, height: hours * 100, x: 0, y: 0, toJSON: () => ({}) });
    fireEvent.click(lane, { clientY: 150 });
    const drawer = await screen.findByRole("dialog", { name: "Add entry" });
    const start = within(drawer).getByLabelText("Starts at") as HTMLInputElement;
    expect(start.value).toMatch(/:30/);
    await user.click(within(drawer).getByRole("button", { name: "Cancel" }));
  });

  test("pressing an entry on the lane opens its details, never the form", async () => {
    const user = userEvent.setup();
    await open("day", WEEK);
    await user.click(await screen.findByRole("button", { name: /Standup/ }));
    expect(screen.queryByRole("dialog", { name: "Add entry" })).toBeNull();
  });
});

describe("the Add form (S-1373)", () => {
  test("firstStart is the next round hour today, nine on another day, and nothing when today has none left", () => {
    const noon = new Date("2026-10-26T12:20:00");
    expect(firstStart("2026-10-26", "2026-10-26", noon)).toBe("13:00");
    expect(firstStart("2026-10-27", "2026-10-26", noon)).toBe("09:00");
    expect(firstStart("2026-10-26", "2026-10-26", new Date("2026-10-26T23:40:00"))).toBe("");
  });

  test("Repeats, Your part and Side are behind More options, and opening it shows them", async () => {
    const user = userEvent.setup();
    await open("week", WEEK);
    await user.click(await screen.findByRole("button", { name: "Add to schedule" }));
    const drawer = await screen.findByRole("dialog", { name: "Add entry" });
    expect(within(drawer).queryByLabelText("Repeats")).toBeNull();
    expect(within(drawer).queryByLabelText("Your part")).toBeNull();
    await user.click(within(drawer).getByRole("button", { name: "More options" }));
    expect(within(drawer).getByLabelText("Repeats")).toBeInTheDocument();
    expect(within(drawer).getByLabelText("Your part")).toBeInTheDocument();
    expect(within(drawer).getByRole("button", { name: "Fewer options" })).toHaveAttribute("aria-expanded", "true");
  });

  test("a repeat that stops before it starts opens More, puts the cursor on Repeat until and says why", async () => {
    const user = userEvent.setup();
    await open("week", WEEK);
    await user.click(await screen.findByRole("button", { name: "Add to schedule" }));
    const drawer = await screen.findByRole("dialog", { name: "Add entry" });
    await user.type(within(drawer).getByRole("textbox", { name: "What" }), "Standup");
    await user.click(within(drawer).getByRole("button", { name: "More options" }));
    await user.selectOptions(within(drawer).getByLabelText("Repeats"), "week");
    const stops = within(drawer).getByLabelText("Repeat until");
    await user.type(stops, "2020-01-01");
    await user.click(within(drawer).getByRole("button", { name: "Add entry" }));
    expect(within(drawer).getByLabelText("Repeat until")).toHaveFocus();
    expect(within(drawer).getByRole("alert")).toHaveTextContent("It can't stop repeating before it starts.");
  });

  test("the form leaves the calendar in view: it is not dimmed", async () => {
    const user = userEvent.setup();
    await open("week", WEEK);
    await user.click(await screen.findByRole("button", { name: "Add to schedule" }));
    await screen.findByRole("dialog", { name: "Add entry" });
    expect(document.querySelector("[class*='overlay'][class*='clear']")).not.toBeNull();
  });
});

describe("one entry panel for every view (S-1372)", () => {
  // Joined here so no address is written out in the source.
  const link = ["https:", "calendar.example.com/event?eid=abc"].join("//");
  const linked = (date: string) => ({ timed: [entry({ title: "Planning talk", source: "cal-a", link, begins: `${date}T10:00:00+00:00` }, date)] });
  const cals = { "GET watch": () => [calendar("cal-a", "Home calendar", { connector_label: "Example Calendar" } as never)] };

  test("the calendar and the service are one line, and the primary button opens the entry in the service with its domain beside it", async () => {
    const user = userEvent.setup();
    await open("day", (date) => (date === TODAY ? linked(date) : {}), cals);
    await user.click(await screen.findByRole("button", { name: /Planning talk/ }));
    const pane = (await screen.findByRole("complementary", { name: "Planning talk" }).catch(() => screen.findByRole("dialog", { name: "Planning talk" }))) as HTMLElement;
    expect(within(pane).getAllByText(/Home calendar/)).toHaveLength(1);
    const open_ = pane.querySelector<HTMLAnchorElement>("[data-open-calendar]") as HTMLAnchorElement;
    expect(open_).toHaveTextContent("Open in Example Calendar");
    expect(open_).toHaveAttribute("href", link);
    expect(open_).toHaveAttribute("target", "_blank");
    expect(open_.getAttribute("rel")).toContain("noopener");
    expect(pane).toHaveTextContent("calendar.example.com");
  });

  test("an entry with no link in the calendar has no Open in button", async () => {
    const user = userEvent.setup();
    await open("day", WEEK);
    await user.click(await screen.findByRole("button", { name: /Standup/ }));
    await screen.findByRole("heading", { name: "Standup" });
    expect(document.querySelector("[data-open-calendar]")).toBeNull();
  });
});

test("an entry the clash names still opens from the Week with the same panel", async () => {
  const one = entry({ title: "Budget talk", begins: `${TODAY}T10:00:00+00:00`, ends: `${TODAY}T11:00:00+00:00` });
  const two = entry({ title: "Lunch with Sam", begins: `${TODAY}T10:30:00+00:00`, ends: `${TODAY}T11:30:00+00:00` });
  fakeApi(scheduleRoutes((date) => (date === TODAY ? { timed: [one, two] } : {}), { clashes: [clash(one, two)] }));
  window.localStorage.setItem("cockpit:schedule-view", "week");
  renderApp(<Schedule />);
  const card = await screen.findByRole("group", { name: /^Clash: / });
  await userEvent.setup().click(within(card).getByRole("button", { name: /Budget talk/ }));
  expect(await screen.findByRole("heading", { name: "Budget talk" })).toBeInTheDocument();
});
