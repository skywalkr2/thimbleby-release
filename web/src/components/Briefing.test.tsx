import "@testing-library/jest-dom/vitest";
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { clockTime, day, wallTime } from "../lib/dates";
import { fakeApi, Refuse, renderApp, type Routes } from "../test-utils";
import { Briefing } from "./Briefing";

// The briefing page (design 6.32, 7.7; S-0932): the brief in full, in the addendum's order, with each change's consequence under
// it, what it rests on said first while a source is behind, a quiet day said plainly and on what it rests, and the page held
// still while the brief changes behind it. Opening it reads and writes nothing.

type Brief = S["BriefView"];
type Line = S["BriefLineView"];
type Coverage = S["BriefCoverageView"];

const line = (over: Partial<Line> & Pick<Line, "key" | "kind">): Line => ({ ready: false, you: false, closed: false, on_today_line: false, statement: "confirmed", related: [], ...over });
const source = (over: Partial<S["BriefSourceCoverageView"]> & Pick<S["BriefSourceCoverageView"], "source" | "label" | "status">): S["BriefSourceCoverageView"] => ({ last_checked_at: null, unprocessed: 0, tied_older: 0, ...over });

const MAIL = source({ source: "SRC-1", label: "Mail", status: "current", last_checked_at: "2026-10-20T08:42:00-04:00" });
const READY: Coverage = { state: "ready", sources: [MAIL], gaps: [], checked_by: MAIL.last_checked_at, unprocessed: 0, new_unprocessed: 0 };
const CALENDAR = source({ source: "SRC-2", label: "Studio calendar", status: "waiting", last_checked_at: "2026-10-19T16:40:00-04:00", why: "check_throttled", until: "2099-10-20T09:05:00-04:00" });
const BEHIND: Coverage = { state: "preparing", sources: [MAIL, CALENDAR], gaps: ["SRC-2"], checked_by: CALENDAR.last_checked_at, unprocessed: 0, new_unprocessed: 0 };

const MOVED = line({
  key: "invitation:EVT-9:moved",
  kind: "invitation",
  change: "moved",
  text: "Proof review",
  day: "2026-10-22",
  at: "15:00",
  from_day: "2026-10-21",
  from_at: "10:00",
  link: { kind: "event", id: "EVT-9" },
  related: [line({ key: "consequence:EVT-9:EVT-4:clash_made", kind: "consequence", statement: "consequence", change: "clash_made", text: "Proof review", other: "Dentist", at: "15:00", day: "2026-10-22", link: { kind: "event", id: "EVT-4" } })],
});
const DECISION = line({ key: "yes:decision:Q-1", kind: "yes", statement: "proposed", queue: "decision:Q-1", text: "Accept the later date?" });
const NEWS = line({ key: "since:1", kind: "requested_action", text: "Bring the record", person_name: "Pat Example" });
const PREPARE = line({
  key: "prepare:EVT-5:2026-10-20",
  kind: "prepare",
  statement: "consequence",
  text: "Planning call",
  at: "10:00",
  day: "2026-10-20",
  count: 2,
  link: { kind: "event", id: "EVT-5" },
  related: [
    line({ key: "commitment:EVT-5:ACT-1", kind: "commitment", change: "promised_to", person_name: "Quinn Rivera", text: "a staffing answer", day: "2026-10-20", link: { kind: "action", id: "ACT-1" } }),
    line({ key: "commitment:EVT-5:ACT-2", kind: "commitment", change: "promised_by", person_name: "Quinn Rivera", text: "an availability note", day: "2026-10-19", link: { kind: "action", id: "ACT-2" } }),
  ],
});
const DONE = line({ key: "done:ACT-7", kind: "done", statement: "done", text: "the vaccination record", you: true, link: { kind: "action", id: "ACT-7" } });
const DOUBT = line({
  key: "doubt:PRJ-1:2026-10-27",
  kind: "doubted_claim",
  text: "Harbor plan",
  detail: "Available for onboarding on Oct 27",
  day: "2026-10-27",
  change: "moved",
  link: { kind: "project", id: "PRJ-1" },
  related: [line({ key: "evidence:EVT-3", kind: "evidence", change: "moved", text: "Onboarding", day: "2026-11-03", when: "2026-10-20T07:00:00-04:00", link: { kind: "event", id: "EVT-3" } })],
});

