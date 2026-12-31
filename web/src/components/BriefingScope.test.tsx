import "@testing-library/jest-dom/vitest";
import { act, screen } from "@testing-library/react";
import type { S } from "../lib/api";
import { setSideChoice } from "../lib/sides";
import { fakeApi, renderApp, type Routes } from "../test-utils";
import { Briefing } from "./Briefing";

// The briefing for one side (design 6.32, 7.7; S-0932): with a side picked, the page asks the server for that side's brief
// alone, keeps each side's answer apart, and never draws another choice's answer, even one that arrives after the switch.
// A brief kept on screen for one side is dropped when the person picks another.

type Brief = S["BriefView"];
type Line = S["BriefLineView"];

const SIDE: S["SideView"] = { project: "PRJ-harbor", kind: "business", name: "Harborview", removable: false, filed: 0 };
const OTHER: S["SideView"] = { project: "PRJ-maple", kind: "business", name: "Maple Bindery", removable: false, filed: 0 };
const project = (id: string, name: string) => ({ id, name, aliases: [], ext: {}, links: [], tags: [], roles: [], log: [], content_levels: [] });

const line = (over: Partial<Line> & Pick<Line, "key" | "kind">): Line => ({ ready: false, you: false, closed: false, on_today_line: false, statement: "confirmed", related: [], ...over });
const source = (over: Partial<S["BriefSourceCoverageView"]> & Pick<S["BriefSourceCoverageView"], "source" | "label" | "status">): S["BriefSourceCoverageView"] => ({ last_checked_at: null, unprocessed: 0, tied_older: 0, ...over });

const moved = (id: string, title: string): Line =>
  line({ key: `invitation:${id}:moved`, kind: "invitation", change: "moved", text: title, day: "2026-10-20", at: "15:00", from_day: "2026-10-20", from_at: "10:00", link: { kind: "event", id } });
const brief = (over: Partial<Brief>): Brief => ({
  form: "morning",
  day: "2026-10-20",
  forms: ["morning"],
  sections: [],
  quiet: false,
  afternoon_from_hour: 12, evening_from: "17:00",
  on_today: 0,
  prepared_at: "2026-10-20T08:45:00-04:00",
  revision: "r",
  ...over,
});
const MAIL = source({ source: "SRC-mail", label: "Work mail", status: "current", last_checked_at: "2026-10-20T08:42:00-04:00" });
const HOME_CALENDAR = source({ source: "SRC-cal", label: "Home calendar", status: "waiting", last_checked_at: "2026-10-19T16:40:00-04:00" });
// The whole picture: another side's change and its waiting calendar.
const EVERYTHING = brief({
  sections: [{ key: "changed", lines: [moved("EVT-other", "Everything-only change"), moved("EVT-own", "Own change")], more: 0 }],
  coverage: { state: "preparing", sources: [MAIL, HOME_CALENDAR], gaps: ["SRC-cal"], checked_by: HOME_CALENDAR.last_checked_at, unprocessed: 0, new_unprocessed: 0 },
  revision: "all",
});
// The side's own brief: its own change and its own source.
const OWN = brief({
  sections: [{ key: "changed", lines: [moved("EVT-own", "Own change")], more: 0 }],
  coverage: { state: "ready", sources: [MAIL], gaps: [], checked_by: MAIL.last_checked_at, unprocessed: 0, new_unprocessed: 0 },
  revision: "own",
});

function page(extra: Routes) {
  const sides = [SIDE, OTHER];
  const calls = fakeApi({
    "GET today/queue": () => [],
    "GET setup/business": () => ({ business: true, name: SIDE.name, personal: "PRJ-personal", sides, chosen: null }),
    "GET projects": () => [project("PRJ-personal", "Personal"), ...sides.map((s) => project(s.project, s.name))],
    "GET views": () => [],
    ...extra,
  });
  renderApp(<Briefing onBack={vi.fn()} onOpenRecord={vi.fn()} onOpenView={vi.fn()} onOpenLine={vi.fn()} />);
  return calls;
}

const nothingFromEverything = () => {
  expect(screen.queryByText(/Everything-only change/)).toBeNull();
  expect(screen.queryByText(/Home calendar/)).toBeNull();
};

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-10-20T14:00:00Z") });
  setSideChoice("all");
});
afterEach(() => {
  vi.useRealTimers();
  setSideChoice("all");
});

test("under a side only that side's brief is drawn, even when the older Everything answer arrives last", async () => {
  let releaseEverything: (b: Brief) => void = () => undefined;
  let releaseSide: (b: Brief) => void = () => undefined;
  const slowEverything = new Promise<Brief>((resolve) => (releaseEverything = resolve));
  const slowSide = new Promise<Brief>((resolve) => (releaseSide = resolve));
  const calls = page({ "GET brief": () => slowEverything, [`GET brief?side=${SIDE.project}`]: () => slowSide });
  // The Everything answer has not come; the person picks side A.
  await act(async () => setSideChoice(SIDE.project));
  nothingFromEverything();
  // A's answer comes first: only A's brief shows.
  await act(async () => releaseSide(OWN));
  expect(await screen.findByText(/Own change/)).toBeInTheDocument();
  nothingFromEverything();
  // The older Everything answer arrives last: it is not drawn under A.
  await act(async () => releaseEverything(EVERYTHING));
  await act(async () => undefined);
  nothingFromEverything();
  expect(screen.getAllByText(/Own change/)).toHaveLength(1);
  expect(calls.some((c) => c.route === `GET brief?side=${SIDE.project}`)).toBe(true);
});

test("a brief kept on screen under Everything is dropped when the person picks a side, and the side's own brief takes its place", async () => {
  let releaseSide: (b: Brief) => void = () => undefined;
  const slowSide = new Promise<Brief>((resolve) => (releaseSide = resolve));
  // The page keeps the form it opened with, so the side's brief is asked for in that form.
  page({ "GET brief": () => EVERYTHING, [`GET brief?form=morning&side=${SIDE.project}`]: () => slowSide });
  // Under Everything the whole picture shows, the other side's change and its waiting calendar included.
  expect(await screen.findByText(/Everything-only change/)).toBeInTheDocument();
  expect(screen.getAllByText(/Home calendar/).length).toBeGreaterThan(0);
  // Picking side A drops what was kept for Everything at once, before A's answer comes.
  await act(async () => setSideChoice(SIDE.project));
  nothingFromEverything();
  await act(async () => releaseSide(OWN));
  expect(await screen.findByText(/Own change/)).toBeInTheDocument();
  nothingFromEverything();
});

test("the Monday briefing of a side with no goals shows its week ahead and never says nothing is due", async () => {
  const week: S["WeekAheadView"] = {
    first: "2026-10-19",
    last: "2026-10-25",
    state: "rules",
    sentence: null,
    rows: [{ from_day: "2026-10-21", to_day: null, words: "The own parcel arrives", kind: "delivery", link: { kind: "event", id: "EVT-1" }, side: SIDE.project }],
    read_again: true,
    days_off: [],
    working_days: 4,
  };
  const monday: Brief = { ...OWN, form: "monday", sections: [], goals: null, message: null };
  page({ "GET brief": () => monday, [`GET brief?side=${SIDE.project}`]: () => monday, "GET week-ahead": () => week, "GET today/agenda": () => [] });
  await act(async () => setSideChoice(SIDE.project));
  expect(await screen.findByText("The own parcel arrives")).toBeInTheDocument();
  expect(document.querySelector("[data-briefing-quiet]")).toBeNull();
});
