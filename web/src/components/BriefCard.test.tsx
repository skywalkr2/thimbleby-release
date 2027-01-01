import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { S } from "../lib/api";
import { actFixture } from "../lib/acts-fixtures";
import { day, dayAndTime } from "../lib/dates";
import { takeFilters } from "../lib/open-items";
import { setSideChoice } from "../lib/sides";
import { fakeApi, Refuse, renderApp, type Routes, snapshotOf, statusFixture } from "../test-utils";

import { BriefCard, BriefLink, hasBrief, partOfToday } from "./BriefCard";

// The brief (design 6.32): the form that is due, as a card at the top of Today. Each section in order with its heading, a
// line worded from its kind, a line that waits for the person's yes titled as Today's own line is and opening it, an empty
// section left out, a quiet day as one line, the card closing for the day, the Monday form's goals and message.

type Brief = S["BriefView"];
type Line = S["BriefLineView"];
type Queue = S["QueueLineView"];

const line = (over: Partial<Line> & Pick<Line, "key" | "kind">): Line => ({ ready: false, you: false, closed: false, on_today_line: false, statement: "confirmed", ...over });
const queued = (over: Partial<Queue> & Pick<Queue, "key" | "kind" | "group">): Queue => ({ count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over });

// The morning form is named by the hour, so the tests run at nine in the morning unless one says otherwise.
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 9, 20, 9, 0) });
});
afterEach(() => {
  vi.useRealTimers();
  document.documentElement.removeAttribute("data-narrow");
});

const SENDER = "Mira Example";
const MORNING: Brief = {
  form: "morning",
  day: "2026-10-20",
  forms: ["morning"],
  quiet: false,
  afternoon_from_hour: 12, evening_from: "17:00",
  on_today: 0,
  revision: "r1",
  sections: [
    { key: "changed", more: 0, lines: [line({ key: "since:1", kind: "moved", text: "Send the draft", person_name: SENDER, change: "said", day: "2026-10-22" }), line({ key: "invitation:EVT-1:moved", kind: "invitation", change: "moved", text: "Print call", person_name: SENDER, day: "2026-10-23", at: "10:00", from_day: "2026-10-20", from_at: "14:00", link: { kind: "event", id: "EVT-1" } })] },
    {
      key: "risk",
      more: 0,
      lines: [
        line({ key: "own:ACT-1", kind: "own_due", text: "Send the estimate", state: "today", day: "2026-10-20", days: 0, at: "12:00", person_name: "Oren Example", link: { kind: "action", id: "ACT-1" } }),
        line({ key: "owed:ACT-2", kind: "owed_late", text: "the measurements", person_name: "Dev Example", day: "2026-10-19", days: 1, link: { kind: "action", id: "ACT-2" } }),
        line({ key: "clash:1:2", kind: "clash", text: "Call", other: "Dentist", minutes: 30, day: "2026-10-20", at: "10:30" }),
      ],
    },
    { key: "yes", more: 2, lines: [line({ key: "yes:nudge:PER-2", kind: "yes", change: "nudge", person: "PER-2", person_name: "Dev Example", queue: "nudge:PER-2", ready: true })] },
  ],
};
const NUDGE = queued({ key: "nudge:PER-2", group: "send", kind: "nudge", person: "PER-2", person_name: "Dev Example" });
const QUIET: Brief = { form: "morning", day: "2026-10-20", forms: ["morning"], quiet: true, afternoon_from_hour: 12, evening_from: "17:00", on_today: 0, revision: "r1", sections: [] };
const EVENING: Brief = {
  form: "evening",
  day: "2026-10-20",
  forms: ["evening"],
  quiet: false,
  afternoon_from_hour: 12, evening_from: "17:00",
  on_today: 0,
  revision: "r1",
  sections: [
    { key: "done", more: 0, lines: [line({ key: "done:ACT-1", kind: "done", text: "the proposal", you: true }), line({ key: "done:ACT-2", kind: "done", text: "two illustrations", person_name: "Dev Example", person: "PER-2" })] },
    { key: "moved", more: 0, lines: [line({ key: "moved:ACT-3", kind: "moved_ahead", text: "Edit the website", day: "2026-10-21" })] },
    { key: "carried", more: 0, lines: [line({ key: "carried:ACT-4", kind: "carried", text: "Print the estimate", day: "2026-10-20" })] },
    { key: "waiting", more: 0, lines: [line({ key: "waiting:ACT-5", kind: "waiting", text: "the measurements", person_name: "Dev Example", day: "2026-10-22" })] },
  ],
};
const GOALS_PROPOSED: S["BriefGoalsView"] = { first: "2026-10-19", last: "2026-10-23", confirmed: false, goals: [], proposed: ["Ship the proof", "Close the print order", "Plan the launch"], proposed_sides: [], fewest: 3, most: 5, offer: "offered", can_offer: false, editable: true };
const WEEK: S["WeekAheadView"] = {
  first: "2026-10-19",
  last: "2026-10-25",
  state: "read",
  sentence: "A light week with a parcel coming.",
  rows: [{ from_day: "2026-10-21", to_day: null, words: "A parcel of ink arrives", kind: "delivery", link: { kind: "event", id: "EVT-1" } }],
  read_again: true,
  days_off: [],
  working_days: 0,
};
const MONDAY: Brief = {
  form: "monday",
  revision: "r1",
  day: "2026-10-19",
  forms: ["monday", "morning"],
  quiet: false,
  afternoon_from_hour: 12, evening_from: "17:00",
  on_today: 2,
  sections: [
    { key: "yours", more: 0, lines: [line({ key: "week:ACT-1", kind: "week_promise", text: "Draft the proposal", state: "due", day: "2026-10-21", you: true, person_name: "Mira Example", link: { kind: "action", id: "ACT-1" } })] },
    { key: "owed", more: 0, lines: [line({ key: "week:ACT-2", kind: "week_promise", text: "the measurements", state: "overdue", day: "2026-10-18", person_name: "Dev Example" })] },
    { key: "send", more: 0, lines: [line({ key: "week:Q-1", kind: "send_question", text: "Which cover?", person_name: "Mira Example" })] },
  ],
  goals: GOALS_PROPOSED,
  message: { state: "none", to: [{ person: "PER-9", name: "Lena Example" }] },
};

async function show(brief: Brief, extra: Routes = {}, over: { unnamed?: boolean } = {}, whole = true, onOpenView?: (view: string) => void) {
  const calls = fakeApi({ "GET brief": () => brief, "GET today/queue": () => [NUDGE], ...extra });
  const onOpenRecord = vi.fn();
  const shown = renderApp(
    <>
      <BriefLink workspace="ws" />
      <BriefCard workspace="ws" onOpenRecord={onOpenRecord} onOpenView={onOpenView} />
    </>,
    {},
    over,
  );
  if (brief.form !== null && window.localStorage.getItem(`brief-closed:ws:${brief.form}:${brief.day}`) === null) {
    await waitFor(() => {
      const card = document.querySelector<HTMLElement>("[data-brief]");
      if (!card) throw new Error("The brief has not loaded");
    });
    // A test that isn't about how much the card holds sees every group and line.
    const more = whole ? screen.queryByRole("button", { name: /^Show \d+ more$/ }) : null;
    if (more) fireEvent.click(more);
  }
  return { calls, onOpenRecord, client: shown.client };
}

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
});
afterEach(() => cleanup());

/** The day's one sentence at the top of the card. */
const sentenceOf = () => document.querySelector<HTMLElement>("[data-brief-sentence]");
/** The week's message stands as one line; its words open under it. */
const readMessage = async (name: string | RegExp = "Read the draft") => fireEvent.click(await screen.findByRole("button", { name }));
const sectionsOf = () => Array.from(document.querySelectorAll<HTMLElement>("[data-section]"));
/** What stands beside a line's own words: its day, its side, and what else is said of it. */
const beside = (words: string | RegExp) => screen.getByText(words).closest("li")?.querySelector("[data-line-meta]")?.textContent ?? "";
const headings = () => sectionsOf().map((s) => within(s).getByRole("heading", { level: 3 }).textContent);

test("the morning brief has its groups in order with their headings, and a group with nothing is left out", async () => {
  await show({ ...MORNING, sections: MORNING.sections.filter((s) => s.key !== "changed") });
  expect(await screen.findByRole("heading", { level: 2, name: "Morning brief" })).toBeInTheDocument();
  expect(headings()).toEqual(["Watch out for", "Needs your yes"]);
  expect(screen.queryByRole("heading", { name: "Changed overnight" })).toBeNull();
});

test("every kind of line is worded from the sheet: one fact each, its day beside it, no status or progress", async () => {
  await show(MORNING);
  await screen.findByRole("heading", { level: 2, name: "Morning brief" });
  // What to watch out for is read before what changed.
  expect(headings()).toEqual(["Watch out for", "Changed overnight", "Needs your yes"]);
  // The first change is the day's one sentence, and the list under it doesn't say it again.
  expect(sentenceOf()).toHaveTextContent(`${SENDER} moved Send the draft to Thu, Oct 22.`);
  expect(screen.getAllByText(/moved Send the draft/)).toHaveLength(1);
  expect(screen.getByText(/Print call moved from Tue, Oct 20 2:00 PM to Fri, Oct 23 at 10:00 AM/)).toBeInTheDocument();
  expect(beside("Send the estimate")).toBe("Due today at 12:00 PM · for Oren Example");
  expect(beside("Dev Example: the measurements")).toBe("A day late");
  expect(beside("Call and Dentist overlap by 30 minutes")).toBe("Tue, Oct 20 at 10:30 AM");
  for (const part of [sentenceOf()!, ...sectionsOf()]) expect(part).not.toHaveTextContent(/done|progress|so far/i);
});

test("a detail from a mail is its own words with its day beside them, never quoted, and opens the page that holds what it rests on", async () => {
  const user = userEvent.setup();
  const fact = (id: string, text: string, detail: string, on: string | null = null) => line({ key: `fact:${id}`, kind: "fact", text, detail, day: on, link: { kind: "fact", id } });
  const { onOpenRecord } = await show({
    ...MORNING,
    sections: [
      {
        key: "changed",
        more: 0,
        lines: [
          fact("FACT-90", "The fair opens on Monday", "opens on Monday"),
          fact("FACT-91", "The studio renewal letter says Friday is the last day to cancel", "Friday 30 October is the last day to cancel"),
          fact("FACT-92", "Payment date 01/02/2027", "Payment date: 01/02/2027", "2027-01-02"),
        ],
      },
    ],
  });
  // The day's sentence says the first in its own words; the others are lines.
  await waitFor(() => expect(sectionsOf()).toHaveLength(1));
  expect(sentenceOf()).toHaveTextContent("The fair opens on Monday.");
  expect(sectionsOf()[0].textContent).not.toMatch(/[“”•…]|30 October/);
  expect(beside("Payment date")).toBe("Sat, Jan 2");
  await user.click(screen.getByRole("button", { name: "The studio renewal letter says Friday is the last day to cancel" }));
  expect(onOpenRecord).toHaveBeenCalledWith("fact", "FACT-91");
});

test("a requested action names who asked and opens the linked calendar entry", async () => {
  const user = userEvent.setup();
  const { onOpenRecord } = await show({
    ...MORNING,
    sections: [
      {
        key: "changed",
        more: 0,
        lines: [
          line({
            key: "requested:ACT-1",
            kind: "requested_action",
            text: "move your call to Friday at 10",
            person_name: SENDER,
            link: { kind: "event", id: "EVT-1" },
          }),
        ],
      },
    ],
  });
  // It is the first change of the day, so it is the sentence, and the sentence opens it.
  await user.click(await screen.findByRole("button", { name: `${SENDER} asked to move your call to Friday at 10.` }));
  expect(onOpenRecord).toHaveBeenCalledWith("event", "EVT-1");
});