const BUSY: Brief = {
  form: "morning",
  day: "2026-10-20",
  forms: ["morning"],
  quiet: false,
  afternoon_from_hour: 12, evening_from: "17:00",
  on_today: 0,
  revision: "r1",
  prepared_at: "2026-10-20T08:45:00-04:00",
  coverage: BEHIND,
  sections: [
    { key: "changed", more: 0, lines: [MOVED, NEWS, DOUBT] },
    { key: "prepare", more: 0, lines: [PREPARE] },
    { key: "yes", more: 0, lines: [DECISION] },
    { key: "done", more: 0, lines: [DONE] },
  ],
};
const QUIET: Brief = { ...BUSY, quiet: true, coverage: READY, sections: [], revision: "q1" };

const props = () => ({ onBack: vi.fn(), onOpenRecord: vi.fn(), onOpenView: vi.fn(), onOpenLine: vi.fn() });

function page(brief: () => Brief, extra: Routes = {}) {
  const calls = fakeApi({ "GET brief": brief, "GET today/queue": () => [], "GET meetings/EVT-5/prep": () => ({ event: "EVT-5", title: "Planning call", start: "2026-10-20T10:00:00-04:00", untrusted: false, over: false, coming: [], people: [], note: { state: "draft" } }), ...extra });
  const handlers = props();
  const shown = renderApp(<Briefing {...handlers} />);
  return { calls, handlers, client: shown.client };
}

// Times are said against today, so the tests run on the day the fixtures were checked.
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-10-20T14:00:00Z") });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const region = (name: string) => document.querySelector<HTMLElement>(`[data-part="${name}"]`) as HTMLElement;

