import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { setSideChoice } from "../lib/sides";
import { fakeApi, renderApp } from "../test-utils";
import { BriefCard } from "./BriefCard";
import { Briefing } from "./Briefing";
import { useThisWeekCard } from "./ThisWeekCard";

// The week's goals under one side (design 6.32, 7.7; S-0932): confirming or changing the goals replaces the whole week's
// list, and one side's brief holds only that side's part of it. Under a side, Today's brief card, the rail's This week
// card and the briefing page show that side's goals read-only, with the way to All, and never send the part as the whole. Under All both still confirm
// and change the whole list.

type Brief = S["BriefView"];
type Goals = S["BriefGoalsView"];

const JOB: S["SideView"] = { project: "PRJ-job", kind: "job", name: "Weekday job", removable: false, filed: 0 };
const project = (id: string, name: string) => ({ id, name, aliases: [], ext: {}, links: [], tags: [], roles: [], log: [], content_levels: [] });

const JOB_GOAL = "Ship the catalogue";
const PERSONAL_GOAL = "Book the plumber";
const TYPED_GOAL = "Clear the inbox";
const WHOLE_LIST = [JOB_GOAL, PERSONAL_GOAL, TYPED_GOAL];

const goals = (over: Partial<Goals>): Goals => ({
  first: "2026-10-19",
  last: "2026-10-23",
  confirmed: true,
  goals: [],
  proposed: [],
  proposed_sides: [],
  fewest: 1,
  most: 5,
  offer: "none",
  can_offer: false,
  editable: true,
  ...over,
});
const monday = (g: Goals, revision: string): Brief => ({
  form: "monday",
  day: "2026-10-19",
  forms: ["monday"],
  sections: [],
  quiet: false,
  afternoon_from_hour: 12,
  on_today: 0,
  prepared_at: "2026-10-19T08:45:00-04:00",
  revision,
  goals: g,
});

// The two shapes the goals come in: the person's own confirmed list (a job goal, a Personal goal and one they typed, on
// no side), and the assistant's offer before it is confirmed. In each, the job's brief holds the job's goal alone.
const SHAPES = {
  confirmed: {
    whole: goals({ confirmed: true, goals: WHOLE_LIST }),
    job: goals({ confirmed: true, goals: [JOB_GOAL], editable: false }),
    send: "Change goals",
  },
  offered: {
    whole: goals({ confirmed: false, offer: "offered", proposed: WHOLE_LIST, proposed_sides: [JOB.project, "PRJ-personal", null] }),
    job: goals({ confirmed: false, offer: "offered", proposed: [JOB_GOAL], proposed_sides: [JOB.project], editable: false }),
    send: "Confirm these goals",
  },
} as const;

const WEEK: S["WeekAheadView"] = { first: "2026-10-19", last: "2026-10-23", state: "empty", sentence: null, rows: [], read_again: true, days_off: [], working_days: 5 };
type Surface = "card" | "week" | "page";

/** The rail's This week card on its own. */
function Week() {
  return <>{useThisWeekCard(false).card}</>;
}

/** One surface, with the brief for every side, or the side's own brief when one is asked for. */
function surface(which: Surface, whole: Goals, job: Goals) {
  const calls = fakeApi({
    "GET brief": (_body: unknown, query: URLSearchParams) => (query.get("side") === JOB.project ? monday(job, "job") : monday(whole, "all")),
    "PUT brief/goals": (body: unknown) => ({ previous: [], goals: (body as { goals: string[] }).goals }),
    "GET week-ahead": () => WEEK,
    "GET today/queue": () => [],
    "GET setup/business": () => ({ business: true, name: JOB.name, personal: "PRJ-personal", sides: [JOB], chosen: null }),
    "GET projects": () => [project("PRJ-personal", "Personal"), project(JOB.project, JOB.name)],
    "GET views": () => [],
  } as never);
  if (which === "card") renderApp(<BriefCard workspace="ws" onOpenRecord={vi.fn()} />);
  else if (which === "week") renderApp(<Week />);
  else renderApp(<Briefing onBack={vi.fn()} onOpenRecord={vi.fn()} onOpenView={vi.fn()} onOpenLine={vi.fn()} />);
  return calls;
}

/** The goals block, with Today's card opened when it starts closed. */
async function goalsBlock(): Promise<HTMLElement> {
  return waitFor(() => {
    const toggle = document.querySelector<HTMLButtonElement>("[data-brief] h2 button[aria-controls], [data-brief-closed] h2 button[aria-controls]");
    if (toggle?.getAttribute("aria-expanded") === "false") fireEvent.click(toggle);
    const block = document.querySelector<HTMLElement>('[data-block="goals"]');
    if (!block) throw new Error("The goals have not loaded");
    return block;
  });
}

const listed = (block: HTMLElement) => within(block).queryAllByRole("listitem").map((x) => x.textContent);
const puts = (calls: { route: string }[]) => calls.filter((c) => c.route === "PUT brief/goals");

beforeEach(() => {
  window.localStorage.clear();
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-10-19T13:00:00Z") });
  setSideChoice("all");
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  setSideChoice("all");
});

describe.each(["card", "week", "page"] as const)("the week's goals on %s", (which) => {
  for (const shape of Object.keys(SHAPES) as (keyof typeof SHAPES)[]) test(`${shape} goals are read-only under one side, and confirmed or changed whole under All`, async () => {
    const user = userEvent.setup();
    setSideChoice(JOB.project);
    const calls = surface(which, SHAPES[shape].whole, SHAPES[shape].job);
    // Under the job, only the job's goal shows, with no way to confirm, change, set or offer from here.
    let block = await goalsBlock();
    await waitFor(() => expect(listed(block)).toEqual([JOB_GOAL]));
    for (const name of ["Confirm these goals", "Change goals", "Set goals", "Confirm goals", "Offer goals"]) {
      expect(within(block).queryByRole("button", { name })).toBeNull();
    }
    expect(within(block).queryByRole("textbox")).toBeNull();
    expect(within(block).getByText(/Show all sides to confirm or change/)).toBeInTheDocument();
    expect(puts(calls)).toHaveLength(0);
    // The way to All: the whole list shows, and confirming or changing sends the whole list, never the job's part.
    await user.click(within(block).getByRole("button", { name: "Show all sides" }));
    await waitFor(async () => {
      block = await goalsBlock();
      expect(listed(block)).toEqual(WHOLE_LIST);
    });
    await user.click(within(block).getByRole("button", { name: SHAPES[shape].send }));
    if (shape === "confirmed") {
      expect(within(block).getAllByRole("textbox").map((x) => (x as HTMLInputElement).value)).toEqual(WHOLE_LIST);
      await user.click(within(block).getByRole("button", { name: "Confirm goals" }));
    }
    await waitFor(() => expect(puts(calls)).toHaveLength(1));
    expect((puts(calls)[0] as { body?: unknown }).body).toEqual({ goals: WHOLE_LIST, seen: SHAPES[shape].whole.goals, week: "2026-10-19" });
  });

  test("under one side the goals stay read-only even when the side's brief comes marked editable", async () => {
    // The choice alone keeps the part from being sent as the whole, whatever the answer says.
    setSideChoice(JOB.project);
    const calls = surface(which, SHAPES.confirmed.whole, { ...SHAPES.confirmed.job, editable: true });
    const block = await goalsBlock();
    await waitFor(() => expect(listed(block)).toEqual([JOB_GOAL]));
    expect(within(block).queryByRole("button", { name: "Change goals" })).toBeNull();
    expect(puts(calls)).toHaveLength(0);
  });
});
