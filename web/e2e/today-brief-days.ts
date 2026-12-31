// Four days for Today's brief card, served by the test, so each is exactly the day it names: an ordinary morning with a source behind, a
// quiet morning, an evening and the start of a week. Every one carries the week's goals, which Today shows in one place.
import type { Page } from "@playwright/test";

type Json = Record<string, unknown>;
export const DAYS = ["day", "quiet", "evening", "monday"] as const;
export type Day = (typeof DAYS)[number];
export const GOALS = ["Send the cover files to the printer by Wednesday", "Agree the index with Dana Lark"];
/** News that a day has when it is served with something asked of the person: its to-do is closed later. */
export const CLOSED_LATER = { todo: "ACT-91", words: "Riley Quinn asked to confirm the room for the proof review" };

const WORK = "PRJ-1";
const HOME = "PRJ-0";
const after = (day: string, n: number) => new Date(Date.parse(`${day}T00:00:00Z`) + n * 86_400_000).toISOString().slice(0, 10);
/** A day as a message writes it: "Friday, January 1". */
const named = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric", timeZone: "UTC" });
const line = (over: Json): Json => ({ ready: false, you: false, closed: false, on_today_line: false, statement: "confirmed", subjects: [], related: [], ...over });
const source = (n: number, status: string) => ({ source: `SRC-${n}`, label: `Mailbox ${n}`, status, last_checked_at: null, unprocessed: 0, tied_older: 0 });
const CURRENT = { state: "ready", sources: [source(1, "current")], gaps: [], checked_by: null, unprocessed: 0, new_unprocessed: 0 };
const BEHIND = { state: "preparing", sources: [1, 2, 3, 4, 5].map((n) => source(n, n < 3 ? "waiting" : "current")), gaps: ["SRC-1", "SRC-2"], checked_by: null, unprocessed: 0, new_unprocessed: 0 };
const fact = (id: number, text: string, day: string, side: string) => line({ key: `fact:FACT-${id}`, kind: "fact", text, detail: text, day, side, link: { kind: "fact", id: `FACT-${id}` } });
const todo = (id: number, over: Json) => line({ link: { kind: "action", id: `ACT-${id}` }, side: WORK, ...over });

/** The line about something asked of the person overnight (`CLOSED_LATER`). */
const ASKED = todo(91, { key: "asked:ACT-91", kind: "requested_action", text: "confirm the room for the proof review", person_name: "Riley Quinn", todo: CLOSED_LATER.todo });

/** What the server answers for a day: the brief, Today's list and the week ahead. */
export function served(kind: Day, today: string): { brief: Json; queue: Json[]; week: Json } {
  const on = (n: number) => after(today, n);
  const goals = { first: today, last: on(4), confirmed: kind !== "monday", goals: kind === "monday" ? [] : GOALS, proposed: kind === "monday" ? GOALS : [], proposed_sides: [], fewest: 1, most: 5, offer: "offered", can_offer: false, editable: true };
  const sections: Record<Day, Json[]> = {
    day: [
      {
        key: "changed",
        more: 0,
        lines: [
          line({ key: "closed:ACT-90", kind: "closed", text: "Check whether the package has arrived", person_name: "Shoply", side: HOME, link: { kind: "action", id: "ACT-90" } }),
          fact(2, `Your card's statement balance is paid by autopay ${on(3).slice(5, 7)}/${on(3).slice(8)}/${on(3).slice(0, 4)}`, on(3), HOME),
          fact(3, "The video subscription billed through your phone's store ends unless you renew it", on(10), HOME),
          fact(4, "The parking permit now runs to the end of June", on(170), HOME),
        ],
      },
      {
        key: "risk",
        more: 0,
        lines: [line({ key: "dated:FACT-1", kind: "dated", change: "expiry", text: `About 1,700 of your reward points expire on ${named(on(2))}`, day: on(2), days: 2, side: HOME, link: { kind: "fact", id: "FACT-1" } })],
      },
      {
        key: "prepare",
        more: 0,
        lines: [
          line({ key: "prepare:EVT-1", kind: "prepare", text: "Call with Dana Lark", at: "10:30", day: today, count: 1, side: WORK, link: { kind: "event", id: "EVT-1" }, related: [line({ key: "commitment:1", kind: "commitment", change: "promised_to", person_name: "Dana Lark", text: "the floor plan comments", day: today })] }),
          line({ key: "prepare:EVT-2", kind: "prepare", text: "Proof review", at: "13:30", day: today, count: 2, side: WORK, link: { kind: "event", id: "EVT-2" } }),
        ],
      },
      {
        key: "yes",
        more: 0,
        lines: [
          line({ key: "remind:ACT-7", kind: "yes", change: "reminder_offer", text: "Pay the studio rent", day: on(1), at: "09:00", when: `${on(1)}T09:00:00Z`, side: WORK, link: { kind: "action", id: "ACT-7" } }),
          line({ key: "digest:stale:ACT-3", kind: "digest", change: "stale", count: 1, text: "Tidy the style sheet", queue: "stale:ACT-3", side: WORK }),
        ],
      },
    ],
    quiet: [{ key: "changed", more: 0, lines: [line({ key: "invitation:EVT-3:moved", kind: "invitation", change: "moved", text: "Proof review", day: today, at: "15:00", from_day: today, from_at: "13:30", side: WORK, link: { kind: "event", id: "EVT-3" } })] }],
    evening: [
      { key: "done", more: 0, lines: ["Pay the flat's maintenance", "Send Dana Lark the cover finish", "Answer Marco Orrin about the print date"].map((text, n) => todo(20 + n, { key: `done:ACT-${20 + n}`, kind: "done", text, you: true, side: n === 0 ? HOME : WORK })) },
      { key: "carried", more: 0, lines: ["Comments on the floor plan", "Send the index questions to Dana Lark"].map((text, n) => todo(30 + n, { key: `carried:ACT-${30 + n}`, kind: "carried", text, day: today })) },
    ],
    monday: [],
  };
  const message = kind === "monday" ? { state: "draft", to: [{ person: "PER-9", name: "Dana Lark" }], text: "Hello Dana,\n\nThe cover files go out on Wednesday.\n" } : null;
  const form = kind === "evening" || kind === "monday" ? kind : "morning";
  const row = (n: number, words: string, side: string, over: Json = {}) => ({ from_day: on(n), to_day: null, words, kind: "meeting", side, link: { kind: "event", id: `EVT-${40 + n}-${words.length}` }, ...over });
  const listed = (n: number, text: string) => ({ untrusted: false, unpriced: 0, actions: [], questions: [`Q-${n}`], outcome: {}, count: 1, key: `decision:Q-${n}`, group: "decide", kind: "decision", text, question: `Q-${n}` });
  return {
    brief: { form, day: today, forms: kind === "monday" ? ["monday", "morning"] : [form], quiet: false, afternoon_from_hour: 12, evening_from: "17:00", on_today: 0, revision: "r1", prepared_at: null, coverage: kind === "day" ? BEHIND : CURRENT, sections: sections[kind], goals, message },
    queue: [listed(1, "Decide the cover finish: matte or soft-touch"), ...(kind === "day" ? [listed(2, "Take the printer's later date?"), listed(3, "Order the paper samples again?")] : kind === "monday" ? [listed(2, "Take the printer's later date?")] : [])],
    week: {
      first: today,
      last: on(6),
      state: "read",
      sentence: "The cover files go to the printer on Wednesday, and Thursday is mostly the studio visit.",
      rows: [row(1, "Proof review with Marco Orrin", WORK, { at: "13:30" }), row(2, "Cover files due at the printer", WORK, { kind: "task" }), row(3, "Studio visit", WORK, { at: "10:00" })],
      more: [row(3, "The lamp you ordered arrives", HOME, { kind: "delivery" }), row(4, "Dentist", HOME, { at: "14:30" }), row(5, "The video subscription ends", HOME), row(6, "The parking permit needs a new photo", HOME)],
      read_again: true,
      days_off: [],
      working_days: 5,
    },
  };
}