test("the page reads the consequence first, then what to prepare, then the decision, and the state of the briefing last", async () => {
  page(() => BUSY);
  expect(await screen.findByRole("heading", { level: 1, name: "Daily briefing" })).toBeInTheDocument();
  await waitFor(() => expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual(["What matters today", "Prepare next", "Decision waiting", "What you might have missed", "Already taken care of", "A claim to check", "Source coverage"]));
  // The headline is the consequence itself, with the confirmed change under it; no coverage box is drawn in the main column.
  const lead = document.querySelector<HTMLElement>("[data-lead]") as HTMLElement;
  expect(lead.querySelector("[data-consequence]")).toHaveTextContent(/Proof review now overlaps Dentist at/);
  expect(lead.compareDocumentPosition(region("coming"))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  expect(region("coming").compareDocumentPosition(region("decision"))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  expect(document.querySelector("[data-coverage]")).toBeNull();
  expect(document.querySelector("[data-gap-summary]")).toBeNull();
});

test("the first change with a consequence leads: the consequence is the headline, the confirmed change and its evidence link are under it", async () => {
  const user = userEvent.setup();
  const { handlers } = page(() => BUSY);
  const lead = await waitFor(() => {
    const found = document.querySelector<HTMLElement>("[data-lead]");
    if (!found) throw new Error("not drawn");
    return found;
  });
  expect(lead).toHaveAttribute("data-line", "invitation:EVT-9:moved");
  expect(lead.querySelector("[data-consequence]")).toHaveTextContent("Possible consequence: Proof review now overlaps Dentist at");
  expect(within(lead).getByText("Confirmed change")).toBeInTheDocument();
  expect(lead).toHaveTextContent(/Proof review moved from/);
  // One control to the row, opening the changed record.
  expect(within(lead).getAllByRole("button")).toHaveLength(1);
  await user.click(within(lead).getByRole("button", { name: /Open the evidence/ }));
  expect(handlers.onOpenRecord).toHaveBeenCalledWith("event", "EVT-9");
  // The decision and the done line say their kind in words too, and a meeting to prepare for carries none.
  expect(within(region("decision")).getByText("Proposed")).toBeInTheDocument();
  expect(within(region("done")).getByText("Done")).toBeInTheDocument();
  expect(region("coming").querySelector("[data-statement-label]")).toBeNull();
});

test("only one change leads: a further consequence is a normal item with its consequence first, and a change with none is shown as the confirmed change", async () => {
  const second = line({
    key: "invitation:EVT-8:moved",
    kind: "invitation",
    change: "moved",
    text: "Design sync",
    day: "2026-10-22",
    at: "11:00",
    from_day: "2026-10-22",
    from_at: "09:00",
    related: [line({ key: "consequence:EVT-8:EVT-2:clash_made", kind: "consequence", statement: "consequence", change: "clash_made", text: "Design sync", other: "Gym", at: "11:00", day: "2026-10-22" })],
  });
  const plain = line({ key: "invitation:EVT-7:moved", kind: "invitation", change: "moved", text: "Venue visit", day: "2026-10-22", at: "13:00", from_day: "2026-10-22", from_at: "12:00", link: { kind: "event", id: "EVT-7" } });
  page(() => ({ ...BUSY, coverage: READY, sections: [{ key: "changed", more: 0, lines: [MOVED, second, plain] }] }));
  await waitFor(() => expect(document.querySelector("[data-lead]")).not.toBeNull());
  expect(document.querySelectorAll("[data-lead]")).toHaveLength(1);
  const item = document.querySelector<HTMLElement>('[data-line="invitation:EVT-8:moved"]') as HTMLElement;
  expect(item.closest("[data-lead]")).toBeNull();
  expect(item.querySelector("[data-consequence]")).toHaveTextContent("Design sync now overlaps Gym at");
  expect(item.querySelector("[data-consequence]")?.compareDocumentPosition(item.querySelector("[data-statement-label]") as Element)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  const bare = document.querySelector<HTMLElement>('[data-line="invitation:EVT-7:moved"]') as HTMLElement;
  expect(bare.querySelector("[data-consequence]")).toBeNull();
  expect(within(bare).getByText("Confirmed change")).toBeInTheDocument();
  expect(bare).toHaveTextContent("Venue visit moved from");
});

test("a day whose changes carry no consequence has no lead, and its changes are plain confirmed changes", async () => {
  const plain = line({ key: "invitation:EVT-7:moved", kind: "invitation", change: "moved", text: "Venue visit", day: "2026-10-22", at: "13:00", from_day: "2026-10-22", from_at: "12:00" });
  page(() => ({ ...BUSY, coverage: READY, sections: [{ key: "changed", more: 0, lines: [plain] }] }));
  await waitFor(() => expect(region("matters")).not.toBeNull());
  expect(document.querySelector("[data-lead]")).toBeNull();
  expect(within(region("matters")).getByRole("heading", { level: 2, name: "What matters today" })).toBeInTheDocument();
  expect(region("matters")).toHaveTextContent("Confirmed change");
});

test("a proposal opens Today's own line, and the page has no approve control of its own", async () => {
  const user = userEvent.setup();
  const { handlers } = page(() => BUSY);
  const decision = await waitFor(() => {
    const found = region("decision")?.querySelector<HTMLElement>('[data-line="yes:decision:Q-1"]');
    if (!found) throw new Error("not drawn");
    return found;
  });
  await user.click(within(decision).getByRole("button", { name: /See the decision/ }));
  expect(handlers.onOpenLine).toHaveBeenCalledWith("decision:Q-1");
  expect(screen.queryByRole("button", { name: /approve|send|keep/i })).toBeNull();
  // One control to a row.
  expect(within(decision).getAllByRole("button")).toHaveLength(1);
});

test("something only asked for is never called a promise, both ways (S-3235)", async () => {
  const asked = { ...PREPARE, related: PREPARE.related!.map((l) => ({ ...l, promised: false })) };
  page(() => ({ ...BUSY, sections: BUSY.sections.map((s) => ({ ...s, lines: s.lines.map((l) => (l.key === PREPARE.key ? asked : l)) })) }));
  const coming = await waitFor(() => {
    const found = region("coming");
    if (!found) throw new Error("not drawn");
    return found;
  });
  expect(coming).toHaveTextContent("For Quinn Rivera: a staffing answer");
  expect(coming).toHaveTextContent("From Quinn Rivera: an availability note");
  expect(coming).not.toHaveTextContent(/promised/i);
});

test("prepare next lists each meeting's open commitments, links its preparation and says a drafted note as it stands", async () => {
  const user = userEvent.setup();
  const { handlers, calls } = page(() => BUSY);
  const coming = await waitFor(() => {
    const found = region("coming");
    if (!found) throw new Error("not drawn");
    return found;
  });
  expect(coming.querySelector("[data-line]")).toHaveTextContent("Planning call");
  expect(coming.querySelector("[data-line]")).toHaveTextContent(clockTime("2026-10-20T10:00:00"));
  expect(coming).toHaveTextContent("You promised Quinn Rivera: a staffing answer");
  expect(coming).toHaveTextContent("Quinn Rivera promised you: an availability note");
  expect(await within(coming).findByText("A prep note is waiting below for you to read.")).toBeInTheDocument();
  await user.click(within(coming).getByRole("button", { name: /Open preparation/ }));
  expect(handlers.onOpenRecord).toHaveBeenCalledWith("event", "EVT-5");
  // Saying where the note stands starts nothing.
  expect(calls.filter((c) => c.route.startsWith("POST"))).toEqual([]);
});

test("a doubted claim is quoted with the evidence that calls it into question, its day and its link", async () => {
  const user = userEvent.setup();
  const { handlers } = page(() => BUSY);
  const doubted = await waitFor(() => {
    const found = region("doubted");
    if (!found) throw new Error("not drawn");
    return found;
  });
  expect(doubted).toHaveTextContent("Harbor plan: “Available for onboarding on Oct 27”");
  expect(doubted).toHaveTextContent("Evidence that calls it into question");
  expect(doubted).toHaveTextContent("Onboarding moved to");
  expect(doubted).toHaveTextContent("Changed");
  await user.click(within(doubted).getByRole("button", { name: "Open the evidence" }));
  expect(handlers.onOpenRecord).toHaveBeenCalledWith("event", "EVT-3");
});

test("while a source is behind, the side panel holds the gap with its last good check and when it is tried again, and what the rest rests on; the main column holds no coverage box", async () => {
  page(() => BUSY);
  const rail = await waitFor(() => {
    const found = document.querySelector<HTMLElement>("[data-briefing-state]");
    if (!found) throw new Error("not drawn");
    return found;
  });
  const gap = rail.querySelector<HTMLElement>('[data-source="SRC-2"]') as HTMLElement;
  expect(gap).toHaveAttribute("data-gap");
  expect(gap).toHaveTextContent("Studio calendar");
  expect(gap).toHaveTextContent("Waiting");
  expect(gap).toHaveTextContent("Last checked");
  expect(gap).toHaveTextContent("The service asked to slow down, so reading waits. Next try");
  expect(rail.querySelector('[data-source="SRC-1"]')).not.toHaveAttribute("data-gap");
  expect(rail.querySelector("[data-rests-on]")).toHaveTextContent(`Based on Mail, checked by ${clockTime("2026-10-20T08:42:00-04:00")}.`);
  expect(document.querySelector("[data-coverage]")).toBeNull();
});

test("on a phone a material gap is one short summary under the title, with a way to the details that lands on the state's heading", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: /max-width:\s*1023/.test(query), media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
  const user = userEvent.setup();
  page(() => BUSY);
  const summary = await waitFor(() => {
    const found = document.querySelector<HTMLElement>("[data-gap-summary]");
    if (!found) throw new Error("not drawn");
    return found;
  });
  expect(summary).toHaveTextContent("Studio calendar is waiting.");
  expect(summary).toHaveTextContent("Next try");
  // Near the top: before everything the brief says.
  expect(summary.compareDocumentPosition(document.querySelector("[data-lead]") as Element)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  // The prepared time is not told beside the source's check time.
  expect(summary).not.toHaveTextContent(/Prepared at/);
  await user.click(within(summary).getByRole("button", { name: "Source coverage" }));
  expect(screen.getByRole("heading", { level: 2, name: "Source coverage" })).toHaveFocus();
  vi.unstubAllGlobals();
});

test("with every source current a phone shows no gap summary", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: /max-width:\s*1023/.test(query), media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
  page(() => ({ ...BUSY, coverage: READY }));
  await screen.findByRole("heading", { level: 2, name: "What matters today" });
  expect(document.querySelector("[data-gap-summary]")).toBeNull();
  vi.unstubAllGlobals();
});

test("a source that was never checked says so, and a brief with no lines at all says what it waits for, never quiet", async () => {
  const never = source({ source: "SRC-3", label: "Garage calendar", status: "waiting" });
  page(() => ({ ...QUIET, quiet: false, coverage: { state: "preparing", sources: [never], gaps: ["SRC-3"], checked_by: null, unprocessed: 0, new_unprocessed: 0 } }));
  const row = await waitFor(() => {
    const found = document.querySelector<HTMLElement>('[data-briefing-state] [data-source="SRC-3"]');
    if (!found) throw new Error("not drawn");
    return found;
  });
  expect(row).toHaveTextContent("Never checked");
  expect(row).toHaveTextContent("It hasn't been checked yet.");
  expect(screen.getByText("Still preparing. The briefing is waiting for Garage calendar, so it can't say the day is quiet.")).toBeInTheDocument();
  expect(screen.queryByText(/No decisions need you/)).toBeNull();
  expect(screen.queryByText(/Nothing needs you/)).toBeNull();
});

test("Prepared at is told once, in the subtitle, and the side panel shows only the sources and their check times", async () => {
  page(() => BUSY);
  const rail = await waitFor(() => {
    const found = document.querySelector<HTMLElement>("[data-briefing-state]");
    if (!found) throw new Error("not drawn");
    return found;
  });
  const prepared = `Prepared at ${clockTime("2026-10-20T08:45:00-04:00")}`;
  expect(rail).not.toHaveTextContent("Prepared at");
  expect(screen.getAllByText(new RegExp(prepared))).toHaveLength(1);
  expect(document.querySelector("[data-page-header]")).toHaveTextContent(prepared);
  const mail = rail.querySelector<HTMLElement>('[data-source="SRC-1"]') as HTMLElement;
  expect(mail).toHaveTextContent("Up to date");
  expect(mail).toHaveTextContent(`Last checked ${clockTime("2026-10-20T08:42:00-04:00")}`);
  expect(rail.querySelector('[data-source="SRC-2"]')).toHaveTextContent("Waiting");
});

test("a move within one day says the two times alone, in the person's time format; a move across days keeps both dates", async () => {
  const same = line({ key: "invitation:EVT-6:moved", kind: "invitation", change: "moved", text: "Proof review", day: "2026-10-22", at: "15:00", from_day: "2026-10-22", from_at: "10:00" });
  const across = line({ key: "invitation:EVT-5:moved", kind: "invitation", change: "moved", text: "Venue visit", day: "2026-10-23", at: "13:00", from_day: "2026-10-22", from_at: "12:00" });
  page(() => ({ ...BUSY, coverage: READY, sections: [{ key: "changed", more: 0, lines: [same, across] }] }));
  const one = await waitFor(() => {
    const found = document.querySelector<HTMLElement>('[data-line="invitation:EVT-6:moved"]');
    if (!found) throw new Error("not drawn");
    return found;
  });
  expect(one).toHaveTextContent(`Proof review moved from ${wallTime("T10:00")} to ${wallTime("T15:00")}`);
  expect(one).not.toHaveTextContent(/Oct|Thu|Wed/);
  const two = document.querySelector<HTMLElement>('[data-line="invitation:EVT-5:moved"]') as HTMLElement;
  expect(two).toHaveTextContent(`${day("2026-10-22")} ${wallTime("T12:00")} to ${day("2026-10-23")} at ${wallTime("T13:00")}`);
});

test("a day verified quiet says so plainly and on what it rests, with no empty section", async () => {
  page(() => QUIET);
  const quiet = await screen.findByText(/^No decisions need you right now\. Based on Mail, checked by/);
  expect(quiet).toHaveAttribute("data-briefing-quiet", "quiet");
  expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual(["Source coverage"]);
  expect(document.querySelector("[data-part]")).toBeNull();
  expect(document.querySelector("[data-coverage]")).toBeNull();
});

test("opening the briefing makes no write and asks nothing of the assistant", async () => {
  const { calls } = page(() => BUSY);
  await screen.findByRole("heading", { level: 2, name: "What matters today" });
  await screen.findByText("A prep note is waiting below for you to read.");
  expect(calls.filter((c) => c.route.split(" ")[0] !== "GET")).toEqual([]);
});

test("a brief that changes while the page is open waits behind Show updated briefing and replaces what is shown only when asked", async () => {
  const user = userEvent.setup();
  let current: Brief = BUSY;
  const { client } = page(() => current);
  await screen.findByRole("heading", { level: 2, name: "What matters today" });
  expect(document.querySelector("[data-update]")).toBeNull();
  // The room is held, but no separator dangles at the end of the subtitle while nothing is offered.
  expect(document.querySelector("[data-page-header] p")?.textContent?.trim().endsWith("·")).toBe(false);
  // The slot holds its room before anything arrives.
  expect(document.querySelector("[data-update-room]")).not.toBeNull();
  current = { ...BUSY, revision: "r2", coverage: READY, sections: [{ key: "changed", more: 0, lines: [NEWS] }] };
  await act(async () => {
    await client.invalidateQueries({ queryKey: ["brief"] });
  });
  const show = await screen.findByRole("button", { name: "Show updated briefing" });
  // Nothing under the person changed.
  expect(document.querySelector("[data-briefing]")).toHaveAttribute("data-revision", "r1");
  expect(document.querySelector('[data-line="invitation:EVT-9:moved"]')).not.toBeNull();
  await user.click(show);
  await waitFor(() => expect(document.querySelector("[data-briefing]")).toHaveAttribute("data-revision", "r2"));
  expect(document.querySelector('[data-line="invitation:EVT-9:moved"]')).toBeNull();
  expect(screen.queryByRole("button", { name: "Show updated briefing" })).toBeNull();
});

test("typing in the week's goals keeps its words, focus and place when the brief changes behind it", async () => {
  const user = userEvent.setup();
  const goals: S["BriefGoalsView"] = { first: "2026-10-19", last: "2026-10-23", confirmed: false, goals: [], proposed: [], proposed_sides: [], fewest: 1, most: 5, offer: "none", can_offer: false, editable: true };
  let current: Brief = { ...QUIET, form: "monday", goals, coverage: READY, revision: "m1" };
  const { client } = page(() => current);
  await user.click(await screen.findByRole("button", { name: "Set goals" }));
  const box = await screen.findByRole("textbox", { name: "Goal 1" });
  await waitFor(() => expect(box).toHaveFocus());
  await user.type(box, "Ship the proof");
  current = { ...current, revision: "m2", coverage: BEHIND };
  await act(async () => {
    await client.invalidateQueries({ queryKey: ["brief"] });
  });
  await screen.findByRole("button", { name: "Show updated briefing" });
  expect(screen.getByRole("textbox", { name: "Goal 1" })).toHaveValue("Ship the proof");
  expect(screen.getByRole("textbox", { name: "Goal 1" })).toHaveFocus();
  expect(document.querySelector("[data-briefing-state] [data-gap]")).toBeNull();
});

const LENA = { person: "PER-9", name: "Lena Example" };
const WEEK_GOALS: S["BriefGoalsView"] = { first: "2026-10-19", last: "2026-10-23", confirmed: false, goals: [], proposed: [], proposed_sides: [], fewest: 1, most: 5, offer: "none", can_offer: false, editable: true };

/** A server that holds the week's goals: saving them changes the brief it answers with, as the real one does. */
function week(start: Brief) {
  const held = { brief: start, reads: [] as (string | null)[] };
  let revision = 1;
  const goals = ({ goals: list, seen }: S["BriefGoalsIn"]) => {
    const before = held.brief.goals?.goals ?? [];
    if (JSON.stringify(seen) !== JSON.stringify(before)) return new Refuse(409, "That changed since you last looked.", { "X-Cockpit-Needs": "look-again" });
    held.brief = { ...held.brief, revision: `w${(revision += 1)}`, goals: { ...WEEK_GOALS, confirmed: list.length > 0, goals: list } };
    return { previous: before, goals: list };
  };
  const routes: Routes = {
    "GET brief": (_body, query) => {
      held.reads.push(query?.get("form") ?? null);
      return held.brief;
    },
    "PUT brief/goals": (body) => goals(body as S["BriefGoalsIn"]),
  };
  return { held, routes };
}

test("goals saved on the page show there at once, and so does taking them back; what changed from outside still waits", async () => {
  const user = userEvent.setup();
  const { held, routes } = week({ ...QUIET, form: "monday", forms: ["monday", "morning"], goals: WEEK_GOALS, revision: "w1" });
  const { client } = page(() => held.brief, routes);
  await user.click(await screen.findByRole("button", { name: "Set goals" }));
  await user.type(await screen.findByRole("textbox", { name: "Goal 1" }), "Ship the proof");
  await user.click(screen.getByRole("button", { name: "Confirm goals" }));
  const block = () => document.querySelector<HTMLElement>("[data-block=goals]") as HTMLElement;
  await waitFor(() => expect(within(block()).getByRole("listitem")).toHaveTextContent("Ship the proof"));
  expect(screen.queryByRole("button", { name: "Show updated briefing" })).toBeNull();
  // Changed from outside after that: it waits.
  held.brief = { ...held.brief, revision: "outside", coverage: BEHIND };
  await act(async () => {
    await client.invalidateQueries({ queryKey: ["brief"] });
  });
  await screen.findByRole("button", { name: "Show updated briefing" });
  expect(document.querySelector("[data-briefing]")).toHaveAttribute("data-revision", "w2");
  // The person's own Undo shows at once too.
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(within(block()).queryByRole("listitem")).toBeNull());
  expect(screen.queryByRole("button", { name: "Show updated briefing" })).toBeNull();
});

test("asking for the message and saying who it is for show on the page at once", async () => {
  const user = userEvent.setup();
  const start: Brief = { ...QUIET, form: "monday", goals: null, message: { state: "ask", to: [], choices: [LENA] }, revision: "m1" };
  let current = start;
  page(() => current, {
    "POST brief/message/for": () => {
      current = { ...start, message: { state: "none", to: [LENA] }, revision: "m2" };
      return { changeset: "CS-1" };
    },
    "POST brief/message": () => {
      current = { ...start, message: { state: "working", to: [LENA] }, revision: "m3" };
      return { request: "REQ-1" };
    },
  });
  await user.selectOptions(await screen.findByRole("combobox", { name: "The person you report to" }), "PER-9");
  await user.click(screen.getByRole("button", { name: "This is who I report to" }));
  await user.click(await screen.findByRole("button", { name: "Draft the message" }));
  expect(await screen.findByText(/is drafting it/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Show updated briefing" })).toBeNull();
});

/** The week's goals saved in another window: the open page offers the newer brief and stays as it is. */
async function savedElsewhere(held: { brief: Brief }, client: { invalidateQueries: (of: { queryKey: string[] }) => Promise<void> }, goals: string[]) {
  held.brief = { ...held.brief, revision: "elsewhere", goals: { ...WEEK_GOALS, confirmed: true, goals } };
  await act(async () => {
    await client.invalidateQueries({ queryKey: ["brief"] });
  });
  await screen.findByRole("button", { name: "Show updated briefing" });
}

test("Confirm this goal on a page opened before the goals were saved in another window keeps those, and shows them (S-2558)", async () => {
  const user = userEvent.setup();
  const { held, routes } = week({ ...QUIET, form: "monday", goals: { ...WEEK_GOALS, proposed: ["Offer A"], proposed_sides: [null], offer: "offered" }, revision: "w1" });
  const { client } = page(() => held.brief, routes);
  await screen.findByRole("button", { name: "Confirm this goal" });
  await savedElsewhere(held, client, ["My saved goal"]);
  await user.click(screen.getByRole("button", { name: "Confirm this goal" }));
  expect(await screen.findByText(/changed somewhere else since you last looked, so nothing was saved/)).toBeInTheDocument();
  const block = () => document.querySelector<HTMLElement>("[data-block=goals]") as HTMLElement;
  await waitFor(() => expect(within(block()).getByRole("listitem")).toHaveTextContent("My saved goal"));
  expect(held.brief.goals?.goals).toEqual(["My saved goal"]);
  expect(screen.queryByRole("button", { name: "Confirm this goal" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
});

test("goals typed while others were saved in another window stay in the form beside those, and confirming again replaces them; Undo puts them back (S-2558)", async () => {
  const user = userEvent.setup();
  const { held, routes } = week({ ...QUIET, form: "monday", goals: WEEK_GOALS, revision: "w1" });
  const { client } = page(() => held.brief, routes);
  await user.click(await screen.findByRole("button", { name: "Set goals" }));
  await user.type(await screen.findByRole("textbox", { name: "Goal 1" }), "Ship the proof");
  await savedElsewhere(held, client, ["My saved goal"]);
  expect(document.querySelector("[data-goals-changed]")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Confirm goals" }));
  await waitFor(() => expect(document.querySelector("[data-goals-changed]")).toHaveTextContent("My saved goal"));
  expect(held.brief.goals?.goals).toEqual(["My saved goal"]);
  expect(screen.getByRole("textbox", { name: "Goal 1" })).toHaveValue("Ship the proof");
  await user.click(screen.getByRole("button", { name: "Confirm goals" }));
  await waitFor(() => expect(held.brief.goals?.goals).toEqual(["Ship the proof"]));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(held.brief.goals?.goals).toEqual(["My saved goal"]));
  expect(await screen.findByText("Undone.")).toBeInTheDocument();
});

test("a page opened with no form in its address keeps the form it opened with when the week's goals end that form's offer", async () => {
  const user = userEvent.setup();
  const monday: Brief = { ...QUIET, form: "monday", forms: ["monday", "morning"], goals: WEEK_GOALS, revision: "w1" };
  const { held, routes } = week(monday);
  // The server answers with the form that is due now when none is named: the morning's, once the goals are kept.
  const due = () => (held.brief.goals?.confirmed ? { ...BUSY, revision: "morning" } : held.brief);
  page(() => held.brief, { ...routes, "GET brief": (_body, query) => (query?.get("form") === "monday" ? held.brief : due()) });
  await user.click(await screen.findByRole("button", { name: "Set goals" }));
  await user.type(await screen.findByRole("textbox", { name: "Goal 1" }), "Ship the proof");
  await user.click(screen.getByRole("button", { name: "Confirm goals" }));
  await waitFor(() => expect(document.querySelector("[data-block=goals] li")).toHaveTextContent("Ship the proof"));
  expect(document.querySelector("[data-briefing]")).toHaveAttribute("data-briefing", "monday");
});

test("the form the address names is the one asked for and shown", async () => {
  const asked: (string | null)[] = [];
  fakeApi({ "GET brief": (_body, query) => (asked.push(query?.get("form") ?? null), { ...QUIET, form: "evening" }), "GET today/queue": () => [] });
  renderApp(<Briefing form="evening" {...props()} />);
  await waitFor(() => expect(document.querySelector("[data-briefing=evening]")).not.toBeNull());
  expect(new Set(asked)).toEqual(new Set(["evening"]));
});

test("a briefing that is not due yet says it appears at its time", async () => {
  page(() => ({ ...QUIET, form: null, forms: [], coverage: READY }));
  expect(await screen.findByText("Today's briefing isn't ready yet. It appears here at its time.")).toBeInTheDocument();
});

// The responsibility selector in the header (S-0932): the shared side choice, drawn beside the title, starting from Today's pick.
const SIDES = [
  { project: "PRJ-1", kind: "business", name: "Northwind Clinic", removable: false, filed: 0 },
  { project: "PRJ-2", kind: "job", name: "Lantern Row Studio", removable: false, filed: 0 },
];
const withSides = (): Routes => ({ "GET setup/business": () => ({ business: true, name: "Northwind Clinic", personal: "PRJ-0", sides: SIDES, chosen: null }), "GET views": () => [] });

const phoneWidth = () => vi.stubGlobal("matchMedia", (query: string) => ({ matches: /max-width/.test(query), media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));

describe("the side in the briefing", () => {
  afterEach(() => {
    window.localStorage.removeItem("cockpit:side-filter");
    vi.unstubAllGlobals();
  });

  test("the briefing draws no side control of its own, loaded or loading, on a desktop or a phone: the header's Filter by side is the one", async () => {
    window.localStorage.setItem("cockpit:side-filter", "PRJ-2");
    page(() => BUSY, withSides());
    expect(await screen.findByRole("heading", { level: 1, name: "Daily briefing" })).toBeInTheDocument();
    expect(screen.queryByRole("radio")).toBeNull();
    expect(screen.queryByRole("button", { name: /^Side: |^Filter by side/ })).toBeNull();
    cleanup();
    phoneWidth();
    page(() => new Promise<Brief>(() => undefined) as unknown as Brief, withSides());
    expect(await screen.findByRole("heading", { level: 1, name: "Daily briefing" })).toBeInTheDocument();
    expect(screen.queryByRole("radio")).toBeNull();
    expect(screen.queryByRole("button", { name: /^Side: |^Filter by side/ })).toBeNull();
  });
});
