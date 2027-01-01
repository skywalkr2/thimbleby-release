import "@testing-library/jest-dom/vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { S } from "../lib/api";
import { setSideChoice } from "../lib/sides";
import { allDay, due, entry, item, lane, saved, scheduleRoutes, target, TODAY, timelineRoutes } from "../lib/schedule-fixtures";
import { fakeApi, renderApp, type Routes } from "../test-utils";
import { Schedule } from "./Schedule";

// Day, Week, Month and the Timeline show the same things (S-3101): what the server says stands on the day, under the same side filter and
// the same choices in Showing, each opening the same thing whichever view it is pressed in.

type Entry = S["ScheduleEntryView"];
const VIEWS = ["day", "week", "month", "timeline"] as const;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(`${TODAY}T09:00:00`));
  window.localStorage.clear();
  setSideChoice("all");
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
});
afterEach(() => {
  cleanup();
  setSideChoice("all");
  vi.useRealTimers();
});

const other = [{ person: "PER-2", name: "Gideon", team: null }];
const THINGS: Entry[] = [
  entry({ title: "Standup", side: "SIDE-1" }),
  allDay("Offsite", TODAY, { side: "PRJ-me" }),
  target("Launch"),
  saved("The plan renews", TODAY, { source: "SRC-1", quote: "renews on the 26th", side: "SIDE-1" }),
  saved("The lease ends", TODAY, { snapshot: "FACT-9", day_kind: "expiry", side: "PRJ-me" }),
  { ...due("Send the figures"), side: "SIDE-1" },
  { ...due("Send the drawings"), whose: other },
  { ...due("Pay the deposit"), state: "done" },
];
const KIND = { event: "entry", own: "entry", delivery: "entry", due: "todo", target: "target", fact: "fact" } as const;

const SIDES: Routes = {
  "GET setup/business": () => ({ business: true, name: "The shop", personal: "PRJ-me", sides: [{ project: "SIDE-1", name: "The shop", kind: "business" }], chosen: "work" }),
};
const SOURCE: Routes = { "GET sources/SRC-1": () => ({ id: "SRC-1", title: "Your plan", received_at: "2026-10-01T09:00:00Z", url: null, text: "It renews on the 26th.", trust: "untrusted" }) };

async function open(view: (typeof VIEWS)[number], things = THINGS, extra: Routes = {}) {
  window.localStorage.setItem("cockpit:schedule-view", view);
  const on = things.map((e) => item({ title: e.title, id: e.snapshot, kind: KIND[e.kind], state: e.state === "on_hold" || e.state === "to_check" ? "open" : e.state, entry: e, owners: e.whose ?? [], detail: e.day_kind ?? null }));
  fakeApi({
    ...timelineRoutes([lane(null, "", on)]),
    ...scheduleRoutes((date) => (date === TODAY ? { all_day: things.filter((e) => e.slot === "all_day"), timed: things.filter((e) => e.slot === "timed") } : {}), { month_entries: 20 }),
    ...extra,
  });
  renderApp(<Schedule />);
  await waitFor(() => expect(shown().length).toBeGreaterThan(0));
}

/** The records on screen, by the id each is. */
const shown = (): string[] => [...new Set(Array.from(document.querySelectorAll("[data-entry-key]")).map((el) => el.getAttribute("data-entry-key")!.split("|")[1]))].sort();
const ids = (things: Entry[]): string[] => things.map((e) => e.snapshot).sort();
const pressed = (title: RegExp): HTMLElement => Array.from(document.querySelectorAll<HTMLElement>("[data-entry-key]")).find((el) => title.test(el.textContent ?? ""))!;

describe.each(VIEWS)("the %s view", (view) => {
  test("holds everything that stands on the day", async () => {
    await open(view);
    expect(shown()).toEqual(ids(THINGS));
  });

  test("holds under a side what is on that side and what is on none", async () => {
    setSideChoice("PRJ-me");
    await open(view, THINGS, SIDES);
    await waitFor(() => expect(shown()).toEqual(ids(THINGS.filter((e) => e.side !== "SIDE-1"))));
  });

  test("leaves out the kinds hidden in Showing, which offers each kind in view and remembers the choice", async () => {
    const user = userEvent.setup();
    await open(view);
    const button = await screen.findByRole("button", { name: /^Showing: All/ });
    await user.click(button);
    const list = await screen.findByRole("list", { name: "Not in a calendar" });
    expect(within(list).getAllByRole("button").map((b) => b.textContent)).toEqual(["Saved days", "Target days", "Finished to-dos", "Other people's to-dos"]);
    await user.click(within(list).getByRole("button", { name: "Saved days" }));
    await user.click(within(list).getByRole("button", { name: "Finished to-dos" }));
    await waitFor(() => expect(shown()).toEqual(ids(THINGS.filter((e) => e.kind !== "fact" && e.state !== "done"))));
    expect(JSON.parse(window.localStorage.getItem("cockpit:schedule:hidden-calendars") ?? "[]")).toEqual(["kind:saved", "kind:done"]);
  });

  test("opens from a saved day what it was read from, and a day the person typed is a way to its page", async () => {
    const user = userEvent.setup();
    await open(view, THINGS, SOURCE);
    await user.click(pressed(/The plan renews/));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("renews on the 26th")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(pressed(/The plan renews/)).toHaveFocus());
    const typed = pressed(/The lease ends/);
    if (typed.tagName === "A") expect(typed).toHaveAttribute("href", expect.stringContaining("FACT-9"));
    else {
      await user.click(typed);
      await waitFor(() => expect(window.location.hash).toContain("FACT-9"));
    }
  });
});

test("Showing is not drawn when there is nothing to choose: one calendar and to-dos of the person's own", async () => {
  await open("week", THINGS.filter((e) => e.title === "Standup" || e.title === "Send the figures"));
  expect(screen.queryByRole("button", { name: /^Showing: / })).toBeNull();
});

test("a saved day whose message can't be read says so in the dialog, never an empty one", async () => {
  const user = userEvent.setup();
  await open("week");
  await user.click(pressed(/The plan renews/));
  const dialog = await screen.findByRole("dialog");
  await waitFor(() => expect(dialog.textContent).toMatch(/can't|isn't|not /i));
});

test("the Timeline's line names each kind it counts, saved days and target days too", async () => {
  await open("timeline");
  expect(document.querySelector("[data-timeline-count]")).toHaveTextContent("8 dated things in these 10 weeks: entries, to-dos, target days, and saved days");
  cleanup();
  await open("timeline", THINGS.filter((e) => e.title === "The lease ends"));
  expect(document.querySelector("[data-timeline-count]")).toHaveTextContent("1 dated thing in these 10 weeks: a saved day");
});

test("an entry says where a to-do stands and whose it is, and only an open one can be ticked", async () => {
  await open("week");
  const said = (title: RegExp) => pressed(title).textContent;
  expect(said(/Send the figures/)).toMatch(/^Due: Send the figures/);
  expect(said(/Send the drawings/)).toMatch(/^Due: Send the drawings \(Gideon\)/);
  expect(said(/Pay the deposit/)).toMatch(/^Done: Pay the deposit/);
  expect(pressed(/Pay the deposit/).closest("[data-due-row]")).toBeNull();
  expect(pressed(/Send the figures/).closest("[data-due-row]")).not.toBeNull();
});
