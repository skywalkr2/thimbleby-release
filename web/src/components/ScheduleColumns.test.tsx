import "@testing-library/jest-dom/vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { addDays } from "../lib/dates";
import { allDay, due, entry, saved, scheduleRoutes, target, TODAY } from "../lib/schedule-fixtures";
import { fakeApi, renderApp } from "../test-utils";
import { Schedule } from "./Schedule";

// The week always has a column for each day (S-3249): with nothing at a set time the columns hold what is due, what is off, the target days,
// the saved days and the to-dos past due (at today), with no empty hours under them. A week with a meeting keeps the hours.

beforeEach(() => {
  // The week shown is the fixtures' week: the clock is that Monday's morning, whatever day the tests run on.
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(`${TODAY}T09:00:00`));
  window.localStorage.clear();
  window.localStorage.setItem("cockpit:schedule-view", "work_week");
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const THURSDAY = addDays(TODAY, 3);
const OVER = { ...due("Pay the deposit"), start: addDays(TODAY, -40), state: "overdue" as const };
const QUIET = (date: string) =>
  date === TODAY ? { all_day: [OVER] } : date === addDays(TODAY, 1) ? { all_day: [due("Send the figures", date)] } : date === addDays(TODAY, 2) ? { all_day: [target("Spring catalog", date, "PRJ-1")] } : {};
const EXTRA = { off_days: [{ day: THURSDAY, kind: "holiday" as const, reason: "Thanksgiving" }] };
const column = (date: string) => document.querySelector(`[data-columns] [data-strip][data-strip-day="${date}"]`) as HTMLElement;

async function open(content: Parameters<typeof scheduleRoutes>[0] = QUIET, over: object = EXTRA) {
  fakeApi(scheduleRoutes(content, over));
  renderApp(<Schedule />);
  return screen.findByRole("region", { name: "The week by day" });
}

test("a week with nothing at a set time is a column for each day with no hours: what is due, the target, the day off, and nothing that says there is nothing (S-3249)", async () => {
  const week = await open();
  expect(document.querySelector("[data-grid]")).toBeNull();
  expect(document.querySelector("[data-hours-col]")).toBeNull();
  expect(screen.queryByText("No entries")).toBeNull();
  expect(document.querySelector("[data-summary]")).toHaveTextContent("2 due · 1 target day");
  // The page's weekday-then-number form, never "26 Mon".
  expect(within(week).getAllByRole("heading").map((h) => h.textContent)).toEqual(["Today · Mon 26", "Tue 27", "Wed 28", "Thu 29", "Fri 30"]);
  expect(within(column(addDays(TODAY, 1))).getByRole("button", { name: /^Due: Send the figures/ })).toBeInTheDocument();
  expect(within(column(addDays(TODAY, 2))).getByRole("link", { name: /^Target day: Spring catalog/ })).toHaveAttribute("href", expect.stringContaining("PRJ-1"));
  // The day off is hatched and labelled in words.
  expect(column(THURSDAY)).toHaveAttribute("data-off");
  expect(within(column(THURSDAY)).getByText("Day off · Thanksgiving")).toBeInTheDocument();
  expect(column(addDays(TODAY, 4))).toBeEmptyDOMElement();
});

test("a to-do past due stands in today's column as overdue and opens with the day it was due (S-3249)", async () => {
  const user = userEvent.setup();
  await open();
  await user.click(within(column(TODAY)).getByRole("button", { name: /^Overdue: Pay the deposit/ }));
  await screen.findByRole("heading", { name: /Pay the deposit/ });
  // Due 40 days before the Monday of the week: Sep 16, in the page's date words.
  expect(await screen.findByText(/Sep 16/)).toBeInTheDocument();
});

test("an empty week has its columns too, and pressing an empty place on a day adds something there (S-3249)", async () => {
  const user = userEvent.setup();
  await open(() => ({}), {});
  expect(document.querySelectorAll("[data-columns] [data-strip]")).toHaveLength(5);
  expect(screen.getByText("No entries")).toBeInTheDocument();
  await user.click(column(THURSDAY));
  const drawer = await screen.findByRole("dialog");
  expect(within(drawer).getByLabelText("Day")).toHaveValue("Oct 29, 2026");
});

test("one thing at a set time brings the hours back to the same columns (S-3249)", async () => {
  fakeApi(scheduleRoutes((date) => (date === THURSDAY ? { timed: [entry({ title: "Standup" }, THURSDAY)], all_day: [saved("The plan renews", THURSDAY)] } : {})));
  renderApp(<Schedule />);
  await waitFor(() => expect(document.querySelector("[data-grid] [data-hours-col]")).not.toBeNull());
  expect(document.querySelector("[data-columns]")).toBeNull();
  expect(document.querySelectorAll("[data-grid] h3")).toHaveLength(5);
  // The saved day is in the all-day band, counted as a saved day and never as an entry of the calendar.
  expect(within(document.querySelector("[data-grid]") as HTMLElement).getByRole("link", { name: /^Renewal: The plan renews/ }).closest("[data-strip]")).not.toBeNull();
  expect(screen.getByText(/^1 entry · 1 saved day$/)).toBeInTheDocument();
});

test("with a meeting in the week the grid stays, and the day off is hatched and named in its all-day band, never over the day", async () => {
  fakeApi(scheduleRoutes((date) => (date === TODAY ? { timed: [entry({ title: "Standup" })], all_day: [OVER] } : {}), EXTRA));
  renderApp(<Schedule />);
  await waitFor(() => expect(document.querySelector("[data-grid]")).not.toBeNull());
  expect(document.querySelector("[data-columns]")).toBeNull();
  const lane = document.querySelector(`ul[data-day="${THURSDAY}"]`) as HTMLElement;
  expect(lane).toHaveAttribute("data-off");
  // Named in the day's all-day band, above the hours: a label inside the day would cover a meeting at the top of it, and one in the
  // heading would take the heading to two lines.
  expect(within(lane).queryByText("Day off · Thanksgiving")).toBeNull();
  const bands = Array.from(document.querySelectorAll("[data-grid] [data-strip]"));
  expect(bands.filter((b) => b.textContent?.includes("Day off · Thanksgiving"))).toHaveLength(1);
  expect(Array.from(document.querySelectorAll("[data-grid] h3")).some((h) => h.textContent?.includes("Day off"))).toBe(false);
  expect(document.querySelector(`ul[data-day="${TODAY}"]`)).not.toHaveAttribute("data-off");
  // The overdue to-do is in today's all-day band, so it is on the calendar and in its count.
  expect(await screen.findByText(/Pay the deposit/)).toBeInTheDocument();
  expect(screen.getByText(/^1 entry · 1 due$/)).toBeInTheDocument();
});

test("headings are the weekday then the number in the grid too", async () => {
  fakeApi(scheduleRoutes((date) => (date === TODAY ? { timed: [entry({ title: "Standup" })], all_day: [allDay("Offsite")] } : {})));
  renderApp(<Schedule />);
  await waitFor(() => expect(document.querySelector("[data-grid]")).not.toBeNull());
  const heads = Array.from(document.querySelectorAll("[data-grid] h3")).map((h) => h.textContent);
  expect(heads[0]).toBe("Today · Mon 26");
  expect(heads[1]).toBe("Tue 27");
});

test("a week that lists only a target day or a parcel doesn't say it has no entries (S-2525)", async () => {
  await open((date) => (date === TODAY ? { all_day: [target("Spring catalog")] } : {}));
  expect(screen.getByRole("link", { name: /^Target day: Spring catalog/ })).toBeInTheDocument();
  expect(screen.queryByText("No entries")).toBeNull();
});