test("a line that waits for the person's yes is titled as Today's own line and says a draft is ready, and a section says how many more", async () => {
  await show(MORNING);
  const yes = (await screen.findByText("Follow up with Dev Example")).closest("li");
  expect(yes).not.toBeNull();
  expect(within(yes as HTMLElement).getByText("draft ready")).toBeInTheDocument();
  expect(screen.getByText("And 2 more.")).toBeInTheDocument();
});

test("a line's own words open it: Today's own line for one that waits for a yes, its record for another", async () => {
  const user = userEvent.setup();
  const revealed = vi.fn((event: Event) => event.preventDefault());
  window.addEventListener("reveal-row", revealed);
  const { onOpenRecord } = await show(MORNING);
  await user.click(await screen.findByRole("button", { name: "Follow up with Dev Example" }));
  expect((revealed.mock.calls[0][0] as CustomEvent).detail).toEqual({ type: "line", id: "nudge:PER-2" });
  expect(onOpenRecord).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Send the estimate" }));
  expect(onOpenRecord).toHaveBeenCalledWith("action", "ACT-1");
  // A line about nothing that can be opened is words alone.
  expect(screen.queryByRole("button", { name: /^Call and Dentist overlap/ })).toBeNull();
  window.removeEventListener("reveal-row", revealed);
});

const COUNTED: Brief = {
  ...MORNING,
  sections: [
    {
      key: "today",
      more: 0,
      lines: [
        line({ key: "today:need", kind: "on_today", change: "need", count: 2, queue: "nudge:PER-2" }),
        line({ key: "today:late", kind: "on_today", change: "late", count: 1, queue: "overdue" }),
        line({ key: "today:clash", kind: "on_today", change: "clash", count: 1, queue: "clash:EVT-1:EVT-2:2026-10-20" }),
      ],
    },
    ...MORNING.sections.filter((section) => section.key === "changed"),
  ],
};

test("what is late and what clashes on Today is counted, never listed, last of the groups, and never how many things need you", async () => {
  const user = userEvent.setup();
  const revealed = vi.fn((event: Event) => event.preventDefault());
  window.addEventListener("reveal-row", revealed);
  await show(COUNTED);
  expect(await screen.findByRole("heading", { level: 3, name: "On Today" })).toBeInTheDocument();
  expect(headings()).toEqual(["Changed overnight", "On Today"]);
  expect(screen.queryByText(/things? needs? you/)).toBeNull();
  expect(screen.getByText("1 thing is late")).toBeInTheDocument();
  // No line of Today is written out again.
  expect(screen.queryByText(/Follow up with|overlap by|a day late/)).toBeNull();
  await user.click(screen.getByRole("button", { name: "1 clash today" }));
  expect((revealed.mock.calls[0][0] as CustomEvent).detail).toEqual({ type: "line", id: "clash:EVT-1:EVT-2:2026-10-20" });
  window.removeEventListener("reveal-row", revealed);
});

test("the morning brief tells the server it was shown, once", async () => {
  const seen = vi.fn(() => ({ ok: "seen" }));
  await show({ ...MORNING, day: "2026-10-21" }, { "POST brief/seen": seen });
  await screen.findByRole("heading", { level: 2, name: "Morning brief" });
  await waitFor(() => expect(seen).toHaveBeenCalledTimes(1));
  cleanup();
  await show({ ...MORNING, day: "2026-10-21" }, { "POST brief/seen": seen });
  await screen.findByRole("heading", { level: 2, name: "Morning brief" });
  expect(seen).toHaveBeenCalledTimes(1);
});

/** The card's own actions are in its menu, after its one primary: opens it and picks one. */
async function fromMenu(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.click(await screen.findByRole("button", { name: /^More actions for / }));
  await user.click(await screen.findByRole("menuitem", { name }));
}

test("the week's briefing is offered by a name that fits any day, and Not this week dismisses it with Undo", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET brief": () => ({ ...MORNING, forms: ["morning", "monday"] }),
    "GET today/queue": () => [NUDGE],
    "POST brief/weekly/dismiss": () => ({ ok: "dismissed" }),
    "POST brief/weekly/undismiss": () => ({ ok: "offered" }),
  });
  renderApp(<BriefCard workspace="ws" onOpenRecord={() => undefined} />);
  await user.click(await screen.findByRole("button", { name: /^More actions for / }));
  expect(screen.getByRole("menuitem", { name: "Show this week's briefing" })).toBeInTheDocument();
  await user.keyboard("{Escape}");
  expect(screen.queryByText(/Monday/)).toBeNull();
  await fromMenu(user, "Not this week");
  await waitFor(() => expect(calls.some((c) => c.route === "POST brief/weekly/dismiss")).toBe(true));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST brief/weekly/undismiss")).toBe(true));
});

test("no offer of the week's briefing when it is not among the forms due", async () => {
  await show(MORNING, {}, {}, true, vi.fn());
  await screen.findByRole("heading", { level: 2, name: "Morning brief" });
  await userEvent.setup().click(await screen.findByRole("button", { name: /^More actions for / }));
  expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Open the full briefing"]);
});

test("a quiet day is one line and no section", async () => {
  await show(QUIET);
  expect(await screen.findByText("Nothing needs you this morning.")).toBeInTheDocument();
  expect(sectionsOf()).toHaveLength(0);
});

test("nothing shows before the brief is due, or when it can't be read", async () => {
  await show({ ...QUIET, form: null, forms: [] });
  await waitFor(() => expect(document.querySelector("[data-brief]")).toBeNull());
  cleanup();
  fakeApi({ "GET brief": () => new Refuse(500, "no"), "GET today/queue": () => [] });
  renderApp(<BriefCard workspace="ws" onOpenRecord={() => undefined} />);
  await waitFor(() => expect(document.querySelector("[data-brief]")).toBeNull());
});

test("the evening wrap-up credits the work to whoever did it, and its quiet day is its own line", async () => {
  await show(EVENING);
  expect(await screen.findByRole("heading", { level: 2, name: "Evening wrap-up" })).toBeInTheDocument();
  expect(sentenceOf()).toHaveTextContent("2 things got done today, and 1 is still open.");
  expect(headings()).toEqual(["Still open", "Done today", "Still waiting on others", "Moved"]);
  expect(screen.getByText("the proposal")).toBeInTheDocument();
  expect(screen.getByText("Dev Example: two illustrations")).toBeInTheDocument();
  expect(beside("Edit the website")).toBe("Now due Wed, Oct 21");
  expect(beside("Print the estimate")).toBe("Was due today");
  expect(beside("Dev Example: the measurements")).toBe("Due Thu, Oct 22");
  cleanup();
  await show({ ...EVENING, quiet: true, sections: [] });
  expect(await screen.findByText("Nothing carries over to tomorrow.")).toBeInTheDocument();
});

test("the wrap-up's count of the person's overdue to-dos opens the to-dos list on theirs that are overdue", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET brief": () => ({ ...EVENING, sections: [{ key: "carried", more: 0, lines: [line({ key: "carried_late", kind: "carried_late", person: "P-1", you: true, count: 2 })] }] }), "GET today/queue": () => [] });
  const onOpenView = vi.fn();
  renderApp(<BriefCard workspace="ws" onOpenRecord={vi.fn()} onOpenView={onOpenView} />);
  await user.click(await screen.findByRole("button", { name: "2 of your to-dos are overdue" }));
  expect(screen.queryByText("Nothing carries over to tomorrow.")).toBeNull();
  expect(onOpenView).toHaveBeenCalledWith("work/open");
  expect(takeFilters()).toEqual({ project: "", person: "P-1", state: "overdue" });
});

test("Done reading closes the card for that day only: nothing is drawn, its name is a link, and nothing is recorded", async () => {
  const user = userEvent.setup();
  const { calls } = await show(MORNING);
  expect(document.querySelector("[data-brief-link]")).toBeNull();
  await user.click(await screen.findByRole("button", { name: "Done reading" }));
  expect(document.querySelector("[data-brief]")).toBeNull();
  expect(screen.getByRole("button", { name: "Morning brief" })).toHaveAttribute("data-brief-link", "morning");
  expect(window.localStorage.getItem("brief-closed:ws:morning:2026-10-20")).toBe("1");
  expect(calls.filter((c) => (c.route.startsWith("POST") || c.route.startsWith("PUT")) && c.route !== "POST brief/seen")).toEqual([]);
  cleanup();
  await show(MORNING);
  expect(await screen.findByRole("button", { name: "Morning brief" })).toHaveAttribute("data-brief-link", "morning");
  expect(document.querySelector("[data-brief]")).toBeNull();
  cleanup();
  await show({ ...MORNING, day: "2026-10-21" });
  expect(await screen.findByRole("heading", { level: 2, name: "Morning brief" })).toBeInTheDocument();
  cleanup();
  await show({ ...EVENING });
  expect(await screen.findByRole("heading", { level: 2, name: "Evening wrap-up" })).toBeInTheDocument();
});

test("there is no way back to a brief that isn't there: none due, or one with nothing in it that was never closed", async () => {
  for (const brief of [{ ...QUIET, form: null, forms: [] }, QUIET]) {
    const calls = (await show(brief as Brief)).calls;
    await waitFor(() => expect(calls.some((c) => c.route === "GET brief")).toBe(true));
    expect(document.querySelector("[data-brief-link]")).toBeNull();
    expect(hasBrief(brief as Brief, "ws")).toBe(false);
    cleanup();
  }
});

test("after Done reading the way back stays when the last thing in the brief is finished, and the card says so (S-3177)", async () => {
  const user = userEvent.setup();
  await show(told(owed(1)));
  await user.click(await screen.findByRole("button", { name: "Done reading" }));
  cleanup();
  const over = told(owed(1, { closed: true }));
  await show(over);
  await user.click(await screen.findByRole("button", { name: "Morning brief" }));
  expect(hasBrief(over, "ws")).toBe(true);
  expect(sentenceOf()).toHaveTextContent("Everything this brief told you about is finished.");
});

test("the morning form is named by the time of day: Morning brief before noon, Afternoon brief after", async () => {
  vi.setSystemTime(new Date(2026, 9, 20, 14, 30));
  {
    await show(MORNING);
    expect(await screen.findByRole("heading", { level: 2, name: "Afternoon brief" })).toBeInTheDocument();
    cleanup();
    vi.setSystemTime(new Date(2026, 9, 20, 9, 0));
    await show(MORNING);
    expect(await screen.findByRole("heading", { level: 2, name: "Morning brief" })).toBeInTheDocument();
    cleanup();
    vi.setSystemTime(new Date(2026, 9, 20, 14, 30));
    await show({ ...MORNING, afternoon_from_hour: 15, evening_from: "17:00" });
    expect(await screen.findByRole("heading", { level: 2, name: "Morning brief" })).toBeInTheDocument();
  }
});

test("Changed overnight stands only in the morning's brief: the same lines are What changed once it is the afternoon's (S-3204)", async () => {
  await show(MORNING);
  expect(await screen.findByRole("heading", { name: "Changed overnight" })).toBeInTheDocument();
  cleanup();
  vi.setSystemTime(new Date(2026, 9, 20, 15, 0));
  await show(MORNING);
  expect(await screen.findByRole("heading", { name: "What changed" })).toBeInTheDocument();
  expect(screen.queryByText(/overnight/)).toBeNull();
});

test("the greeting goes by the same clock as the brief: its own evening time, and the form that is due while it is still shown (S-3204)", () => {
  const at = (hour: number, minute = 0) => new Date(2026, 9, 20, hour, minute);
  expect(partOfToday(MORNING, at(9))).toBe("morning");
  expect(partOfToday(MORNING, at(16, 59))).toBe("afternoon");
  expect(partOfToday(EVENING, at(17))).toBe("evening");
  // The brief on screen is a minute behind the clock, or a minute ahead of it: the greeting says what the brief is called.
  expect(partOfToday(MORNING, at(17, 1))).toBe("afternoon");
  expect(partOfToday(EVENING, at(16, 59))).toBe("evening");
  // With none due, or one left from yesterday, the clock says, by the person's own times.
  const none: Brief = { ...QUIET, form: null, evening_from: "19:30" };
  expect(partOfToday(none, at(19))).toBe("afternoon");
  expect(partOfToday(none, at(19, 30))).toBe("evening");
  expect(partOfToday({ ...EVENING, day: "2026-10-19" }, at(8))).toBe("morning");
  expect(partOfToday(undefined, at(17))).toBe("evening");
});

