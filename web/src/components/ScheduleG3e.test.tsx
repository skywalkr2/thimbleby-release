import "@testing-library/jest-dom/vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { addDays } from "../lib/dates";
import type { S } from "../lib/api";
import { entry, item, lane, scheduleRoutes, timelineRoutes, TODAY, WEEK } from "../lib/schedule-fixtures";
import { fakeApi, renderApp } from "../test-utils";
import { Schedule } from "./Schedule";

// The Schedule's third round (design 7.7): a lane with many items keeps its place and counts its weeks; a failed schedule gives its cause with one
// quiet retry.

const WIDTH = Object.getOwnPropertyDescriptor(Element.prototype, "clientWidth");
afterEach(() => {
  if (WIDTH) Object.defineProperty(Element.prototype, "clientWidth", WIDTH);
});

describe("a lane with many items", () => {
  test("keeps its place on the weeks with a count for each, not a staircase, beside a lane with a few that draws them", async () => {
    window.localStorage.clear();
    window.localStorage.setItem("cockpit:schedule-view", "timeline");
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
    Object.defineProperty(Element.prototype, "clientWidth", { configurable: true, get: () => 1400 });
    const many = Array.from({ length: 36 }, (_, n) => item({ title: `Step ${n + 1}`, kind: "todo" }, addDays(TODAY, n % 3)));
    fakeApi(timelineRoutes([lane("PRJ-1", "Everything", many), lane("PRJ-2", "Small", [item({ title: "One thing", kind: "todo" }, addDays(TODAY, 1))])]));
    renderApp(<Schedule />);
    await waitFor(() => expect(document.querySelector("[data-timeline]")).not.toBeNull());
    await waitFor(() => expect(document.querySelectorAll("[data-week-counts]")).toHaveLength(1));
    const chart = document.querySelector("[data-axis]")!.parentElement!;
    const busy = chart.querySelector('[data-lane="PRJ-1"]') as HTMLElement;
    expect(busy.querySelector("[data-week-counts]")).not.toBeNull();
    expect(chart.querySelectorAll('[data-lane="PRJ-2"] [data-item-key]')).toHaveLength(1);
    // Its one week holds all of them, and a press gives every one as a button, in its place.
    const count = within(busy).getByRole("button", { name: /^36 things in the week of October 26, first / });
    expect(count).toHaveTextContent("36 things");
    fireEvent.click(count);
    expect(busy.querySelectorAll("[data-item-key]")).toHaveLength(36);
  });
});

describe("a timeline whose only side has a dozen things close together", () => {
  test("still draws the weeks with each thing on its day, not a list alone", async () => {
    window.localStorage.clear();
    window.localStorage.setItem("cockpit:schedule-view", "timeline");
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
    Object.defineProperty(Element.prototype, "clientWidth", { configurable: true, get: () => 1400 });
    const dozen = Array.from({ length: 12 }, (_, n) => item({ title: `The payment number ${n + 1} is due and is taken from the card`, kind: "todo" }, addDays(TODAY, n % 4)));
    fakeApi(timelineRoutes([lane("PRJ-1", "Personal", dozen), lane("PRJ-2", "Work", [])]));
    renderApp(<Schedule />);
    await waitFor(() => expect(document.querySelector("[data-axis]")).not.toBeNull());
    expect(document.querySelector("[data-week-counts]")).toBeNull();
    const drawn = document.querySelector("[data-axis]")!.parentElement!.querySelector('[data-lane="PRJ-1"]') as HTMLElement;
    expect(drawn.querySelectorAll("button")).toHaveLength(12);
  });
});

describe("a timeline with a busy side beside one with a single thing", () => {
  test("draws both on the weeks, so the chart is never one thing alone", async () => {
    window.localStorage.clear();
    window.localStorage.setItem("cockpit:schedule-view", "timeline");
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
    Object.defineProperty(Element.prototype, "clientWidth", { configurable: true, get: () => 1400 });
    const dozen = Array.from({ length: 13 }, (_, n) => item({ title: `The payment number ${n + 1} is due and is taken from the card`, kind: "todo" }, addDays(TODAY, n % 4)));
    fakeApi(timelineRoutes([lane("PRJ-1", "Work", [item({ title: "One thing", kind: "todo" }, addDays(TODAY, 1))]), lane("PRJ-2", "Personal", dozen)]));
    renderApp(<Schedule />);
    await waitFor(() => expect(document.querySelector("[data-axis]")).not.toBeNull());
    expect(document.querySelector("[data-week-counts]")).toBeNull();
    const chart = document.querySelector("[data-axis]")!.parentElement!;
    expect(chart.querySelectorAll('[data-lane="PRJ-1"] button')).toHaveLength(1);
    expect(chart.querySelectorAll('[data-lane="PRJ-2"] button')).toHaveLength(13);
  });
});

