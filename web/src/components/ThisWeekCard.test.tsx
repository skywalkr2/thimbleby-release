import "@testing-library/jest-dom/vitest";
import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { S } from "../lib/api";
import { fakeApi, renderApp } from "../test-utils";
import { TodayRail } from "./TodayRail";

// The card names its week by the day it is: the fixtures' Tuesday, with the clock moved to it, unless a test says otherwise.
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-11-24T12:00:00"));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const WEEK: S["WeekAheadView"] = {
  first: "2026-11-23",
  last: "2026-11-27",
  state: "empty",
  sentence: null,
  rows: [],
  read_again: true,
  days_off: [
    { day: "2026-11-26", reason: "Thanksgiving" },
    { day: "2026-11-27", reason: "Day After Thanksgiving" },
  ],
  working_days: 2,
};
const GOALS: NonNullable<S["BriefView"]["goals"]> = { first: "2026-11-23", last: "2026-11-27", confirmed: false, goals: [], proposed: ["Ship the proof"], proposed_sides: [null], fewest: 1, most: 3, offer: "offered", can_offer: false, editable: true };
// A Tuesday: the morning form is due and the week's briefing is only an offer.
const TUESDAY: S["BriefView"] = { form: "morning", day: "2026-11-24", forms: ["morning", "monday"], sections: [], quiet: true, afternoon_from_hour: 12, evening_from: "17:00", on_today: 0, revision: "r1" };

const routes = (brief: S["BriefView"], week = WEEK) => ({
  "GET brief": (_body: unknown, query: URLSearchParams) => (query.get("form") === "monday" ? { ...brief, form: "monday" as const, goals: GOALS } : brief),
  "GET week-ahead": () => week,
  "GET today/agenda": () => [],
  "GET today/agenda-span": () => ({ first: "2026-11-23", last: "2026-11-29" }),
  "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0 }),
  "GET today/week": () => ({ first: "2026-11-23", last: "2026-11-27", due: [], waiting: [], meetings: [] }),
  "GET watch": () => [],
  "GET setup": () => ({ finished: true, steps: [], settled: 0, total: 0 }),
});

test("this week's goals are one line in the rail on a Tuesday, which says what is to confirm and opens in place on them", async () => {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  fakeApi(routes(TUESDAY) as never);
  renderApp(<TodayRail onView={() => undefined} />);
  const card = await screen.findByRole("region", { name: "This week's goals" });
  const line = within(card).getByRole("button", { name: "This week's goals 1 to confirm" });
  expect(line).toHaveAttribute("aria-expanded", "false");
  expect(within(card).queryByText("Ship the proof")).toBeNull();
  await user.click(line);
  expect(within(card).getByText("Ship the proof")).toBeInTheDocument();
  expect(within(card).getByRole("button", { name: "Confirm this goal" })).toBeInTheDocument();
  // The line is the goals' heading, and the days off are the schedule's last line.
  expect(within(card).queryByRole("heading", { name: "This week's goals" })).toBeNull();
  expect(card).not.toHaveTextContent(/Days off|working day/);
});

test("goals that are confirmed say how many are kept", async () => {
  fakeApi({ ...routes(TUESDAY), "GET brief": (_body: unknown, query: URLSearchParams) => (query.get("form") === "monday" ? { ...TUESDAY, form: "monday", goals: { ...GOALS, confirmed: true, goals: ["Ship the proof", "Plan the launch", "Book the hall"], proposed: [], proposed_sides: [] } } : TUESDAY) } as never);
  renderApp(<TodayRail onView={() => undefined} />);
  expect(await screen.findByRole("button", { name: "This week's goals 3 kept" })).toBeInTheDocument();
});

test("with no goals there is no goals card, whatever days are off", async () => {
  // The monday form carries goals in this fixture, so the goals are taken out for the case.
  fakeApi({ ...routes(TUESDAY), "GET brief": () => TUESDAY } as never);
  renderApp(<TodayRail onView={() => undefined} />);
  await screen.findByRole("region", { name: /Schedule/ });
  expect(screen.queryByRole("region", { name: /week/ })).toBeNull();
});

test("on a Sunday the goals are next week's, never the week that is ending (S-1301)", async () => {
  vi.setSystemTime(new Date("2026-11-22T12:00:00"));
  fakeApi(routes(TUESDAY) as never);
  renderApp(<TodayRail onView={() => undefined} />);
  expect(await screen.findByRole("region", { name: "Next week's goals" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: /^This week/ })).toBeNull();
});