test("closing the card has Undo, and the link with its name brings it back with the cursor on its heading", async () => {
  const user = userEvent.setup();
  await show(MORNING);
  await user.click(await screen.findByRole("button", { name: "Done reading" }));
  expect(document.querySelector("[data-brief]")).toBeNull();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  expect(await screen.findByRole("heading", { level: 2, name: "Morning brief" })).toBeInTheDocument();
  expect(window.localStorage.getItem("brief-closed:ws:morning:2026-10-20")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Done reading" }));
  await user.click(await screen.findByRole("button", { name: "Morning brief" }));
  const back = await screen.findByRole("heading", { level: 2, name: "Morning brief" });
  await waitFor(() => expect(back).toHaveFocus());
  expect(document.querySelector("[data-brief-link]")).toBeNull();
  expect(window.localStorage.getItem("brief-closed:ws:morning:2026-10-20")).toBeNull();
});

test("Done reading on another form closes the one that is due too, and Undo brings back the form that was shown", async () => {
  const user = userEvent.setup();
  await show({ ...MONDAY }, { "GET brief?form=morning": () => ({ ...MORNING, day: MONDAY.day, forms: ["monday", "morning"] }) });
  await fromMenu(user, "Show the morning brief");
  await screen.findByRole("heading", { level: 2, name: "Morning brief" });
  await user.click(screen.getByRole("button", { name: "Done reading" }));
  expect(document.querySelector("[data-brief]")).toBeNull();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  expect(await screen.findByRole("heading", { level: 2, name: "Morning brief" })).toBeInTheDocument();
});

test("on a quiet day the menu offers no other forms, and on a day with something in it it does", async () => {
  const user = userEvent.setup();
  const forms: Brief["forms"] = ["morning", "evening", "monday"];
  const menu = async () => {
    await user.click(await screen.findByRole("button", { name: /^More actions for / }));
    return screen.getAllByRole("menuitem").map((item) => item.textContent);
  };
  await show({ ...QUIET, forms, message: { state: "none", to: [{ person: "PER-9", name: "Lena Example" }] } }, {}, {}, true, vi.fn());
  expect(await menu()).toEqual(["Open the full briefing"]);
  expect(screen.queryByRole("menuitem", { name: /^Close/ })).toBeNull();
  await user.keyboard("{Escape}");
  cleanup();
  await show({ ...MORNING, forms }, {}, {}, true, vi.fn());
  expect(await menu()).toEqual(["Open the full briefing", "Show the evening wrap-up", "Show this week's briefing", "Not this week"]);
});

test("another form that is due can be shown from the card", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "GET brief": () => MONDAY, "GET brief?form=morning": () => ({ ...MORNING, forms: ["monday", "morning"] }), "GET today/queue": () => [NUDGE] });
  renderApp(<BriefCard workspace="ws" onOpenRecord={() => undefined} />);
  expect(await screen.findByRole("heading", { level: 2, name: "This week's briefing" })).toBeInTheDocument();
  await fromMenu(user, "Show the morning brief");
  expect(await screen.findByRole("heading", { level: 2, name: "Morning brief" })).toBeInTheDocument();
  expect(calls.some((c) => c.route === "GET brief?form=morning")).toBe(true);
  await user.click(screen.getByRole("button", { name: /^More actions for / }));
  expect(screen.getByRole("menuitem", { name: "Show this week's briefing" })).toBeInTheDocument();
});

test("the week's briefing opens on the assistant's sentence and lists the week as lines, with no card inside the card", async () => {
  await show({ ...MONDAY, on_today: 0 }, { "GET week-ahead": () => WEEK });
  expect(await screen.findByRole("heading", { level: 2, name: "This week's briefing" })).toBeInTheDocument();
  await waitFor(() => expect(sentenceOf()).toHaveTextContent("A light week with a parcel coming."));
  expect(headings()).toEqual(["This week's goals", "The week ahead", "Message to Lena Example"]);
  expect(beside("A parcel of ink arrives")).toBe("Wed, Oct 21");
  expect(screen.getByRole("link", { name: "A parcel of ink arrives" })).toHaveAttribute("href", expect.stringContaining("EVT-1"));
  expect(document.querySelector("[data-brief] section, [data-brief] [aria-labelledby=week-ahead-title]")).toBeNull();
});

test("a row of the week for a to-do that is finished already is not drawn, and one finished while the week is read is marked", async () => {
  const task = (n: number) => ({ from_day: `2026-10-2${n}`, to_day: null, words: `Print sheet ${n}`, kind: "task" as const, link: { kind: "action", id: `ACT-${n}` } });
  let closed: Record<string, string> = { "ACT-1": "done" };
  const { client } = await show(MONDAY, { "GET week-ahead": () => ({ ...WEEK, rows: [task(1), task(2)] }), "GET brief/closed?todo=ACT-1&todo=ACT-2": () => ({ closed }), "GET brief/closed?todo=ACT-2": () => ({ closed }) });
  await screen.findByText("Print sheet 2");
  await waitFor(() => expect(screen.queryByText("Print sheet 1")).toBeNull());
  await waitFor(() => expect(client.isFetching()).toBe(0));
  expect(document.querySelector("[data-over-mark]")).toBeNull();
  closed = { "ACT-1": "done", "ACT-2": "done" };
  await client.invalidateQueries({ queryKey: ["brief"] });
  await waitFor(() => expect(screen.getByText("Print sheet 2").closest("li")?.querySelector("[data-over-mark]")).toHaveTextContent("Done"));
});

test("the week's rows open as five lines, the days off stand in for a sentence the week has none of, and reading it again is in the menu", async () => {
  const user = userEvent.setup();
  const rows = Array.from({ length: 8 }, (_, n) => ({ ...WEEK.rows[0], from_day: `2026-10-2${n % 4}`, words: `Parcel ${n}`, link: { kind: "event", id: `EVT-${n + 10}` } }));
  const week: S["WeekAheadView"] = { ...WEEK, sentence: "", rows: rows.slice(0, 3), more: rows.slice(3), days_off: [{ day: "2026-10-23", reason: "Harvest day" }], working_days: 4 };
  const { calls } = await show({ ...MONDAY, message: null }, { "GET week-ahead": () => week, "POST week-ahead": () => ({ request: "REQ-1" }) }, {}, false);
  const lines = () => document.querySelectorAll("[data-section=week] li");
  await waitFor(() => expect(lines()).toHaveLength(5));
  expect(sentenceOf()?.textContent).toMatch(/Harvest day/);
  await user.click(screen.getByRole("button", { name: "Show 3 more" }));
  expect(lines()).toHaveLength(8);
  await fromMenu(user, "Ask Helper again");
  await waitFor(() => expect(calls.some((c) => c.route.startsWith("POST week-ahead"))).toBe(true));
});

test("a proposed goal taken from a to-do's own words shows its year-month-day as a date reads", async () => {
  await show({ ...MONDAY, goals: { ...GOALS_PROPOSED, proposed: ["Send the headcount by 2026-10-21.", "Ship the proof", "Plan the launch"] } });
  const block = (await screen.findByRole("heading", { name: "This week's goals" })).closest("[data-section]") as HTMLElement;
  expect(block.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}/);
  expect(within(block).getAllByRole("listitem")[0].textContent).toMatch(/^Send the headcount by \w{3}, \w{3} 21\.$/);
});

test("under a side's filter the proposed goals are only that side's and those on no side", async () => {
  const sides: S["SideView"][] = [
    { project: "PRJ-first", kind: "business", name: "Orchard Press", removable: false, filed: 0 },
    { project: "PRJ-second", kind: "job", name: "Lantern Works", removable: false, filed: 0 },
  ];
  setSideChoice("PRJ-first");
  const goals = { ...GOALS_PROPOSED, proposed: ["Print the proofs", "Pay the venue deposit", "Renew the passport"], proposed_sides: ["PRJ-first", "PRJ-second", null] };
  await show({ ...MONDAY, goals }, { "GET setup/business": () => ({ business: true, name: "Orchard Press", personal: "PRJ-personal", sides, chosen: "work" }) });
  const block = (await screen.findByRole("heading", { name: "This week's goals" })).closest("[data-section]") as HTMLElement;
  await waitFor(() => expect(within(block).getAllByRole("listitem").map((x) => x.textContent)).toEqual(["Print the proofs", "Renew the passport"]));
  setSideChoice("all");
});

