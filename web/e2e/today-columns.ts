// What the checks of Today's columns share (design 7.7), so Chromium and WebKit, the engine of the Mac app's window, are held to the
// same: a quiet evening served by the test (one line in the list, four messages in, one delivery), or a list as long as asked, and where
// each part stands.
import { COLUMN_MIN, PANE_FROM } from "../src/lib/widths";
import { type Page, type Route } from "@playwright/test";
import { serverDay } from "./test";

const line = { untrusted: false, unpriced: 0, actions: [] as string[], questions: ["Q-1"], outcome: {}, count: 1, key: "decision:Q-1", group: "decide", kind: "decision", text: "Cover finish for the hardcover: matte or soft-touch?", question: "Q-1" };
const questions = ["Cover finish for the hardcover: matte or soft-touch?", "Which printer gets the reprint?", "Is the index in by Friday?", "Two proofs or three?", "Who reads the last chapter?"];
const review = {
  untrusted: false, unpriced: 0, actions: [] as string[], questions: [] as string[], count: 1, key: "review:REQ-1", group: "review", kind: "review", request: "REQ-1", changeset: "CS-1", changesets: ["CS-1"], outcome: { actions_added: 1 },
  title: { kind: "email", person_name: "Robin Sample", topic: "spine options" },
  items: [{ untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, count: 1, key: "item:CS-1:0", group: "review", kind: "batch_item", what: "action", text: "Send two spine options", request: "REQ-1", changeset: "CS-1", op: 0 }],
};
const messages = ["Spine options for the hardcover", "Your order is on its way", "The proof copies have arrived", "A question about the index"];

/** Serves the quiet evening. `held` answers a read later, by the last part of its address, for a check of the page as it loads.
 * `right` false leaves nothing for the right column but what setup has. */
export async function serveEvening(page: Page, base: string | undefined, over: { held?: Record<string, number>; right?: boolean; lines?: number; events?: number; titles?: string[]; sender?: string } = {}) {
  const today = await serverDay(base);
  const answer = (path: string, json: unknown) =>
    page.route(new RegExp(`/api/${path}(\\?.*)?$`), async (route: Route) => {
      const wait = over.held?.[path] ?? 0;
      if (wait) await new Promise((done) => setTimeout(done, wait));
      await route.fulfill({ json });
    });
  // As many lines in each card as a fresh install shows, whatever the made-up workspace is set to.
  await page.route("**/api/runtime-config", async (route) => route.fulfill({ json: { ...(await (await route.fetch()).json()), rail_rows: 3 } }));
  const right = over.right !== false;
  await answer("today/queue", over.lines ? Array.from({ length: over.lines }, (_, n) => ({ ...line, text: questions[n % questions.length], key: `decision:Q-${n + 1}`, questions: [`Q-${n + 1}`] })) : [line, review].slice(0, over.held ? 1 : 2));
  await answer("today/learning", { active: false, state: "none", read: 0, of: 0, reason: null, until: null });
  await answer("brief", right
    ? { form: "afternoon", day: today, forms: ["afternoon"], quiet: false, afternoon_from_hour: 0, evening_from: "17:00", on_today: 0, revision: "r1", goals: null, message: null, sections: [{ key: "changed", more: 0, lines: [{ key: "since:1", kind: "moved", ready: false, you: false, on_today_line: false, text: "Send the draft", change: "said", day: today, statement: "confirmed" }] }] }
    : { form: null, day: today, forms: [], quiet: true, afternoon_from_hour: 0, evening_from: "17:00", on_today: 0, sections: [], goals: null, message: null });
  await answer("followups", [{ person: null, name: "You", is_pm: true, actions: [], message: "", to_send: 0, questions: questions.map((title, n) => ({ id: `Q-${n + 1}`, title, text: "", links: [], kind: "decision", status: "open", sent: null, waiting_days: null, chase_due: false, chases: 0, about: null, options: [] })) }]);
  await answer("week-ahead", { first: today, last: today, state: "empty", sentence: null, rows: [], read_again: true, days_off: right ? [{ day: today, reason: "Founders' Day" }] : [], working_days: 4 });
  const delivery = { snapshot: "EVT-1", source: "", title: "Bookshop delivery: three signed novels", start: today, end: null, all_day: true, where: null, link: null, cancelled: false, days: [today], own: true, open_items: 0, agenda: [], views: [], also_in: [] };
  // A full day is as many meetings as asked, an hour each from nine: each has a place, and the second is called something long.
  const day = Array.from({ length: over.events ?? 0 }, (_, n) => ({ ...delivery, snapshot: `EVT-${n + 2}`, title: n === 1 ? "Read through the spring list with the printer and the cover designer" : `Meeting ${n + 1}`, start: `${today}T${String(9 + n).padStart(2, "0")}:00:00`, end: `${today}T${String(9 + n).padStart(2, "0")}:45:00`, all_day: false, where: "Room 4" }));
  await answer("today/agenda", over.events ? day : [delivery]);
  await answer("today/arrived", { items: (over.titles ?? messages).map((title, n) => ({ snapshot: `SNAP-${n}`, source: "mail-1", title, sender: over.sender ?? "Robin Sample", received: `${today}T0${n + 1}:15:00`, unread: n < 2, version: 1 })), total: 4, mailboxes: [{ source: "mail-1", count: 4 }], left_out: 0, set_aside: 0 });
}