describe("a calendar that can't be read", () => {
  test("never says an address and offers one quiet button", async () => {
    window.localStorage.clear();
    window.localStorage.setItem("cockpit:schedule-view", "day");
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
    const make = (id: string, label: string, over = {}) =>
      ({ id, label, connector: "pack/calendar", connector_label: "Calendar", enabled: true, every_minutes: 15, items: 1, last: null, read_at: null, failures: 0, problem: null, reads: ["calendar"], account: label, ...over }) as S["WatchSourceView"];
    const stale = make("cal-a", "robin@example.com", { account_state: "expired" });
    fakeApi(scheduleRoutes(undefined, {}, { "GET watch": () => [stale, make("cal-b", "other@example.com")], "GET sign-ins": () => [{ name: "pack/account", label: "Example mail", status: "expired", ready: true, several: true, accounts: [], callback: "x", allows: [] }] }));
    renderApp(<Schedule />);
    const line = await screen.findByRole("list", { name: "Calendars that need you to sign in" });
    expect(line.innerHTML).not.toContain("robin");
    const button = await within(line).findByRole("button", { name: /Sign in again/ });
    expect(button).toHaveAttribute("data-variant", "secondary");
  });
});

describe("a timeline of one lane with many items", () => {
  test("keeps the weeks, the Today marker and its name, and opens a week in its place", async () => {
    window.localStorage.clear();
    window.localStorage.setItem("cockpit:schedule-view", "timeline");
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
    Object.defineProperty(Element.prototype, "clientWidth", { configurable: true, get: () => 1400 });
    const many = Array.from({ length: 36 }, (_, n) => item({ title: `Step ${n + 1}`, kind: "todo" }, addDays(TODAY, n % 3)));
    fakeApi(timelineRoutes([lane("PRJ-1", "Everything", many)]));
    renderApp(<Schedule />);
    await waitFor(() => expect(document.querySelector("[data-week-counts]")).not.toBeNull());
    expect(document.querySelector("[data-axis]")).not.toBeNull();
    expect(screen.getByText("Today", { selector: "span" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Everything" })).toBeInTheDocument();
  });
});

describe("the Add form", () => {
  test("an entry starts timed with an All day tick: ticking it hides the times, Add is never disabled, and pressing it with no name says what is missing", async () => {
    window.localStorage.clear();
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
    const user = userEvent.setup();
    fakeApi(scheduleRoutes());
    renderApp(<Schedule />);
    await user.click(await screen.findByRole("button", { name: "Add to schedule" }));
    const drawer = await screen.findByRole("dialog", { name: "Add entry" });
    const allDay = within(drawer).getByRole("checkbox", { name: "All day" }) as HTMLInputElement;
    // The usual entry is timed: a start and an end are there. Late in the day no round hour is left and it is all day.
    if (allDay.checked) await user.click(allDay);
    expect((within(drawer).getByLabelText("Starts at") as HTMLInputElement).value).toMatch(/^\d{1,2}:00/);
    expect(within(drawer).getByLabelText("Ends at")).toBeEnabled();
    expect(within(drawer).queryByText("Leave both times blank for an all-day event.")).toBeNull();
    await user.click(allDay);
    expect(within(drawer).queryByLabelText("Starts at")).toBeNull();
    expect(within(drawer).queryByLabelText("Ends at")).toBeNull();
    const add = within(drawer).getByRole("button", { name: "Add entry" });
    expect(add).toBeEnabled();
    await user.click(add);
    expect(within(drawer).getByRole("alert")).toHaveTextContent("Say what it is first.");
    expect(within(drawer).getByRole("textbox", { name: "What" })).toHaveFocus();
    await user.click(allDay);
    expect(within(drawer).getByLabelText("Starts at")).toBeInTheDocument();
  });
});

describe("the cue for meetings out of sight", () => {
  // The hours drawn take in the hour now when today is in view, so the clock is the fixture's day at noon: the cues are measured on the same
  // grid whatever the time the tests run.
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(`${TODAY}T12:00:00`));
  });
  afterEach(() => vi.useRealTimers());
  // Each meeting counts once, by its own start and end: below when it starts at or under the frame's bottom, above when it ends at or over
  // the headings' line; one partly in view counts as neither. The boxes are made up: the frame is 100 to 500 (or as given), the lane starts
  // at `laneTop` and is 72 px an hour.
  const rect = (top: number, bottom: number) => ({ top, bottom, left: 0, right: 0, width: 0, height: bottom - top, x: 0, y: top, toJSON: () => ({}) }) as DOMRect;
  function frame(laneTop: number, frameBottom = 500) {
    return vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      if (this.getAttribute("data-scroller") !== null) return rect(100, frameBottom);
      if (this.tagName === "UL" && this.hasAttribute("data-day")) return rect(laneTop, laneTop + document.querySelectorAll("[data-hour]").length * 72);
      return rect(0, 0);
    });
  }
  async function render(content = scheduleRoutes(), view = "day", wait = /Standup/) {
    window.localStorage.clear();
    window.localStorage.setItem("cockpit:schedule-view", view);
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
    Object.defineProperty(Element.prototype, "clientWidth", { configurable: true, get: () => 1440 });
    fakeApi(content);
    renderApp(<Schedule />);
    await screen.findByRole("heading", { level: 2, name: /–|2026/ });
    await screen.findAllByRole("button", { name: wait });
  }
  const cue = (which: "above" | "below") => screen.queryByRole("button", { name: new RegExp(`more (entry|entries) ${which}$`) });
  // The fixture's Standup is 9:00 to 9:30, the Dentist at 12:00 (a short block), the Design review at 15:00; the grid starts at 7 AM.

  test("with every meeting in the frame there is no cue", async () => {
    const spy = frame(100, 1500);
    await render();
    expect(cue("above")).toBeNull();
    expect(cue("below")).toBeNull();
    spy.mockRestore();
  });
  test("a meeting that starts under the frame's bottom is counted below, once", async () => {
    const spy = frame(100);
    await render();
    expect(await screen.findByRole("button", { name: /^1 more entry below$/ })).toBeInTheDocument();
    expect(cue("above")).toBeNull();
    spy.mockRestore();
  });
  test("meetings that end over the frame's top are counted above; none is counted by its box", async () => {
    const spy = frame(-300);
    await render();
    expect(await screen.findByRole("button", { name: /^2 more entries above$/ })).toBeInTheDocument();
    expect(cue("below")).toBeNull();
    spy.mockRestore();
  });
  test("a member of a group card below the fold is counted once, whether its row is drawn or counted in the card's +N more", async () => {
    const spy = frame(100, 150);
    const titles = ["Quarterly planning review", "Supplier negotiation", "Venue walk-through", "Budget check-in"];
    const day = (date: string) => ({ timed: titles.map((title, n) => entry({ title, begins: `${date}T10:${40 + n * 5}:00+00:00`, ends: `${date}T11:${String(n * 5).padStart(2, "0")}:00+00:00`, start: `${date}T10:${40 + n * 5}:00+00:00` }, date)) });
    await render(scheduleRoutes((date) => (date === TODAY ? day(date) : {})), "week", /Quarterly planning/);
    expect(await screen.findByRole("button", { name: /^4 more entries below$/ })).toBeInTheDocument();
    spy.mockRestore();
  });
  test("the Week with and without its weekend, over the same frame, counts the same", async () => {
    const spy = frame(100);
    const content = scheduleRoutes((date) => (date === TODAY ? { timed: WEEK(date).timed } : {}));
    await render(content, "week");
    const text = async () => (await screen.findByRole("button", { name: /more (entry|entries) below$/ })).textContent;
    const week = await text();
    await userEvent.setup().click(screen.getByRole("switch", { name: "Show weekends" }));
    await waitFor(() => expect(document.querySelectorAll("ul[data-day]")).toHaveLength(7));
    expect(await text()).toBe(week);
    spy.mockRestore();
  });
});