/** The brief with the line about something asked of the person first in its news. */
export function withAsked(brief: Json): Json {
  const sections = brief.sections as Array<{ key: string; lines: Json[] }>;
  return { ...brief, sections: sections.map((x) => (x.key === "changed" ? { ...x, lines: [ASKED, ...x.lines] } : x)) };
}

/** Serves a day to the page. `state.brief` and `state.closed` are read at every request, so a test changes them while the page is open. */
export async function serveDay(page: Page, kind: Day, today: string): Promise<{ brief: Json; closed: Record<string, string> }> {
  const { brief, queue, week } = served(kind, today);
  const state = { brief, closed: {} as Record<string, string> };
  await page.route(/\/api\/brief(\?.*)?$/, (route) => {
    // The right column asks for the week's form whatever is due, to know the goals.
    const asked = new URL(route.request().url()).searchParams.get("form");
    return route.fulfill({ json: asked ? { ...state.brief, form: asked } : state.brief });
  });
  await page.route(/\/api\/brief\/closed\?/, (route) => route.fulfill({ json: { closed: state.closed } }));
  await page.route("**/api/brief/seen", (route) => route.fulfill({ json: { ok: "seen" } }));
  await page.route("**/api/week-ahead", (route) => route.fulfill({ json: week }));
  await page.route("**/api/today/queue**", (route) => route.fulfill({ json: queue }));
  const entry = (n: number, title: string, from: string, to: string) => ({ snapshot: `EVT-7${n}`, source: "", title, start: `${today}T${from}:00`, end: `${today}T${to}:00`, all_day: false, where: null, link: null, cancelled: false, days: [today], own: true, open_items: 0, agenda: [], views: [], also_in: [] });
  await page.route("**/api/today/agenda", (route) => route.fulfill({ json: [entry(1, "Index check with Dana Lark", "11:00", "11:30"), entry(2, "Studio planning", "14:00", "15:00")] }));
  await page.route(/\/api\/setup$/, (route) => route.fulfill({ json: { finished: true, steps: [], settled: 0, total: 0 } }));
  await page.route("**/api/setup/business**", (route) =>
    route.fulfill({
      json: {
        business: true,
        name: "Northwind Clinic",
        personal: HOME,
        sides: [
          { project: WORK, kind: "job", name: "Work", removable: false, filed: 0 },
          { project: "PRJ-2", kind: "business", name: "Northwind Clinic", removable: false, filed: 0 },
        ],
        chosen: null,
      },
    }),
  );
  return state;
}
