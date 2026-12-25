import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { onAskRequest } from "../lib/ask-request";
import type { S } from "../lib/api";
import { clash, entry, scheduleRoutes, TODAY, type Content } from "../lib/schedule-fixtures";
import { fakeApi, renderApp } from "../test-utils";
import { Schedule } from "./Schedule";

// A clash is one panel wherever it is opened on the Schedule (design 7.7, 6.32): both entries with when and where, how they clash in
// words, one primary action that offers the fix (a note that the person will be late, written into Ask) and, in the menu, opening
// either entry and "It's fine, stop flagging it" (offered only for a clash Today's own clash line exists for).

const venue = entry({ title: "Venue walk-through", where: "Hall B", begins: `${TODAY}T14:30:00+00:00`, ends: `${TODAY}T15:30:00+00:00` });
const budget = entry({ title: "Budget check-in", where: "Room 2", begins: `${TODAY}T15:00:00+00:00`, ends: `${TODAY}T15:45:00+00:00` });
const content: Content = (date) => (date === TODAY ? { all_day: [], timed: [venue, budget] } : {});
const PAIR = clash(venue, budget, { minutes: 30 });
const KEY = `clash:${venue.snapshot}:${budget.snapshot}:${PAIR.day}`;

const todayLine = (key: string): S["QueueLineView"] => ({ key, group: "risk", kind: "clash", count: 2, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} });

async function open(view: string, queue: S["QueueLineView"][] = []) {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: /max-width: 1099/.test(query) ? false : false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  window.localStorage.setItem("cockpit:schedule-view", view);
  const calls = fakeApi(scheduleRoutes(content, { clashes: [PAIR] }, { "GET today/queue": () => queue, "POST suggestions/not-now": () => ({ signal: "SIG-1" }) }));
  renderApp(<Schedule />);
  await waitFor(() => expect(document.querySelector(`[data-day="${TODAY}"]`)).not.toBeNull());
  return calls;
}

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

test("a clash card's heading opens the clash panel: both entries with when and where, the overlap in words, the fix as the one primary action", async () => {
  const user = userEvent.setup();
  await open("day");
  await user.click(await screen.findByRole("button", { name: /^Clash · they overlap by 30/ }));
  const panel = await waitFor(() => {
    const found = document.querySelector<HTMLElement>("[data-clash-panel]");
    expect(found).not.toBeNull();
    return found as HTMLElement;
  });
  expect(panel.querySelector("[data-clash-gap]")).toHaveTextContent("They overlap by 30 minutes");
  const first = within(panel).getByRole("group", { name: "Venue walk-through" });
  expect(first).toHaveTextContent("Hall B");
  expect(within(panel).getByRole("group", { name: "Budget check-in" })).toHaveTextContent("Room 2");
  // One primary action; opening either entry is in the menu; Today holds no line for this clash, so "It's fine" is not offered.
  expect(panel.querySelectorAll('[data-weight="filled"]')).toHaveLength(1);
  await user.click(within(panel).getByRole("button", { name: "More actions for The clash" }));
  expect(screen.getByRole("menuitem", { name: "Open Venue walk-through" })).toBeInTheDocument();
  expect(screen.getByRole("menuitem", { name: "Open Budget check-in" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "It's fine, stop flagging it" })).toBeNull();
});

test("the fix writes its request into Ask for the later meeting and sends nothing", async () => {
  const user = userEvent.setup();
  const calls = await open("day");
  const asked: string[] = [];
  const stop = onAskRequest((question) => asked.push(question));
  await user.click(await screen.findByRole("button", { name: /^Clash · they overlap by 30/ }));
  await user.click(await screen.findByRole("button", { name: "Draft a note that I'll be late" }));
  stop();
  expect(asked).toHaveLength(1);
  expect(asked[0]).toContain("Budget check-in");
  expect(asked[0]).toContain("Venue walk-through");
  expect(calls.filter((c) => c.route.startsWith("POST"))).toEqual([]);
});

test("It's fine, stop flagging it is the record Today's clash line makes, with that line's key, and only where Today holds the line", async () => {
  const user = userEvent.setup();
  const calls = await open("day", [todayLine(KEY)]);
  await user.click(await screen.findByRole("button", { name: /^Clash · they overlap by 30/ }));
  await user.click(await screen.findByRole("button", { name: "More actions for The clash" }));
  await user.click(await screen.findByRole("menuitem", { name: "It's fine, stop flagging it" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST suggestions/not-now")?.body).toEqual({ key: KEY }));
});

test("an entry of a side-by-side clash says it clashes and opens the same panel from its own details", async () => {
  const user = userEvent.setup();
  await open("day");
  await user.click(screen.getAllByRole("button", { name: /Venue walk-through/ })[0]);
  await user.click(await screen.findByRole("button", { name: "This one clashes with another: see the clash" }));
  expect(await screen.findByText("They overlap by 30 minutes")).toBeInTheDocument();
});

test("a list row's clash heading and a month's clash mark open the same panel", async () => {
  const user = userEvent.setup();
  await open("month");
  await user.click(await screen.findByRole("button", { name: /1 clash/ }));
  expect(await screen.findByText("They overlap by 30 minutes")).toBeInTheDocument();
});