test("the proposed goals are confirmed as they are in one press, and Undo sends back what they replaced", async () => {
  const user = userEvent.setup();
  const calls = (await show(MONDAY, { "PUT brief/goals": (body: unknown) => ({ previous: [], goals: (body as { goals: string[] }).goals }) })).calls;
  const block = (await screen.findByRole("heading", { name: "This week's goals" })).closest("[data-section]") as HTMLElement;
  expect(within(block).getAllByRole("listitem").map((x) => x.textContent)).toEqual(GOALS_PROPOSED.proposed);
  await user.click(within(block).getByRole("button", { name: "Confirm these goals" }));
  await waitFor(() => expect(calls.find((c) => c.route === "PUT brief/goals")?.body).toEqual({ goals: GOALS_PROPOSED.proposed, seen: [], week: GOALS_PROPOSED.first }));
  expect(await screen.findByText("The goals for the week are kept.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "PUT brief/goals")).toHaveLength(2));
  expect(calls.filter((c) => c.route === "PUT brief/goals")[1].body).toEqual({ goals: [], seen: GOALS_PROPOSED.proposed, week: GOALS_PROPOSED.first });
});

test("changing the goals puts the cursor in the first field, drops and adds rows within the most, and keeps what was typed", async () => {
  const user = userEvent.setup();
  const calls = (await show(MONDAY, { "PUT brief/goals": (body: unknown) => ({ previous: [], goals: (body as { goals: string[] }).goals }) })).calls;
  await user.click(await screen.findByRole("button", { name: "Change" }));
  const first = screen.getByRole("textbox", { name: "Goal 1" });
  await waitFor(() => expect(first).toHaveFocus());
  await user.clear(first);
  await user.type(first, "Ship the proofs");
  await user.click(screen.getByRole("button", { name: "Drop goal 3" }));
  await user.click(screen.getByRole("button", { name: "Add a goal" }));
  await user.type(screen.getByRole("textbox", { name: "Goal 3" }), "Call the printer");
  await user.click(screen.getByRole("button", { name: "Confirm goals" }));
  await waitFor(() => expect(calls.find((c) => c.route === "PUT brief/goals")?.body).toEqual({ goals: ["Ship the proofs", "Close the print order", "Call the printer"], seen: [], week: GOALS_PROPOSED.first }));
});

test("one goal is enough: the card's words fit one, and it is confirmed in one press", async () => {
  const user = userEvent.setup();
  const one = { ...GOALS_PROPOSED, proposed: ["Ship the proof"], fewest: 1 };
  const calls = (await show({ ...MONDAY, goals: one }, { "PUT brief/goals": (body: unknown) => ({ previous: [], goals: (body as { goals: string[] }).goals }) })).calls;
  expect(await screen.findByRole("button", { name: "Confirm this goal" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Change" }));
  expect(screen.getByText("One goal is enough. You can keep up to 5.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Drop goal 1" }));
  await user.click(screen.getByRole("button", { name: "Confirm goals" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Give at least one goal, or cancel.");
  expect(calls.some((c) => c.route === "PUT brief/goals")).toBe(false);
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await user.click(screen.getByRole("button", { name: "Confirm this goal" }));
  await waitFor(() => expect(calls.find((c) => c.route === "PUT brief/goals")?.body).toEqual({ goals: ["Ship the proof"], seen: [], week: GOALS_PROPOSED.first }));
  expect(await screen.findByText("The goal for the week is kept.")).toBeInTheDocument();
});

test("the Monday card is drawn for a side with no goals, shows the week ahead and never says nothing is due", async () => {
  await show({ ...MONDAY, quiet: true, on_today: 0, goals: null, message: null, sections: [] }, { "GET week-ahead": () => WEEK });
  expect(document.querySelector('[data-brief="monday"]')).not.toBeNull();
  expect(await screen.findByText("A parcel of ink arrives")).toBeInTheDocument();
  expect(screen.queryByText(/Nothing is due/)).toBeNull();
});

test("a meeting that repeats is one line: new with its first date, moved with its later dates, and called off with how many", async () => {
  const repeats = (change: string, over: Partial<ReturnType<typeof line>> = {}) => line({ key: `invitation:EVT-1:${change}`, kind: "invitation", change, state: "series", text: "Harbor review", day: "2026-10-26", link: { kind: "event", id: "EVT-1" }, ...over });
  const lines = [
    repeats("moved", { at: "14:00", from_day: "2026-10-26", from_at: "09:00", count: 9 }),
    repeats("cancelled", { at: "09:00", count: 9 }),
    repeats("restored", { at: "09:00", count: 2 }),
    repeats("location_changed", { detail: "Room 2", count: 9 }),
    repeats("new", { at: "09:00", person_name: SENDER }),
  ];
  await show({ ...QUIET, quiet: false, coverage: READY, sections: [{ key: "changed", more: 0, lines }] });
  const said = () => document.querySelector("[data-brief]")?.textContent ?? "";
  await waitFor(() => expect(said()).toContain(`${SENDER} invited you to Harbor review, which repeats, starting Mon, Oct 26 at 9:00 AM`));
  expect(said()).toContain("Harbor review moved from 9:00 AM to 2:00 PM, and later dates too");
  expect(said()).toContain("9 dates of Harbor review were cancelled, the first on Mon, Oct 26");
  expect(said()).toContain("2 dates of Harbor review are back on, the first on Mon, Oct 26");
  expect(said()).toContain("Harbor review on Mon, Oct 26 is now at Room 2, and later dates too");
});

test("a date added to a meeting, one that starts repeating and a move to two days of the week say so", async () => {
  const of = (change: string, over: Partial<ReturnType<typeof line>> = {}) => line({ key: `invitation:EVT-1:${change}`, kind: "invitation", change, state: "series", text: "Harbor review", day: "2026-10-28", at: "09:00", link: { kind: "event", id: "EVT-1" }, ...over });
  const lines = [
    of("moved", { day: "2026-10-27", from_day: "2026-10-26", from_at: "09:00", count: 9, also: [{ day: "2026-10-29", at: "09:00" }] }),
    of("added"),
    of("added", { key: "one", state: null, at: null, text: "Dock walk" }),
    of("repeats", { text: "Supplier call", also: [{ day: "2026-10-30", at: "14:00" }] }),
  ];
  await show({ ...QUIET, quiet: false, coverage: READY, sections: [{ key: "changed", more: 0, lines }] });
  const said = () => document.querySelector("[data-brief]")?.textContent ?? "";
  await waitFor(() => expect(said()).toContain("also on Thu, Oct 29, and later dates too"));
  expect(said()).toContain("Harbor review has another date: Wed, Oct 28 at 9:00 AM, and later dates too");
  expect(said()).toContain("Dock walk has another date: Wed, Oct 28");
  expect(said()).toContain("Supplier call now repeats: next on Wed, Oct 28 at 9:00 AM, also on Fri, Oct 30 at 2:00 PM, and later dates too");
});

test("fewer goals than the fewest are not sent, and the reason is said", async () => {
  const user = userEvent.setup();
  const calls = (await show(MONDAY)).calls;
  await user.click(await screen.findByRole("button", { name: "Change" }));
  await user.click(screen.getByRole("button", { name: "Drop goal 3" }));
  await user.click(screen.getByRole("button", { name: "Confirm goals" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Give at least 3 goals, or cancel.");
  expect(calls.some((c) => c.route === "PUT brief/goals")).toBe(false);
});

test("a week with no goals to propose offers to set them, and confirmed goals are the list with its one button", async () => {
  const user = userEvent.setup();
  await show({ ...MONDAY, goals: { ...GOALS_PROPOSED, proposed: [] } });
  const block = (await screen.findByRole("heading", { name: "This week's goals" })).closest("[data-section]") as HTMLElement;
  expect(within(block).queryByRole("button", { name: "Confirm these goals" })).toBeNull();
  await user.click(within(block).getByRole("button", { name: "Set goals" }));
  expect(screen.getByRole("textbox", { name: "Goal 1" })).toHaveValue("");
  cleanup();
  await show({ ...MONDAY, goals: { ...GOALS_PROPOSED, confirmed: true, goals: ["One", "Two", "Three"], proposed: [] } });
  const kept = (await screen.findByRole("heading", { name: "This week's goals" })).closest("[data-section]") as HTMLElement;
  expect(within(kept).getAllByRole("listitem").map((x) => x.textContent)).toEqual(["One", "Two", "Three"]);
  expect(within(kept).getAllByRole("button").map((x) => x.textContent)).toEqual(["Change"]);
  expect(screen.queryByRole("button", { name: "Confirm these goals" })).toBeNull();
});

test("a goal whose to-do moved, was finished or is no longer needed says so under its words (S-3155)", async () => {
  const kept = ["Receive the floor plan", "Get the hall booked", "Close the case", "Rest"];
  await show({
    ...MONDAY,
    goals: {
      ...GOALS_PROPOSED,
      confirmed: true,
      goals: kept,
      proposed: [],
      changed: { [kept[0]!]: { state: "moved", day: "2026-10-09" }, [kept[1]!]: { state: "done" }, [kept[2]!]: { state: "dropped" } },
    },
  });
  const row = async (words: string) => (await screen.findByText(words)).closest("li")!;
  expect(await row(kept[0]!)).toHaveTextContent(/Now .*Oct 9/);
  expect(await row(kept[1]!)).toHaveTextContent("Finished");
  expect(await row(kept[2]!)).toHaveTextContent("No longer needed");
  expect((await row(kept[3]!)).querySelector("[data-goal-changed]")).toBeNull();
});

test("the goals offered are the assistant's run: nothing is offered by a rule while the run is under way, held for the go, read as none or not asked yet", async () => {
  const user = userEvent.setup();
  const none = { ...GOALS_PROPOSED, proposed: [] };
  await show({ ...MONDAY, goals: { ...none, offer: "working" } });
  expect(await screen.findByText("Reading the week to offer goals")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Offer goals" })).toBeNull();
  cleanup();
  await show({ ...MONDAY, goals: { ...none, offer: "needs_go", offer_estimate_usd: 0.05 } });
  expect(await screen.findByText(/Waiting for your go to offer goals \(/)).toBeInTheDocument();
  cleanup();
  await show({ ...MONDAY, goals: { ...none, offer: "empty" } });
  expect(await screen.findByText("Nothing in the week stands out as a goal. Set the ones that matter.")).toBeInTheDocument();
  cleanup();
  await show({ ...MONDAY, goals: { ...none, offer: "over", can_offer: true } });
  expect(await screen.findByText("What was offered is finished or has changed. Ask again, or set your own.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Offer goals" })).toBeInTheDocument();
  cleanup();
  // With no offer made, the goals are not guessed from what is due; the person may ask the assistant for one.
  const calls = (await show({ ...MONDAY, goals: { ...none, offer: "none", can_offer: true } }, { "POST brief/goals/offer": () => ({ request: "REQ-1" }) })).calls;
  const block = (await screen.findByRole("heading", { name: "This week's goals" })).closest("[data-section]") as HTMLElement;
  expect(within(block).queryByRole("listitem")).toBeNull();
  await user.click(within(block).getByRole("button", { name: "Offer goals" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST brief/goals/offer")).toBe(true));
});

test("a morning brief shows no goals form, and the Monday message is only there when the person reports to someone", async () => {
  await show({ ...MONDAY, message: null });
  await screen.findByRole("heading", { level: 2, name: "This week's briefing" });
  expect(screen.queryByRole("heading", { name: /^Message to/ })).toBeNull();
  cleanup();
  await show(MORNING);
  await screen.findByRole("heading", { level: 2, name: "Morning brief" });
  expect(screen.queryByRole("heading", { name: "This week's goals" })).toBeNull();
});

test("asking for the message says who it is for, queues it and says a draft will wait", async () => {
  const user = userEvent.setup();
  const calls = (await show(MONDAY, { "POST brief/message": () => ({ request: "REQ-1" }) })).calls;
  expect(await screen.findByRole("heading", { name: "Message to Lena Example" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Draft the message" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST brief/message")?.body).toEqual({}));
  expect(await screen.findByText("Helper will draft it. A draft will wait for you to read.")).toBeInTheDocument();
});

const ASKING: Brief = {
  ...MONDAY,
  message: { state: "ask", to: [], choices: [{ person: "PER-8", name: "Avi Example" }, { person: "PER-9", name: "Lena Example" }] },
};

test("with nobody marked the briefing asks once who the message is for, and marking someone is one change with Undo", async () => {
  const user = userEvent.setup();
  const calls = (await show(ASKING, {
    "POST brief/message/for": () => ({ changeset: "CS-7" }),
    "POST changesets/CS-7/undo": () => ({ reopened: 1 }),
  })).calls;
  expect(await screen.findByRole("heading", { name: "Who do you report to?" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Draft the message" })).toBeNull();
  const save = screen.getByRole("button", { name: "This is who I report to" });
  expect(save).toBeDisabled();
  await user.selectOptions(screen.getByLabelText("The person you report to"), "Lena Example");
  await user.click(screen.getByRole("button", { name: "This is who I report to" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST brief/message/for")?.body).toEqual({ person: "PER-9" }));
  expect(await screen.findByText("Lena Example is who you report to. Your weekly message to them can be drafted here.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-7/undo")).toBe(true));
});

test("the question offers the people on the job but not customers, suppliers or staff, and starts on the one who is the manager", async () => {
  const user = userEvent.setup();
  const calls = (await show(
    {
      ...MONDAY,
      message: {
        state: "ask",
        to: [],
        choices: [
          { person: "PER-7", name: "Avi Example", role: "customer" },
          { person: "PER-8", name: "Pat Example", role: "colleague" },
          { person: "PER-9", name: "Lena Example", role: "manager" },
          { person: "PER-10", name: "Sam Example", role: "supplier" },
        ],
      },
    },
    { "POST brief/message/for": () => ({ changeset: "CS-7" }) },
  )).calls;
  const who = await screen.findByLabelText("The person you report to");
  expect(within(await snapshotOf(who)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Pick a person", "Pat Example", "Lena Example"]);
  expect(who).toHaveValue("PER-9");
  await user.click(screen.getByRole("button", { name: "This is who I report to" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST brief/message/for")?.body).toEqual({ person: "PER-9" }));
});

test("saying nobody stops the question, and Undo asks again", async () => {
  const user = userEvent.setup();
  const calls = (await show(ASKING, { "POST brief/message/for": () => ({ changeset: null }) })).calls;
  await user.click(await screen.findByRole("button", { name: "I report to no one" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST brief/message/for")?.body).toEqual({ nobody: true }));
  expect(await screen.findByText("Got it. You won't be asked again.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST brief/message/for").map((c) => c.body)).toEqual([{ nobody: true }, { nobody: false }]));
});

test("the unnamed assistant is your assistant", async () => {
  await show({ ...MONDAY, message: { state: "working", to: [{ person: "PER-9", name: "Lena Example" }] } }, {}, { unnamed: true });
  expect(await screen.findByText("Your assistant is drafting it")).toBeInTheDocument();
});

test("a message waiting for the go says so, with the estimate when there is one", async () => {
  await show({ ...MONDAY, message: { state: "needs_go", to: [{ person: "PER-9", name: "Lena Example" }], estimate_usd: 0.31 } });
  expect(await screen.findByText("Waiting for your go ($0.31)")).toBeInTheDocument();
});

test("a draft is shown as a draft and Copy puts it on the clipboard and makes it the persons own", async () => {
  const user = userEvent.setup();
  const text = "Hello,\n\nThe proof shipped.\n";
  const calls = (await show(
    { ...MONDAY, message: { state: "draft", to: [{ person: "PER-9", name: "Lena Example" }], text } },
    { "POST brief/message/copied": () => ({ ok: "copied" }) },
  )).calls;
  // One line until it is asked for.
  expect(await screen.findByText("Your week, drafted for you to read")).toBeInTheDocument();
  expect(document.querySelector("[data-message='draft']")).toBeNull();
  await readMessage();
  expect(screen.getByRole("button", { name: "Close it" })).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByText("Draft, not yet reviewed")).toBeInTheDocument();
  expect(document.querySelector("[data-message='draft']")?.textContent).toBe(text);
  await user.click(screen.getByRole("button", { name: "Copy message" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST brief/message/copied")).toBe(true));
  expect(await navigator.clipboard.readText()).toBe(text);
  expect(await screen.findByText("Copied. Paste it into your message.")).toBeInTheDocument();
});

test("if the browser blocks copying, the draft is not made the persons and they are told", async () => {
  const user = userEvent.setup();
  const calls = (await show({ ...MONDAY, message: { state: "draft", to: [{ person: "PER-9", name: "Lena Example" }], text: "Hello." } })).calls;
  await readMessage();
  await screen.findByText("Draft, not yet reviewed");
  vi.spyOn(navigator.clipboard, "writeText").mockRejectedValueOnce(new Error("blocked"));
  await user.click(screen.getByRole("button", { name: "Copy message" }));
  expect(await screen.findByText(/Copying wasn't allowed/)).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST brief/message/copied")).toBe(false);
});

test("a message already copied can be copied again without approving anything", async () => {
  const user = userEvent.setup();
  const calls = (await show({ ...MONDAY, message: { state: "kept", to: [{ person: "PER-9", name: "Lena Example" }], text: "Hello." } })).calls;
  await readMessage("Read it");
  expect(await screen.findByText("Your message, as copied")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Copy message" }));
  expect(await navigator.clipboard.readText()).toBe("Hello.");
  expect(calls.some((c) => c.route === "POST brief/message/copied")).toBe(false);
});

test("while a source is behind, one line beside the Monday message says which and since when, and is in neither the message nor what Copy takes", async () => {
  const user = userEvent.setup();
  const text = "Hello,\n\nThe proof shipped.\n";
  const last = "2026-10-18T20:10:00Z";
  const mail = { source: "mail", label: "Home mail", status: "stale" as const, last_checked_at: last, unprocessed: 0, tied_older: 0 };
  const behind: Brief["coverage"] = { state: "preparing", sources: [mail], gaps: ["mail"], unprocessed: 0, new_unprocessed: 0, checked_by: last };
  const message: Brief["message"] = { state: "draft", to: [{ person: "PER-9", name: "Lena Example" }], text };
  await show({ ...MONDAY, coverage: behind, message }, { "POST brief/message/copied": () => ({ ok: "copied" }) });
  await readMessage();
  await screen.findByText("Draft, not yet reviewed");
  const beside = document.querySelector("[data-source-behind]");
  expect(beside?.textContent).toMatch(/^Home mail hasn't been read since .+\. This may leave something out\.$/);
  expect(document.querySelector("[data-message='draft']")?.textContent).toBe(text);
  await user.click(screen.getByRole("button", { name: "Copy message" }));
  await waitFor(async () => expect(await navigator.clipboard.readText()).toBe(text));
  cleanup();
  // Read again: the line is gone.
  await show({ ...MONDAY, coverage: { ...behind, state: "ready", sources: [{ ...mail, status: "current" }], gaps: [] }, message });
  await readMessage();
  await screen.findByText("Draft, not yet reviewed");
  expect(document.querySelector("[data-source-behind]")).toBeNull();
});

test("a draft a code was left out of says so beside it, never in it", async () => {
  await show({ ...MONDAY, message: { state: "draft", to: [{ person: "PER-9", name: "Lena Example" }], text: "The studio is open.", secret_left_out: true } });
  await readMessage();
  expect(await screen.findByText(/was left out of this draft/)).toBeInTheDocument();
  expect(document.querySelector("[data-message='draft']")?.textContent).toBe("The studio is open.");
});

const SEND_OPTIONS = { can_act: true, account: "mailbox:work", account_label: "Work mail" };

test("where an account can act, Send sits beside Copy, drafts the message as an act to the person and opens it for the yes", async () => {
  const user = userEvent.setup();
  const text = "Hello,\n\nThe proof shipped.\n";
  const calls = (await show(
    { ...MONDAY, message: { state: "draft", week: "WEEK-1", to: [{ person: "PER-9", name: "Lena Example" }], text } },
    { "GET acts/send-options": () => SEND_OPTIONS, "POST acts": () => actFixture({ id: "XACT-7" }) },
  )).calls;
  await readMessage();
  const send = await screen.findByRole("button", { name: "Review before sending" });
  expect(send).toHaveAttribute("data-variant", "tonal");
  expect(screen.getByRole("button", { name: "Copy message" })).not.toHaveAttribute("data-variant", "tonal");
  await user.dblClick(send); // a double press makes one
  await waitFor(() => expect(calls.filter((c) => c.route === "POST acts")).toHaveLength(1));
  expect(calls.find((c) => c.route === "POST acts")?.body).toEqual({
    kind: "message",
    action: "send",
    account: "mailbox:work",
    week: "WEEK-1",
    recipients: [{ person: "PER-9", kind: "email", role: "to", called_out: false, from_text: false }],
    parts: { subject: "My week", body: text },
  });
  await waitFor(() => expect(window.location.hash).toBe("#work/followups"));
  expect(calls.some((c) => c.route === "POST brief/message/copied")).toBe(false); // nothing was copied or approved here
});

test("a message waiting to go out says so and opens the one that waits, and one that went says when, with nothing to send again", async () => {
  const user = userEvent.setup();
  const to = [{ person: "PER-9", name: "Lena Example" }];
  const options = { "GET acts/send-options": () => SEND_OPTIONS };
  const calls = (await show({ ...MONDAY, message: { state: "waiting", week: "WEEK-1", act: "XACT-7", to, text: "Hello." } }, options)).calls;
  await readMessage("Read it");
  expect(await screen.findByText("Waiting to go out. Nothing is sent until you say yes to it.")).toBeInTheDocument();
  expect(screen.getByText("Hello.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Copy message" })).toBeNull();
  window.location.hash = "";
  await user.click(screen.getByRole("button", { name: "Review before sending" }));
  await waitFor(() => expect(window.location.hash).toBe("#work/followups"));
  expect(calls.some((c) => c.route === "POST acts")).toBe(false);
  cleanup();
  const sent_at = "2026-10-19T14:05:00Z";
  await show({ ...MONDAY, message: { state: "sent", week: "WEEK-1", act: "XACT-7", sent_at, to, text: "Hello." } }, options);
  await readMessage("Read it");
  expect(await screen.findByText(`Sent ${dayAndTime(sent_at)}.`)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Review before sending" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Copy message" })).toBeNull();
  expect(screen.queryByText(/A draft for you to read/)).toBeNull();
});

test("the week's message says where it stands on its way out, and only one still waiting for the yes says nothing is sent until then (S-2559)", async () => {
  const to = [{ person: "PER-9", name: "Lena Example" }];
  for (const [act_status, why, words, button] of [
    ["draft", null, "Waiting to go out. Nothing is sent until you say yes to it.", "Review before sending"],
    ["approved", null, "You said yes to it. It hasn't gone yet.", "Open the message"],
    ["sending", null, "It is going out now. This will say what happened.", "Open the message"],
    ["uncertain", "The answer was lost.", "It may have gone out: the app couldn't confirm it. Look in your sent mail before you send anything, then tell the app what you found.", "Open the message"],
    ["failed", "The address was refused.", "It didn't go out: The address was refused.", "Open the message"],
    ["stale", null, "It changed after you said yes, so it hasn't gone. Look at it again, then say yes to it.", "Review before sending"],
  ] as const) {
    await show({ ...MONDAY, message: { state: "waiting", act_status, why, week: "WEEK-1", act: "XACT-7", to, text: "Hello." } });
    await readMessage("Read it");
    expect(await screen.findByText(words)).toBeInTheDocument();
    expect(screen.queryAllByText(/until you say yes/)).toHaveLength(act_status === "draft" ? 1 : 0);
    expect(screen.getByRole("button", { name: button })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Copy message" })).toBeNull();
    cleanup();
  }
});

test("a draft that stopped says why, and the person can ask again (S-2559)", async () => {
  const user = userEvent.setup();
  const to = [{ person: "PER-9", name: "Lena Example" }];
  const calls = (await show({ ...MONDAY, message: { state: "stopped", why: "Tried 3 times without a usable answer.", to } }, { "POST brief/message": () => ({ request: "REQ-2" }) })).calls;
  expect(await screen.findByText("The draft you asked for didn't come: Tried 3 times without a usable answer.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Draft the message" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST brief/message")).toHaveLength(1));
});

test("where no account can act, Copy stays the one button and there is no Send", async () => {
  await show(
    { ...MONDAY, message: { state: "draft", to: [{ person: "PER-9", name: "Lena Example" }], text: "Hello." } },
    { "GET acts/send-options": () => ({ can_act: false }) },
  );
  await readMessage();
  const copy = await screen.findByRole("button", { name: "Copy message" });
  expect(copy).toHaveAttribute("data-variant", "tonal");
  expect(screen.queryByRole("button", { name: "Review before sending" })).toBeNull();
});

const MORE: Brief = {
  ...MORNING,
  sections: [
    {
      key: "risk",
      more: 0,
      lines: [
        line({ key: "capacity", kind: "capacity", minutes: 30, needed_minutes: 180, count: 2, queue: "capacity" }),
        line({ key: "clash:a:b:2026-10-22", kind: "clash", state: "travel", text: "Site visit", other: "Supplier call", minutes: 20, needed_minutes: 30, place: "Room 4", other_place: "Room 2", day: "2026-10-22", at: "11:10" }),
      ],
    },
    {
      key: "yes",
      more: 0,
      lines: [
        line({ key: "remind:ACT-7", kind: "yes", change: "reminder_offer", text: "Decide on the renewal", day: "2026-10-29", at: "09:00", when: "2026-10-29T09:00:00-05:00", link: { kind: "action", id: "ACT-7" } }),
        line({ key: "digest:stale:ACT-3", kind: "digest", change: "stale", count: 1, text: "Tidy the style sheet", queue: "stale:ACT-3" }),
      ],
    },
  ],
};

test("the capacity line says what the to-dos need and what the calendar has, and a clash a few days on says its day and the travel", async () => {
  await show(MORE);
  await screen.findByRole("heading", { level: 2, name: "Morning brief" });
  expect(sentenceOf()).toHaveTextContent("Your to-dos need about 3 hours; your calendar has about 30 minutes free.");
  // The travel line says how many minutes are between the meetings, how many the travel needs, and where each one is.
  expect(screen.getByText("Site visit and Supplier call, Thu, Oct 22 from 11:10 AM. Only 10 minutes between them; you need about 30 minutes to get from Room 4 to Room 2")).toBeInTheDocument();
  expect(screen.queryByText(/too little to travel/)).toBeNull();
});

test("a travel clash whose meetings have no places says it for getting from one to the other, and a minute reads as one", async () => {
  const travel = (over: Partial<Line>) => line({ key: "clash:x", kind: "clash", state: "travel", text: "Site visit", other: "Supplier call", day: "2026-10-22", at: "11:10", ...over });
  await show({ ...MORE, sections: [{ key: "risk", more: 0, lines: [travel({ minutes: 29, needed_minutes: 30 })] }] });
  await waitFor(() => expect(sentenceOf()).toHaveTextContent("Site visit and Supplier call, Thu, Oct 22 from 11:10 AM. Only 1 minute between them; you need about 30 minutes to get from one to the other."));
});

test("a deadline, renewal or expiry from a mail or a booking is its own words with its day beside them", async () => {
  const dated = (key: string, change: string, days: number, over: Partial<Line> = {}) => line({ key, kind: "dated", change, text: "The studio letter says to cancel", day: "2026-10-23", days, link: { kind: "fact", id: key }, ...over });
  const lines = [
    dated("FACT-5", "expiry", 73, { text: "3,000 loyalty points", day: "2027-01-01" }),
    dated("FACT-1", "renewal", 3),
    dated("FACT-2", "deadline", 0, { text: "The room is free to cancel until noon", day: "2026-10-20" }),
    dated("FACT-3", "expiry", 1, { text: "The pass runs out", day: "2026-10-21" }),
    dated("FACT-4", "deadline", 2, { text: "The form is due by Oct 23 at the office" }),
    dated("FACT-6", "expiry", 300, { text: "The lease", day: "2027-08-16" }),
  ];
  await show({ ...MORNING, sections: [{ key: "risk", more: 0, lines }] });
  // The first is the sentence, with its day in it.
  await waitFor(() => expect(sentenceOf()).toHaveTextContent("Expires Fri, Jan 1: 3,000 loyalty points."));
  expect(beside("The studio letter says to cancel")).toBe("Renews Fri, Oct 23");
  expect(beside("The room is free to cancel until noon")).toBe("Due today");
  expect(beside("The pass runs out")).toBe("Expires tomorrow");
  // Words that name the day themselves are not told it again, and a day more than half a year away says its year.
  expect(beside("The form is due by Oct 23 at the office")).toBe("");
  expect(beside("The lease")).toBe("Expires Mon, Aug 16, 2027");
});

test("a promise whose words name a meeting today says so, with who owes it and when the meeting is", async () => {
  const wait = (n: number, over: Partial<Line>) => line({ key: `meeting_wait:ACT-${n}`, kind: "meeting_wait", day: "2026-10-20", link: { kind: "action", id: `ACT-${n}` }, ...over });
  await show({
    ...MORNING,
    sections: [{ key: "risk", more: 0, lines: [wait(1, { text: "Send the list", other: "Team call", at: "09:30" }), wait(2, { text: "Send the third drawing", person_name: "Mira Example", other: "Design review", at: "14:00" }), wait(3, { text: "Send the quote", other: "Budget review", at: "12:00" })] }],
  });
  await waitFor(() => expect(sentenceOf()).toHaveTextContent("Send the list is still open, and Team call is today at 9:30 AM."));
  expect(beside("Mira Example still owes you “Send the third drawing” for Design review")).toBe("2:00 PM");
  expect(beside("“Send the quote” is still open for Budget review")).toBe("12:00 PM");
});

test("a title with a raw date in it never shows it in the brief: the date is written as elsewhere", async () => {
  await show({ ...MORNING, sections: [{ key: "risk", more: 0, lines: [line({ key: "own:ACT-9", kind: "own_due", text: "Send the venue list by 2026-11-02", state: "today", day: "2026-10-20", days: 0 })] }] });
  await waitFor(() => expect(sentenceOf()).toHaveTextContent(`Send the venue list by ${day("2026-11-02")} is due today`));
  expect(document.body.textContent).not.toMatch(/2026-11-02/);
});

test("a reminder offer says when and Remind me sets it at that moment, with Undo", async () => {
  const user = userEvent.setup();
  const { calls } = await show(MORE, { "POST reminders/ACT-7": () => ({ changeset: "CS-5" }), "POST changesets/CS-5/undo": () => ({ restored: [0], skipped: [] }) });
  await screen.findByText("Set a reminder for “Decide on the renewal”");
  expect(beside("Set a reminder for “Decide on the renewal”")).toBe("Thu, Oct 29 at 9:00 AM");
  await user.click(screen.getByRole("button", { name: "Remind me" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST reminders/ACT-7")?.body).toEqual({ at: "2026-10-29T09:00:00-05:00" }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-5/undo")).toBe(true));
});

test("a suggestion that waited for the brief is worded as the brief's own line and opens where it is dealt with", async () => {
  const user = userEvent.setup();
  const onOpenView = vi.fn();
  fakeApi({ "GET brief": () => MORE, "GET today/queue": () => [] });
  renderApp(<BriefCard workspace="ws" onOpenRecord={vi.fn()} onOpenView={onOpenView} />);
  await user.click(await screen.findByRole("button", { name: "Decide whether you are still doing: Tidy the style sheet" }));
  expect(onOpenView).toHaveBeenCalledWith("work/open");
});

test("the brief is open where it is not a phone, with no fold and no count of what is on Today", async () => {
  await show({ ...MORNING, on_today: 2 });
  const heading = await screen.findByRole("heading", { level: 2, name: "Morning brief" });
  expect(within(heading).queryByRole("button")).toBeNull();
  expect(screen.getByRole("heading", { name: "Changed overnight" })).toBeInTheDocument();
  expect(screen.queryByText(/already on Today/)).toBeNull();
});

test("r4-t6: on the phone a folded card is its title and its menu, which closes it, on one line; Done reading comes when it unfolds", async () => {
  const user = userEvent.setup();
  document.documentElement.setAttribute("data-narrow", "");
  await show({ ...MORNING, forms: ["morning", "evening"] });
  const toggle = await screen.findByRole("button", { name: "Morning brief" });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(sentenceOf()).toBeNull();
  expect(screen.queryByRole("button", { name: "Done reading" })).toBeNull();
  await user.click(screen.getByRole("button", { name: /^More actions for / }));
  expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Done reading", "Show the evening wrap-up"]);
  await user.keyboard("{Escape}");
  await user.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(sentenceOf()).not.toBeNull();
  expect(screen.getByRole("button", { name: "Done reading" })).toBeInTheDocument();
});

test("a line about something Today already has a line for says it is on Today", async () => {
  const late = (n: number, over: Partial<Line> = {}) => line({ key: `owed:ACT-${n}`, kind: "owed_late", text: `drawing ${n}`, person_name: "Dev Example", day: "2026-10-19", days: 1, link: { kind: "action", id: `ACT-${n}` }, ...over });
  await show({ ...MORNING, sections: [{ key: "risk", more: 0, lines: [late(6), late(7, { on_today_line: true }), late(8)] }] });
  await screen.findByRole("heading", { level: 2, name: "Morning brief" });
  await waitFor(() => expect(beside("Dev Example: drawing 7")).toBe("A day late · on Today"));
  expect(beside("Dev Example: drawing 8")).toBe("A day late");
});

test("a kind the person quieted into the brief has Show on Today again, once per kind, and Undo quiets it again", async () => {
  const user = userEvent.setup();
  const stale = (n: number) => line({ key: `digest:stale:ACT-${n}`, kind: "digest", change: "stale", count: 1, text: `Tidy ${n}`, quieted: "stale", queue: `stale:ACT-${n}` });
  const { calls } = await show(
    { ...MORNING, sections: [{ key: "yes", more: 0, lines: [stale(1), stale(2), line({ key: "digest:capped", kind: "digest", change: "unfiled", count: 2, queue: "unfiled" })] }] },
    { "POST attention/stale/show": () => ({ kind: "stale", state: "shown" }), "POST attention/stale/quiet": () => ({ kind: "stale", state: "quiet" }) },
  );
  const again = await screen.findAllByRole("button", { name: /^Show on Today again/ });
  expect(again).toHaveLength(1); // one for the kind, none for a line kept for the brief for another reason
  await user.click(again[0]);
  await waitFor(() => expect(calls.some((c) => c.route === "POST attention/stale/show")).toBe(true));
  expect(await screen.findByText("Okay. to-dos nobody has touched show on Today again.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST attention/stale/quiet")).toBe(true));
});

test("a brief line says its day once, with no full stop after its words, and a title of twenty-four words is whole (X86)", async () => {
  const long = "Print, sign and mail the signed form to the council office at the address on the letter before the end of next week";
  await show({
    ...EVENING,
    sections: [
      {
        key: "moved",
        more: 0,
        lines: [
          line({ key: "moved:ACT-9", kind: "moved_ahead", text: "Get a catering quote by 2026-10-21.", day: "2026-10-21" }),
          line({ key: "moved:ACT-8", kind: "moved_ahead", text: long, day: "2026-10-22" }),
          line({ key: "moved:ACT-7", kind: "moved_ahead", text: `${long} - the clerk needs both copies and the receipt`, day: "2026-10-22" }),
        ],
      },
    ],
  });
  expect(await screen.findByText("Get a catering quote")).toBeInTheDocument();
  expect(beside("Get a catering quote")).toBe("Now due Wed, Oct 21");
  // One that is longer stops at a break in its own words, so neither ends in three dots.
  expect(screen.getAllByText(long)).toHaveLength(2);
  expect(document.querySelector("[data-brief]")?.textContent).not.toContain("…");
});

test("eleven lines open as five in three groups, and one press shows every group and line", async () => {
  const user = userEvent.setup();
  const done = (n: number) => line({ key: `done:ACT-${n}`, kind: "done", text: `item ${n}`, you: true });
  const lines = () => document.querySelectorAll("[data-section] li").length;
  const sections = [...EVENING.sections.filter((s) => s.key !== "done"), { key: "done", more: 0, lines: Array.from({ length: 8 }, (_, n) => done(n)) }];
  await show({ ...EVENING, sections }, {}, {}, false);
  await waitFor(() => expect(sectionsOf().map((s) => `${s.dataset.section} ${s.querySelectorAll("li").length}`)).toEqual(["carried 1", "done 3", "waiting 1"]));
  await user.click(screen.getByRole("button", { name: "Show 6 more" }));
  expect(lines()).toBe(11);
  expect(sectionsOf()).toHaveLength(4);
  await user.click(screen.getByRole("button", { name: "Show fewer" }));
  expect(lines()).toBe(5);
  cleanup();
  // A single line that would be left over is shown, never counted.
  await show({ ...EVENING, sections: [{ key: "done", more: 0, lines: Array.from({ length: 6 }, (_, n) => done(n)) }] }, {}, {}, false);
  await waitFor(() => expect(lines()).toBe(6));
  expect(screen.queryByRole("button", { name: /^Show \d+ more$/ })).toBeNull();
});

test("the brief sits in Today's rail, which carries no filled button: on a Monday its goals and message actions are not filled", async () => {
  // Today's one filled button belongs to its first decision; the Monday goals once added a second one.
  await show(MONDAY);
  await screen.findByRole("heading", { name: "This week's goals" });
  expect(screen.getByRole("button", { name: "Confirm these goals" })).toBeInTheDocument();
  const card = document.querySelector<HTMLElement>("[data-brief]") as HTMLElement;
  expect(card.querySelectorAll('[data-weight="filled"]')).toHaveLength(0);
});

test("a stand-up kept only for the brief is a line with its time, and with none its name alone", async () => {
  await show({
    ...MORNING,
    sections: [
      {
        key: "today",
        more: 0,
        lines: [
          line({ key: "standup:EVT-1:2026-10-20", kind: "standup", text: "Daily standup", day: "2026-10-20", at: "09:00" }),
          line({ key: "standup:EVT-2:2026-10-20", kind: "standup", text: "Team day", day: "2026-10-20" }),
        ],
      },
    ],
  });
  await screen.findByRole("heading", { level: 2, name: "Morning brief" });
  expect(beside("Daily standup")).toBe("9:00 AM");
  expect(beside("Team day")).toBe("");
});

test("a day off that is near is one line: tomorrow and a later day together, or one named holiday, in the evening's own section", async () => {
  await show({
    ...MORNING,
    sections: [{ key: "today", more: 0, lines: [line({ key: "days_off", kind: "days_off", state: "tomorrow", day: "2026-10-21", subjects: ["2026-10-21", "2026-10-23"] })] }],
  });
  await screen.findByRole("heading", { level: 2, name: "Morning brief" });
  expect(screen.getByText("Tomorrow and Friday are holidays")).toBeInTheDocument();
  cleanup();
  await show({
    ...MORNING,
    form: "evening",
    sections: [{ key: "tomorrow", more: 0, lines: [line({ key: "days_off", kind: "days_off", state: "tomorrow", text: "Thanksgiving", day: "2026-10-21", subjects: ["2026-10-21"] })] }],
  });
  expect(await screen.findByRole("heading", { name: "Tomorrow" })).toBeInTheDocument();
  expect(screen.getByText("Tomorrow is a holiday: Thanksgiving")).toBeInTheDocument();
});

test("a draft says how many of the week's goals it left out because nothing places them on a side", async () => {
  await show({ ...MONDAY, message: { state: "draft", to: [{ person: "PER-9", name: "Lena Example" }], text: "Hello.", left_out_goals: 2 } });
  await readMessage();
  expect(await screen.findByText(/2 of your goals this week are left out because nothing says which side they are on/)).toBeInTheDocument();
  cleanup();
  await show({ ...MONDAY, message: { state: "draft", to: [{ person: "PER-9", name: "Lena Example" }], text: "Hello.", left_out_goals: 1 } });
  await readMessage();
  expect(await screen.findByText(/1 of your goals this week is left out/)).toBeInTheDocument();
  cleanup();
  await show({ ...MONDAY, message: { state: "draft", to: [{ person: "PER-9", name: "Lena Example" }], text: "Hello." } });
  await readMessage();
  await screen.findByText("Draft, not yet reviewed");
  expect(screen.queryByText(/left out because/)).toBeNull();
});

// ---- the day in one sentence, and the way into the briefing (S-0932) -----------------------------------------------------

const READY: S["BriefCoverageView"] = {
  state: "ready",
  sources: [{ source: "SRC-1", label: "Mail", status: "current", last_checked_at: "2026-10-20T08:42:00-04:00", unprocessed: 0, tied_older: 0 }],
  gaps: [],
  checked_by: "2026-10-20T08:42:00-04:00",
  unprocessed: 0,
  new_unprocessed: 0,
};
const BEHIND: S["BriefCoverageView"] = {
  state: "preparing",
  sources: [
    READY.sources![0],
    { source: "SRC-2", label: "Studio calendar", status: "waiting", last_checked_at: "2026-10-19T16:40:00-04:00", why: "check_offline", unprocessed: 0, tied_older: 0 },
  ],
  gaps: ["SRC-2"],
  checked_by: "2026-10-19T16:40:00-04:00",
  unprocessed: 0,
  new_unprocessed: 0,
};
const MOVED = line({ key: "invitation:EVT-9:moved", kind: "invitation", change: "moved", text: "Proof review", day: "2026-10-22", at: "15:00", from_day: "2026-10-21", from_at: "10:00" });
const CLASH = line({ key: "consequence:EVT-9:EVT-4:clash_made", kind: "consequence", statement: "consequence", change: "clash_made", text: "Proof review", other: "Dentist", at: "15:00", day: "2026-10-22", link: { kind: "event", id: "EVT-4" } });
const PREPARE = line({ key: "prepare:EVT-5:2026-10-20", kind: "prepare", statement: "consequence", text: "Planning call", at: "10:00", day: "2026-10-20", count: 2, link: { kind: "event", id: "EVT-5" } });

test("the card says the day in one sentence: the first changed line with the consequence that follows from it", async () => {
  await show({ ...QUIET, quiet: false, coverage: READY, sections: [{ key: "changed", more: 0, lines: [{ ...MOVED, related: [CLASH] }] }] });
  const sentence = await waitFor(() => {
    const found = document.querySelector<HTMLElement>("[data-brief-sentence]");
    if (!found) throw new Error("no sentence");
    return found;
  });
  expect(sentence).toHaveTextContent(/Possible consequence: Proof review now overlaps Dentist at/);
  expect(sentence).not.toHaveTextContent("Not up to date");
});

test("part of a to-do that came is a sentence with what is still open, never the bare name of the part (S-3237)", async () => {
  const part = line({ key: "since:CS-1:0", kind: "news", state: "part", text: "Send the inside proofs", detail: "The cover proofs.", person_name: "Maud Orrin", link: { kind: "action", id: "ACT-1" } });
  const other = { ...part, key: "since:CS-2:0", text: "Order the paper", detail: "Two of the four boxes", link: { kind: "action", id: "ACT-2" } } as typeof part;
  await show({ ...QUIET, quiet: false, coverage: READY, sections: [{ key: "changed", more: 0, lines: [part, other] }] });
  await waitFor(() => expect(sentenceOf()).toHaveTextContent(/^Part is done: The cover proofs\. Still to do: Send the inside proofs\.$/));
  // As a row under it, it says so too.
  expect(await screen.findByText("Part is done: Two of the four boxes")).toBeInTheDocument();
});

test("a day with nothing changed names the next meeting to prepare for", async () => {
  await show({ ...QUIET, quiet: false, coverage: READY, sections: [{ key: "prepare", more: 0, lines: [{ ...PREPARE, related: [] }] }] });
  expect(await screen.findByText(/Next to prepare: Planning call at .*2 open commitments/)).toBeInTheDocument();
  // It was the section's one line, so the section isn't there to say it again.
  expect(headings()).toEqual([]);
});

const DETAIL = line({ key: "fact:FACT-7", kind: "fact", text: "The studio has a scheduled release at the end of March 2027 and expects every proof back from the printer well before the fair opens in Leipzig", detail: "a scheduled release at the end of March 2027", link: { kind: "fact", id: "FACT-7" } });

test("a detail read in a mail opens the day only when nothing of the person's own does, whole and said once (S-2787)", async () => {
  const day = (over: Partial<Brief>, ...rest: Brief["sections"]) => ({ ...QUIET, quiet: false, coverage: READY, ...over, sections: [{ key: "changed", more: 0, lines: [DETAIL] }, ...rest] }) as Brief;
  await show(day({}));
  await waitFor(() => expect(sentenceOf()).toHaveTextContent("The studio has a scheduled release at the end of March 2027 and expects every proof back from the printer well before the fair opens in Leipzig."));
  expect(sentenceOf()!.textContent).not.toMatch(/[“”…]/);
  expect(sectionsOf()).toHaveLength(0);
  for (const [brief, says] of [
    [day({ next_meeting: line({ key: "meeting:EVT-3", kind: "meeting", text: "Piano lesson", day: "2026-10-20", at: "16:00" }) }), /^Piano lesson is at /],
    [day({}, { key: "risk", more: 0, lines: [line({ key: "own:ACT-1", kind: "own_due", text: "Send the estimate", state: "today", day: "2026-10-20", days: 0 })] }), /^Send the estimate is due today\./],
    [day({}, { key: "prepare", more: 0, lines: [{ ...PREPARE, related: [] }] }), /^Next to prepare: Planning call/],
    [{ ...day({}), sections: [{ key: "changed", more: 0, lines: [DETAIL, MOVED] }] }, /^Proof review/],
  ] as Array<[Brief, RegExp]>) {
    cleanup();
    await show(brief);
    await waitFor(() => expect(sentenceOf()?.textContent ?? "").toMatch(says));
  }
});

test("while a source is behind the card is drawn, says the gap and is never quiet, with no lines of its own to show", async () => {
  await show({ ...QUIET, quiet: false, coverage: BEHIND });
  // In few words, naming the account (S-1653): never "Limited coverage".
  expect(await screen.findByText("Not up to date: Studio calendar")).toBeInTheDocument();
  expect(screen.queryByText(/Nothing needs you/)).toBeNull();
  expect(screen.queryByText(/No decisions need you/)).toBeNull();
});

test("with no AI account, mail and calendars read in but not yet read through give the one reason with its button, never a list of sources (S-1681)", async () => {
  const user = userEvent.setup();
  const waits: S["BriefCoverageView"] = {
    ...BEHIND,
    sources: [
      { source: "SRC-2", label: "Your inbox, avery.lane@example.com", status: "processing", last_checked_at: "2026-10-20T08:40:00-04:00", why: null, unprocessed: 4, tied_older: 0 },
      { source: "SRC-3", label: "Your calendar, avery.lane@example.com", status: "waiting", last_checked_at: "2026-10-20T08:40:00-04:00", why: "no_account", unprocessed: 2, tied_older: 0 },
    ],
    gaps: ["SRC-2", "SRC-3"],
  };
  const noAccount = { "GET status": () => statusFixture({}, { ai: { state: "not_set_up", detail: null } }) };
  await show({ ...QUIET, quiet: false, coverage: waits }, noAccount);
  expect(await screen.findByText("Not read yet: there is no AI account.")).toBeInTheDocument();
  expect(screen.queryByText(/Not up to date/)).toBeNull();
  expect(screen.queryByText(/avery\.lane/)).toBeNull();
  await user.click(screen.getByRole("button", { name: "Add one" }));
  expect(window.location.hash).toBe("#settings/ai");
  cleanup();
  // A source behind for a cause of its own (the computer offline) is still named, account or none.
  await show({ ...QUIET, quiet: false, coverage: BEHIND }, noAccount);
  expect(await screen.findByText("Not up to date: Studio calendar")).toBeInTheDocument();
  expect(screen.queryByText("Not read yet: there is no AI account.")).toBeNull();
});

test("several sources behind are counted in one line beside the title, which opens the full briefing that names them (S-1368)", async () => {
  const user = userEvent.setup();
  const onOpenView = vi.fn();
  const more: S["BriefCoverageView"] = {
    ...BEHIND,
    sources: [
      READY.sources![0],
      { source: "SRC-2", label: "Your inbox, avery.lane@example.com", status: "waiting", last_checked_at: null, why: null, unprocessed: 0, tied_older: 0 },
      { source: "SRC-3", label: "Your calendar, avery.lane@example.com", status: "waiting", last_checked_at: null, why: null, unprocessed: 0, tied_older: 0 },
    ],
    gaps: ["SRC-2", "SRC-3"],
  };
  await show({ ...QUIET, quiet: false, coverage: more }, {}, {}, true, onOpenView);
  const gap = await screen.findByRole("button", { name: "Not up to date: 2 of 3 sources" });
  expect(gap.closest("[data-brief-body]")).toBeNull();
  expect(screen.queryByText(/avery\.lane/)).toBeNull();
  await user.click(gap);
  expect(onOpenView).toHaveBeenCalledWith("briefing/morning");
});

test("mailboxes just checked whose older mail waits for the choice are never called out of date (S-3120)", async () => {
  const mail = { source: "SRC-2", label: "Your inbox", status: "needs_action" as const, last_checked_at: READY.checked_by, why: "choice", unprocessed: 3, tied_older: 0 };
  await show({ ...QUIET, quiet: false, coverage: { ...BEHIND, sources: [READY.sources![0], mail], gaps: ["SRC-2"] } });
  expect(await screen.findByText("Older mail waits for your choice.")).toBeInTheDocument();
  expect(screen.queryByText(/Not up to date/)).toBeNull();
});

test("a verified quiet morning says so on what it rests on, and is drawn; a day with nothing relevant and nothing to say is not", async () => {
  await show({ ...QUIET, coverage: READY });
  expect(await screen.findByText(/^No decisions need you right now\. Based on Mail, checked by/)).toBeInTheDocument();
  const none: S["BriefCoverageView"] = { state: "none", sources: [], gaps: [], unprocessed: 0, new_unprocessed: 0 };
  expect(hasBrief({ ...QUIET, coverage: READY }, "ws")).toBe(true);
  expect(hasBrief({ ...QUIET, quiet: false, coverage: BEHIND }, "ws")).toBe(true);
  expect(hasBrief({ ...QUIET, coverage: none }, "ws")).toBe(false);
  expect(hasBrief(QUIET, "ws")).toBe(false);
});

test("the other forms are in the card's menu and its one button beside the menu is Done reading (S-1398)", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET brief": () => ({ ...MORNING, forms: ["morning", "monday"] }), "GET today/queue": () => [NUDGE] });
  renderApp(<BriefCard workspace="ws" onOpenRecord={vi.fn()} onOpenView={vi.fn()} />);
  await screen.findByRole("heading", { level: 2, name: "Morning brief" });
  expect(screen.queryByRole("button", { name: "Show this week's briefing" })).toBeNull();
  expect(Array.from(document.querySelectorAll("[data-brief] [data-variant]")).filter((b) => !b.closest("[data-section]") && b.textContent).map((b) => b.textContent)).toEqual(["Done reading"]);
  await user.click(screen.getByRole("button", { name: /^More actions for / }));
  expect(screen.getByRole("menuitem", { name: "Show this week's briefing" })).toBeInTheDocument();
});

test("Open the full briefing, in the menu, opens the briefing page on the form the card shows", async () => {
  const user = userEvent.setup();
  const onOpenView = vi.fn();
  await show({ ...QUIET, quiet: false, coverage: BEHIND }, {}, {}, true, onOpenView);
  await fromMenu(user, "Open the full briefing");
  expect(onOpenView).toHaveBeenCalledWith("briefing/morning");
});

test("a group's name stands beside its lines by the card's own width, not the window's", () => {
  const css = readFileSync(join(__dirname, "BriefCard.module.css"), "utf8");
  expect(css).toMatch(/container-type:\s*inline-size/);
  expect(css).toMatch(/@container[^{]*\(min-width:\s*720px\)\s*\{[^}]*\.group \{ grid-template-columns/);
  expect(css).not.toMatch(/@media/);
});

// ---- what the card keeps while it is read (S-3169) ------------------------------------------------------------------------

const owed = (n: number, over: Partial<Line> = {}) => line({ key: `owed:ACT-${n}`, kind: "owed_late", text: `drawing ${n}`, person_name: "Dana Lark", day: "2026-10-19", days: 1, link: { kind: "action", id: `ACT-${n}` }, ...over });
const asked = (n: number, over: Partial<Line> = {}) => line({ key: `asked:ACT-${n}`, kind: "requested_action", text: `send sketch ${n}`, person_name: "Marco Orrin", todo: `ACT-${n}`, link: { kind: "event", id: `EVT-${n}` }, ...over });
const told = (...lines: Line[]): Brief => ({ ...MORNING, sections: [{ key: "risk", more: 0, lines }] });
const cardText = () => document.querySelector("[data-brief]")?.textContent ?? "";

test("a to-do closed before the card opened is nowhere in it, and one line that says who closed something stays", async () => {
  const closed = line({ key: "closed:ACT-9", kind: "closed", text: "Book the hall", person_name: "Riley Quinn", link: { kind: "action", id: "ACT-9" } });
  await show({ ...MORNING, sections: [{ key: "changed", more: 0, lines: [asked(1, { closed: true }), asked(2), asked(3), closed] }] });
  await waitFor(() => expect(sentenceOf()).toHaveTextContent("Marco Orrin asked to send sketch 2."));
  expect(cardText()).not.toContain("sketch 1");
  expect(screen.getByText("Marco Orrin asked to send sketch 3")).toBeInTheDocument();
  expect(screen.getByText("Riley Quinn closed “Book the hall”")).toBeInTheDocument();
});

test("a to-do finished while the card is read keeps its line, marked, and nothing else in the card changes until Today is opened again", async () => {
  let now: Brief = { ...MORNING, sections: [{ key: "changed", more: 0, lines: [asked(1)] }, { key: "risk", more: 0, lines: [owed(2), owed(3)] }] };
  const extra: Routes = { "GET brief": () => now, "GET brief/closed?todo=ACT-1&todo=ACT-2": () => ({ closed: { "ACT-1": "done", "ACT-2": "dropped" } }) };
  const { client } = await show(now, extra);
  await waitFor(() => expect(sentenceOf()).toHaveTextContent("Marco Orrin asked to send sketch 1."));
  await waitFor(() => expect(beside("Dana Lark: drawing 2")).toBe("A day late"));
  await waitFor(() => expect(client.isFetching()).toBe(0));
  // Both are finished, and something new came in.
  now = told(owed(3), owed(4));
  await client.invalidateQueries({ queryKey: ["brief"] });
  await waitFor(() => expect(sentenceOf()?.querySelector("[data-over-mark]")).toHaveTextContent("Done"));
  expect(sentenceOf()).toHaveTextContent("Marco Orrin asked to send sketch 1.");
  const gone = screen.getByText("Dana Lark: drawing 2").closest("li") as HTMLElement;
  expect(gone.querySelector("[data-over-mark]")).toHaveTextContent("Dropped");
  expect(screen.getByText("Dana Lark: drawing 3").closest("li")?.querySelector("[data-over-mark]")).toBeNull();
  expect(cardText()).not.toContain("drawing 4");
  cleanup();
  await show(now, extra);
  await waitFor(() => expect(cardText()).toContain("drawing 4"));
  expect(cardText()).not.toMatch(/sketch 1|drawing 2/);
});

test("lines that came while the card is read are offered on it, and one press shows them with the cursor on the card's name (S-3177)", async () => {
  const user = userEvent.setup();
  let now = told(owed(1), owed(2));
  const { client } = await show(now, { "GET brief": () => now });
  await waitFor(() => expect(cardText()).toContain("drawing 2"));
  await waitFor(() => expect(client.isFetching()).toBe(0));
  expect(screen.queryByRole("button", { name: /new line/ })).toBeNull();
  now = told(owed(1), owed(2), owed(3), owed(4), line({ key: "waiting:ACT-8", kind: "waiting", text: "the measurements", person_name: "Dana Lark" }));
  await client.invalidateQueries({ queryKey: ["brief"] });
  const more = await screen.findByRole("button", { name: "Show 2 new lines" });
  expect(cardText()).not.toContain("drawing 3");
  await user.click(more);
  await waitFor(() => expect(cardText()).toContain("drawing 4"));
  expect(screen.queryByRole("button", { name: /new line/ })).toBeNull();
  expect(screen.getByRole("heading", { level: 2, name: "Morning brief" })).toHaveFocus();
});

test("a reminder offer keeps its line and its button when a line before it is about the same to-do (S-3177)", async () => {
  const offer = line({ key: "remind:ACT-2", kind: "yes", change: "reminder_offer", text: "drawing 2", when: "2026-10-20T15:00:00+00:00", day: "2026-10-20", at: "15:00", link: { kind: "action", id: "ACT-2" } });
  await show({ ...MORNING, sections: [{ key: "risk", more: 0, lines: [owed(1), owed(2)] }, { key: "yes", more: 0, lines: [offer] }] });
  await waitFor(() => expect(beside("Dana Lark: drawing 2")).toBe("A day late"));
  expect(screen.getByRole("button", { name: "Remind me" })).toBeInTheDocument();
});

test("the card's first lines show once the brief and the list have each been in, though one of them is asked again meanwhile (S-3177)", async () => {
  let asked = 0;
  let letQueue = (_: unknown) => {};
  const waits = new Promise((done) => (letQueue = done));
  const { client } = await show(told(owed(1), owed(2)), {
    "GET today/queue": () => waits,
    // The first answer comes, and the one asked for after it never does.
    "GET brief": () => (asked++ === 0 ? told(owed(1), owed(2)) : new Promise(() => {})),
  }, {}, false);
  const body = () => document.querySelector("[data-settling]");
  await waitFor(() => expect(body()).not.toBeNull());
  void client.invalidateQueries({ queryKey: ["brief"] });
  await waitFor(() => expect(asked).toBe(2));
  letQueue([]);
  await waitFor(() => expect(body()).toBeNull());
  expect(cardText()).toContain("drawing 2");
});

test("what the person does to the brief itself shows at once: a reminder they set is no longer offered", async () => {
  const user = userEvent.setup();
  let now = MORE;
  await show(MORE, { "GET brief": () => now, "POST reminders/ACT-7": () => ({ changeset: "CS-5" }) });
  const offer = await screen.findByRole("button", { name: "Remind me" });
  now = { ...MORE, sections: [MORE.sections[0]] };
  await user.click(offer);
  await waitFor(() => expect(screen.queryByText(/Set a reminder/)).toBeNull());
});

test("the sentence is one that fits: a long detail gives way to the next, and with none that fits there is no sentence", async () => {
  const long = (n: number) => line({ key: `fact:${n}`, kind: "fact", text: `${"The harbor works begin beside the old customs house and the north quay ".repeat(3)}${n}`, link: { kind: "fact", id: `FACT-${n}` } });
  await show({ ...MORNING, sections: [{ key: "changed", more: 0, lines: [long(1), line({ key: "fact:2", kind: "fact", text: "The fair opens on Monday", link: { kind: "fact", id: "FACT-2" } })] }] });
  await waitFor(() => expect(sentenceOf()).toHaveTextContent("The fair opens on Monday."));
  cleanup();
  await show({ ...MORNING, sections: [{ key: "changed", more: 0, lines: [long(1), long(2)] }] });
  await waitFor(() => expect(sectionsOf()).toHaveLength(1));
  expect(sentenceOf()).toBeNull();
});

test("the sentence is never about something Today's list above already has", async () => {
  const own = (n: number) => line({ key: `own:ACT-${n}`, kind: "own_due", text: `Send letter ${n}`, state: "today", day: "2026-10-20", days: 0, link: { kind: "action", id: `ACT-${n}` } });
  await show(told(own(1), own(2)), { "GET today/queue": () => [queued({ key: "overdue", kind: "overdue", group: "review", actions: ["ACT-1"] })] });
  await waitFor(() => expect(sentenceOf()).toHaveTextContent("Send letter 2 is due today."));
});

test("goals are the week's briefing alone: a morning and an evening that carry them show none", async () => {
  const goals = { ...GOALS_PROPOSED, confirmed: true, goals: ["Ship the proof"], proposed: [] };
  for (const brief of [MORNING, EVENING]) {
    await show({ ...brief, goals });
    await screen.findByRole("heading", { level: 2, name: /Morning brief|Evening wrap-up/ });
    expect(cardText()).not.toContain("Ship the proof");
    expect(screen.queryByRole("button", { name: "Change" })).toBeNull();
    cleanup();
  }
  expect(hasBrief({ ...QUIET, goals }, "ws")).toBe(false);
});

test("a line's side is said only while the lines shown are on more than one", async () => {
  const sides: S["SideView"][] = [
    { project: "PRJ-first", kind: "business", name: "Orchard Press", removable: false, filed: 0 },
    { project: "PRJ-second", kind: "job", name: "Lantern Works", removable: false, filed: 0 },
  ];
  const setup = { "GET setup/business": () => ({ business: true, name: "Orchard Press", personal: "PRJ-personal", sides, chosen: "work" }) };
  await show(told(owed(1), owed(2, { side: "PRJ-first" }), owed(3, { side: "PRJ-second" })), setup);
  await waitFor(() => expect(beside("Dana Lark: drawing 2")).toBe("A day late · Orchard Press"));
  expect(beside("Dana Lark: drawing 3")).toBe("A day late · Lantern Works");
  cleanup();
  await show(told(owed(1), owed(2, { side: "PRJ-first" }), owed(3, { side: "PRJ-first" })), setup);
  await waitFor(() => expect(beside("Dana Lark: drawing 2")).toBe("A day late"));
});