export interface Box { left: number; right: number; top: number; bottom: number }
export interface Places { list: Box; schedule: Box; cameIn: Box; brief: Box | null; setup: Box | null; sideways: number; width: number }

/** Where each part of Today stands on the page, all from the same layout. */
export const places = (page: Page): Promise<Places> =>
  page.evaluate(() => {
    const box = (el: Element | null | undefined) => {
      const r = el?.getBoundingClientRect();
      return r && r.height > 0 ? { left: Math.round(r.left), right: Math.round(r.right), top: Math.round(r.top + window.scrollY), bottom: Math.round(r.bottom + window.scrollY) } : null;
    };
    const part = (selector: string) => box(document.querySelector(selector));
    return {
      list: box(document.querySelector("[data-queue-line]")?.closest("[data-region]"))!,
      schedule: part('[data-col="schedule"]')!,
      cameIn: part('[data-col="arrived"]')!,
      brief: part("[data-today-center] [data-brief]"),
      setup: part("[data-setup-card]"),
      sideways: document.documentElement.scrollWidth - window.innerWidth,
      width: window.innerWidth,
    };
  });

/** What is wrong with the columns at the window's width: what needs the person, setup and the brief stand in the wide column, the schedule
 * is first in the narrow one with Came in under it, and with room for one column they follow one another in that same order. */
export function wrongColumns(p: Places): string[] {
  const wrong: string[] = [];
  const say = (bad: boolean, what: string) => void (bad && wrong.push(`${p.width}px: ${what}`));
  say(p.sideways > 0, `the page scrolls sideways by ${p.sideways}`);
  if (!p.brief || !p.setup) return [...wrong, `${p.width}px: a part is missing (${JSON.stringify(p)})`];
  for (const part of [p.setup, p.brief]) say(part.left !== p.list.left || part.right !== p.list.right, "setup and the brief are as wide as the list");
  say(p.setup.top < p.list.bottom, "setup is under the list");
  say(p.brief.top < p.setup.bottom, "the brief is under setup");
  say(p.cameIn.left !== p.schedule.left || p.cameIn.right !== p.schedule.right, "Came in is as wide as the schedule");
  say(p.cameIn.top < p.schedule.bottom, "Came in is under the schedule");
  if (p.width >= PANE_FROM) {
    say(p.schedule.left < p.list.right, "the schedule is in the right column");
    say(p.schedule.top !== p.list.top, "the schedule starts where the list does");
    const room = p.schedule.right - p.schedule.left;
    say(room < COLUMN_MIN || room > 440, `the right column is ${room} wide`);
  } else {
    say(p.schedule.top < p.brief.bottom, "the schedule is under the brief");
    say(p.schedule.left !== p.list.left || p.schedule.right !== p.list.right, "every part is as wide as the list");
  }
  return wrong;
}
