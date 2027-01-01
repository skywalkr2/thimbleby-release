// The brief (design 6.32): a card of Today with the morning brief, the evening wrap-up or the Monday briefing, whichever is due.
// Built by rules on the server, so every line here is a kind and its values worded from the sheet. It is one column that reads down: the
// day in one sentence, then at most five lines in three groups, each group's name on the left and each line's day on the right, and the
// rest in place. What it drew stays as it is while it is read; a to-do finished meanwhile is marked, and nothing moves. "Done reading"
// closes it for the day, which is remembered in this browser only and is no signal of anything, and `BriefLink` brings it back. The
// Monday form also holds the week's goals, the week ahead and the message to whoever the person reports to.
import { plainDates } from "../lib/read";
import { useQuery } from "@tanstack/react-query";
import { createContext, Fragment, useContext, useEffect, useId, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { useIsNarrow } from "../lib/media";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { useAttention } from "../lib/attention";
import { copyMessage } from "../lib/copy";
import { fitsLead, inOrder, leadLines, linesOf, newSince, opening, recordOf, todoOf, withoutRepeats, type Lead, type Shown, type ShownGroup } from "../lib/brief-card";
import { clockDay, day, dayAndTime, partOfDay, soonDay, todayOn, wallTime, type PartOfDay } from "../lib/dates";
import { durationWords } from "../lib/duration";
import { chooseFilters } from "../lib/open-items";
import { onSide, setSideChoice, sideOfChoice, useSideFilter } from "../lib/sides";
import { briefingView, type View } from "../lib/views";
import { useMoney } from "../lib/money";
import { reveal } from "../lib/reveal";
import { showInOutgoing, useDraftAct, useSendOptions } from "../lib/acts";
import { useToasts } from "../lib/toasts";
import { useQueue, type QueueLine } from "../lib/today";
import { plainTitle, sameWords, saysDay, sentenceWords, shortTitle, wholeShortTitle, withoutDay } from "../lib/title-dates";
import { useWords } from "../lib/wording";
import { gapIsChoice, gapIsNoAccount, gapNames, gapSources, listOf, quietWords, verifiedQuiet } from "../lib/briefing-words";
import { useReadiness } from "../lib/ai-ready";
import { AddAccountButton } from "../ui/AddAccountButton";
import { Button } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { useLineTitle } from "./TodayQueue";
import { MoreButton } from "./RailPanel";
import { RowMenu, type MenuAction } from "./RowMenu";
import { rowHref, rowWhen, useReadAgain, useWeek } from "./WeekAhead";
import styles from "./BriefCard.module.css";
import { BehindNote, LeftOutNote } from "./DraftNotes";
import { Select } from "../ui/Select";
import { undone } from "../lib/undo-outcome";
import { changedSince } from "../lib/opened-version";

type Brief = S["BriefView"];
type Line = S["BriefLineView"];
type Form = NonNullable<Brief["form"]>;
type T = ReturnType<typeof useWords>["t"];
type Tn = ReturnType<typeof useWords>["tn"];

const KEY = "brief-closed";


/** Whether the card for a form was closed for this day in this browser. A browser that blocks storage shows it every time. */
function closedFor(workspace: string, form: string, on: string): boolean {
  if (closedNow.has(`${workspace}:${form}:${on}`)) return true;
  try {
    return window.localStorage.getItem(`${KEY}:${workspace}:${form}:${on}`) === "1";
  } catch {
    return false;
  }
}

// What was closed when this browser won't keep it, so Undo and the way back work in that case too.
const closedNow = new Set<string>();
const BACK = "brief-back";
/** Whether the card was brought back in this window: it then shows even with nothing left in it. */
function broughtBack(workspace: string, form: string, on: string): boolean {
  try {
    return window.sessionStorage.getItem(`${BACK}:${workspace}:${form}:${on}`) === "1";
  } catch {
    return false;
  }
}
function noteBack(workspace: string, form: string, on: string, back: boolean) {
  try {
    if (back) window.sessionStorage.setItem(`${BACK}:${workspace}:${form}:${on}`, "1");
    else window.sessionStorage.removeItem(`${BACK}:${workspace}:${form}:${on}`);
  } catch {
    // Storage can be blocked; a card with nothing left in it then stays away.
  }
}
const listeners = new Set<() => void>();
let version = 0;
const tell = () => {
  version += 1;
  for (const listener of listeners) listener();
};

function closeFor(workspace: string, form: string, on: string) {
  noteBack(workspace, form, on, false);
  try {
    window.localStorage.setItem(`${KEY}:${workspace}:${form}:${on}`, "1");
  } catch {
    // Storage can be blocked; the close then lasts until the page is closed.
    closedNow.add(`${workspace}:${form}:${on}`);
  }
  tell();
}

/** Brings a brief closed for the day back. */
function reopenFor(workspace: string, form: string, on: string) {
  noteBack(workspace, form, on, true);
  closedNow.delete(`${workspace}:${form}:${on}`);
  try {
    window.localStorage.removeItem(`${KEY}:${workspace}:${form}:${on}`);
  } catch {
    // Storage can be blocked.
  }
  tell();
}

/** Draws the caller again whenever a brief is closed or brought back. */
export function useBriefClosings(): number {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => version,
  );
}

/** The days whose morning brief this window has already told the server it showed. */
const shownBriefs = new Set<string>();

/** How a brief is read, and the key it is kept under: its form (none for the one that is due) and the side it is for. */
export const briefQuery = (form: Form | null, side: string | undefined) => ({
  queryKey: ["brief", form, side ?? "all"],
  queryFn: () => api.brief(form ?? undefined, side ?? undefined),
});

/** The brief for the side picked on Today, asked of the server for that side alone: its own answer is kept under its own
 * key, so an answer for another choice (even one that arrives late) is never drawn under this one. */
export function useBrief(form: Form | null) {
  const side = sideOfChoice(useSideFilter().choice);
  return useQuery(briefQuery(form, side));
}

/** Whether Today's Briefing card has anything to draw: a form is due, it was not closed for the day, and it is not a quiet day
 * with no message and no goals (a card with nothing in it is not drawn). */
export function hasBrief(data: Brief | undefined, workspace: string): boolean {
  if (!data || data.form === null || closedFor(workspace, data.form, data.day)) return false;
  return briefHasContent(data) || broughtBack(workspace, data.form, data.day);
}

// A brief that is still preparing is drawn even with nothing in it (a quiet card would read as "nothing happened" while a source is behind),
// and so is a morning brief that is verifiably quiet, which says so and on what it rests. The week's goals are the Monday form's alone: on
// any other day they are beside the list, so they make no card.
const briefHasContent = (data: Brief) =>
  !data.quiet || data.form === "monday" || !!data.message || data.sections.some((s) => s.more > 0 || s.lines.some((line) => !line.closed)) || data.coverage?.state === "preparing" || (data.form === "morning" && verifiedQuiet(data.coverage));

/** What a brief that isn't up to date says beside its title: the one source behind by name, or how many of them; nothing when every source
 * is. */
export function gapWords(coverage: Brief["coverage"], t: T): string {
  if (coverage?.state !== "preparing") return "";
  const names = gapNames(coverage);
  // Mail that was fetched a moment ago and is still being read is new mail not read yet, never a mailbox out of date.
  if (names.length === 0 || gapSources(coverage).every((s) => s.status === "processing")) return t("brief.sentence.gap_new_mail");
  if (gapIsChoice(coverage)) return t("brief.sentence.gap_choice");
  return names.length === 1 ? t("brief.sentence.gap", { sources: names[0] }) : t("brief.sentence.gap_many", { n: names.length, total: coverage.sources?.length ?? names.length });
}

/** Whether the brief that is due was closed for the day: the card then draws nothing, and `BriefLink` brings it back. Only a card that was
 * there can be closed, so the way back stays even when the last thing it told of is finished since. */
export function briefClosed(data: Brief | undefined, workspace: string): boolean {
  return !!data && data.form !== null && closedFor(workspace, data.form, data.day);
}

/** How a line about something open with a person says it: a promise only where somebody made one, else whom it is for. */
const commitment = (line: Line) => (line.promised === false ? (line.change === "promised_by" ? "from" : "for") : line.change === "promised_by" ? "promised_by" : "promised_to");
const longWeekdayFormat = new Intl.DateTimeFormat(undefined, { timeZone: "UTC", weekday: "long" });
const longWeekday = (iso: string) => {
  const [y, m, d] = clockDay(iso).split("-").map(Number);
  return longWeekdayFormat.format(new Date(Date.UTC(y, m - 1, d)));
};

/** The part of the day Today speaks of: the brief that is due says it, so the greeting, the brief's name and its headings never
 * disagree; with none due today, the clock does, by the same settings (the shipped ones until they are read). */
export function partOfToday(due: Brief | undefined, now = new Date()): PartOfDay {
  const part = partOfDay(now, due?.afternoon_from_hour ?? 12, due?.evening_from ?? "17:00");
  if (!due?.form || due.day !== todayOn(now)) return part;
  if (due.form === "evening") return "evening";
  return part === "evening" ? "afternoon" : part;
}

/** What a brief is called: its form, and past noon the morning one is the afternoon's. */
function briefTitle(form: Form, data: Brief, t: T): string {
  if (form === "morning") return t(partOfToday(data) === "morning" ? "brief.title.morning" : "brief.title.afternoon");
  return t(form === "evening" ? "brief.title.evening" : "brief.title.monday");
}

const clock = (at: string | null | undefined) => (at ? wallTime(`T${at}`) : "");

function heading(key: string, data: Brief, t: T): string {
  switch (key) {
    case "today":
      return t("brief.section.today");
    case "week":
      return t("brief.section.week");
    case "changed":
      // It is about the night only while it is morning.
      return t(partOfToday(data) === "morning" ? "brief.section.changed" : "brief.section.changed_later");
    case "prepare":
      return t("brief.section.prepare");
    case "risk":
      return t("brief.section.risk");
    case "yes":
      return t("brief.section.yes");
    case "tomorrow":
      return t("brief.section.tomorrow");
    case "done":
      return t("brief.section.done");
    case "moved":
      return t("brief.section.moved");
    case "carried":
      return t("brief.section.carried");
    case "waiting":
      return t("brief.section.waiting");
    case "yours":
      return t("brief.section.yours");
    case "owed":
      return t("brief.section.owed");
    case "send":
      return t("brief.section.send");
    case "chase":
      return t("brief.section.chase");
    default:
      return t("brief.section.decide");
  }
}

/** A brief line's words: short, with the day it says beside them left out of the words (a day is said once), and no full stop
 * left before the words the line puts after them ("Get a quote, due Wed, Nov 4"). */
function lineText(text: string | null | undefined, due: string | null | undefined, lines = 1): string {
  return wholeShortTitle(text ?? "", due, lines).replace(/[.!]+$/, "");
}

/** How a line is worded: `whole` never stops its words halfway (the card's one sentence), `lines` is how many lines a title may take, and
 * `day` is how a day is written. */
interface Wording {
  whole?: boolean;
  lines?: number;
  day?: (iso: string | null | undefined) => string;
}

/** What an invitation's line says. A meeting that repeats is one line: new with its first date, called off or back on with how
 * many dates, and any other change with the first date it was made to, the first on each other day of the week, and that later ones
 * have it too. */
function invitation(line: Line, t: T, how: Wording): string {
  const write = how.day ?? day;
  if (line.state !== "series") return oneInvitation(line, t, how);
  const vars = { name: line.person_name ?? "", text: lineText(line.text, line.day, how.lines), date: write(line.day), time: clock(line.at), count: line.count ?? 0 };
  if (line.change === "new") return t(`brief.line.invitation.new_series${line.person_name ? "" : "_unnamed"}${line.at ? "_at" : ""}`, vars);
  if (line.change === "cancelled" || line.change === "restored") return t(`brief.line.invitation.${line.change}_series`, vars);
  const others = (line.also ?? []).map((x) => (x.at && x.at !== line.at ? t("brief.line.invitation.date_at", { date: write(x.day), time: clock(x.at) }) : write(x.day)));
  if (others.length > 0) return t("brief.line.invitation.later_dates_on", { line: oneInvitation(line, t, how), dates: listOf(others) });
  return t("brief.line.invitation.later_dates", { line: oneInvitation(line, t, how) });
}

function oneInvitation(line: Line, t: T, how: Wording): string {
  const write = how.day ?? day;
  const vars = { name: line.person_name ?? "", text: lineText(line.text, line.day, how.lines), date: write(line.day), time: clock(line.at), from: [write(line.from_day), clock(line.from_at)].filter(Boolean).join(" "), place: line.detail ?? "" };
  switch (line.change) {
    case "new":
      return line.person_name ? t(line.at ? "brief.line.invitation.new_at" : "brief.line.invitation.new", vars) : t(line.at ? "brief.line.invitation.new_unnamed_at" : "brief.line.invitation.new_unnamed", vars);
    case "cancelled":
      return t("brief.line.invitation.cancelled", vars);
    case "restored":
      return t("brief.line.invitation.restored", vars);
    case "added":
    case "repeats":
      return t(`brief.line.invitation.${line.change}${line.at ? "_at" : ""}`, vars);
    case "moved":
      // A move within one day says the two times alone, in the person's own time format.
      if (line.at && line.from_at && line.from_day && line.from_day === line.day) return t("brief.line.invitation.moved_same_day", { ...vars, from: clock(line.from_at) });
      return t(line.at ? "brief.line.invitation.moved_at" : "brief.line.invitation.moved", vars);
    case "now_timed":
      return t("brief.line.invitation.now_timed", vars);
    case "now_all_day":
      return t("brief.line.invitation.now_all_day", vars);
    case "end_changed":
      return t("brief.line.invitation.end_changed", vars);
    case "location_changed":
      return t("brief.line.invitation.location_changed", vars);
    case "location_removed":
      return t("brief.line.invitation.location_removed", vars);
    case "title_changed":
      return t("brief.line.invitation.title_changed", vars);
    default:
      return t("brief.line.invitation.organizer_changed", { ...vars, name: line.detail ?? line.person_name ?? "" });
  }
}

/** What a line says on the full briefing. A line that waits for the person's yes is titled as Today's own line is, so the two never
 * disagree. */
export function useLineWords(): (line: Line, queue: QueueLine | undefined) => string {
  const { t, tn } = useWords();
  const title = useLineTitle();
  return (line, queue) => lineWords(line, queue, t, tn, title);
}

/** How many lines a title on Today's card may take: twice the words of a row's title. */
const CARD_LINES = 2;

/** What a line says on Today's card: its words, whole where they fit, and its day or time in a place of its own. */
function cardWords(line: Line, queue: QueueLine | undefined, t: T, tn: Tn, title: (q: QueueLine) => string): { words: string; when: string } {
  const how: Wording = { lines: CARD_LINES, day: soonDay };
  const name = line.person_name ?? "";
  const cut = (text: string | null | undefined) => lineText(withoutDay(plainTitle(text ?? "", line.day), line.day), null, CARD_LINES);
  const text = cut(line.text);
  // The words that name the day themselves are not told it again beside them.
  const dayOf = (words: string, said: string) => ({ words, when: saysDay(words, line.day, soonDay) ? "" : said });
  const date = soonDay(line.day);
  const time = clock(line.at);
  const at = time ? t("brief.card.at", { date, time }) : date;
  switch (line.kind) {
    case "closed":
      return { words: name ? t("brief.card.closed", { name, text }) : t("brief.card.closed_rule", { text }), when: "" };
    case "news":
      if (line.detail && line.state === "part") return { words: t("brief.card.part", { part: lineText(line.detail, null, CARD_LINES) }), when: "" };
      return { words: line.detail ? lineText(line.detail, null, CARD_LINES) : lineWords(line, queue, t, tn, title, how), when: "" };
    case "fact":
      return dayOf(text, date);
    case "dated": {
      const kind = line.change === "renewal" || line.change === "expiry" ? line.change : "deadline";
      const days = line.days ?? 0;
      return dayOf(text, days === 0 ? t(`brief.card.${kind}.today`) : days === 1 ? t(`brief.card.${kind}.tomorrow`) : t(`brief.card.${kind}`, { date }));
    }
    case "own_due": {
      const due = line.state !== "today" ? tn("brief.card.late", line.days ?? 0) : time ? t("brief.card.due_today_at", { time }) : t("brief.card.due_today");
      return { words: text, when: name ? t("brief.card.for", { when: due, name }) : due };
    }
    case "owed_late":
      return { words: name ? t("brief.card.of", { name, text }) : text, when: tn("brief.card.late", line.days ?? 0) };
    case "carried":
      return { words: text, when: t("brief.card.was_due_today") };
    case "moved_ahead":
      return { words: text, when: t("brief.card.now_due", { date }) };
    case "waiting":
      return { words: name ? t("brief.card.of", { name, text }) : text, when: line.day ? t("brief.card.deadline", { date }) : "" };
    case "done":
      return { words: line.you || !name ? text : t("brief.line.done_them", { name, text }), when: "" };
    case "standup":
    case "meeting":
      return { words: text, when: time };
    case "meeting_wait": {
      const vars = { name, text, other: shortTitle(line.other ?? "") };
      return { words: t(name ? "brief.card.meeting_wait" : "brief.card.meeting_wait_unnamed", vars), when: time };
    }
    case "prepare": {
      const open = line.related ?? [];
      const [only] = open;
      if (open.length !== 1) return { words: tn("brief.card.prepare", line.count ?? open.length, { text }), when: time };
      const vars = { text, name: only.person_name ?? "", what: lineText(only.text, only.day, CARD_LINES) };
      return { words: t(`brief.card.prepare.${commitment(only)}`, vars), when: time };
    }
    case "clash":
      if (line.state === "travel") break;
      return { words: tn("brief.card.clash", line.minutes ?? 0, { text, other: shortTitle(line.other ?? "") }), when: at };
    case "yes":
      if (line.change === "reminder_offer") return { words: t("brief.card.reminder", { text }), when: at };
      break;
  }
  return { words: lineWords(line, queue, t, tn, title, how), when: "" };
}

const bareEnd = (words: string) => words.replace(/[.!]+$/, "");

/** What a line says as the card's one sentence: whole, with its day in it. */
function leadWords(line: Line, t: T, tn: Tn, title: (q: QueueLine) => string): string {
  const how: Wording = { whole: true, day: soonDay };
  // What was delivered of a to-do is the name of a thing, which says nothing alone: the sentence says that it came and what is still open.
  if (line.kind === "news" && line.detail && line.state !== "part") return t("brief.sentence.changed", { what: bareEnd(sentenceWords(line.detail)) });
  if (line.kind === "dated" || line.kind === "fact") {
    const what = bareEnd(sentenceWords(line.text ?? ""));
    const { when } = cardWords(line, undefined, t, tn, title);
    return t("brief.sentence.changed", { what: when && !saysDay(what, line.day, soonDay) ? t("brief.card.of", { name: when, text: bareEnd(sentenceWords(withoutDay(line.text ?? "", line.day))) }) : what });
  }
  const what = bareEnd(lineWords(line, undefined, t, tn, title, how));
  return t(line.kind === "prepare" ? "brief.sentence.prepare" : "brief.sentence.changed", { what });
}

function lineWords(line: Line, queue: QueueLine | undefined, t: T, tn: Tn, title: (q: QueueLine) => string, how: Wording = {}): string {
  const { whole = false } = how;
  const name = line.person_name ?? "";
  const text = whole ? sentenceWords(line.text ?? "", line.day).replace(/[.!]+$/, "") : lineText(line.text, line.kind === "fact" ? null : line.day, how.lines);
  const date = (how.day ?? day)(line.day);
  switch (line.kind) {
    case "closed":
      return name ? t("brief.line.closed", { name, text }) : t("brief.line.closed_rule", { text });
    case "moved":
      if (line.change === "meeting") return t("brief.line.moved_meeting", { text, date });
      return name ? t("brief.line.moved", { name, text, date }) : t("brief.line.moved_unnamed", { text, date });
    case "moved_ahead":
      return t("brief.line.moved_ahead", { text, date });
    case "news":
      if (line.detail && line.state === "part") return t("brief.line.part", { part: bareEnd(line.detail), text });
      if (line.detail) return name ? t("brief.line.news", { name, text, detail: line.detail }) : t("brief.line.news_unnamed", { text, detail: line.detail });
      return name ? t("brief.line.news_bare", { name, text }) : t("brief.line.news_bare_unnamed", { text });
    case "fact":
      return line.detail && !whole && !sameWords(line.text ?? "", line.detail) ? t("brief.line.fact.evidence", { text, evidence: line.detail }) : text;
    case "requested_action":
      return t("brief.line.requested_action", { name, text });
    case "invitation":
      return invitation(line, t, how);
    case "own_due":
      if (line.state === "today") return t(line.at ? "brief.line.own_due.today_at" : "brief.line.own_due.today", { text, time: clock(line.at) });
      return tn("brief.line.own_due.overdue", line.days ?? 0, { text });
    case "owed_late":
      return tn("brief.line.owed_late", line.days ?? 0, { name, text });
    case "dated": {
      const kind = line.change === "renewal" || line.change === "expiry" ? line.change : "deadline";
      const days = line.days ?? 0;
      return days === 0 ? t(`brief.line.dated.${kind}.today`, { text }) : tn(`brief.line.dated.${kind}`, days, { text, date });
    }
    case "meeting_wait": {
      const vars = { name, text, other: shortTitle(line.other ?? ""), time: clock(line.at) };
      return name ? t("brief.line.meeting_wait", vars) : t("brief.line.meeting_wait_unnamed", vars);
    }
    case "clash":     {
      const vars = { text, other: shortTitle(line.other ?? ""), date, time: clock(line.at) };
      if (line.state !== "travel") return tn("brief.line.clash", line.minutes ?? 0, vars);
      // The time between the meetings is what the travel asked for less what falls short.
      const needed = line.needed_minutes ?? 0;
      const need = durationWords(needed, tn);
      const between = Math.max(0, needed - (line.minutes ?? 0));
      return line.place && line.other_place
        ? tn("brief.line.clash.travel", between, { ...vars, need, from: line.place, to: line.other_place })
        : tn("brief.line.clash.travel_apart", between, { ...vars, need });
    }
    case "days_off": {
      const days = (line.subjects ?? []).map((d, i) => (i === 0 && line.state === "tomorrow" ? t("brief.line.days_off.tomorrow") : longWeekday(d)));
      if (days.length === 1) return t(line.text ? "brief.line.days_off.one_named" : "brief.line.days_off.one", { day: days[0], name: line.text ?? "" });
      return t("brief.line.days_off.many", { days: new Intl.ListFormat(undefined, { style: "long", type: "conjunction" }).format(days) });
    }
    case "standup":
      return t(line.at ? "brief.line.standup_at" : "brief.line.standup", { text, time: clock(line.at) });
    case "capacity":
      return t("brief.line.capacity", { needed: durationWords(line.needed_minutes ?? 0, tn), free: durationWords(line.minutes ?? 0, tn) });
    case "digest":
      if (line.change?.startsWith("pattern_")) return tn(`brief.line.digest.${line.change}`, line.count ?? 1, { name, text });
      if (line.change === "stale" && text) return t("brief.line.digest.stale_named", { text });
      return line.change === "escalate" ? t("brief.line.digest.escalate", { name, text }) : tn(`brief.line.digest.${line.change}`, line.count ?? 1);
    case "yes":
      if (line.change === "reminder_offer") return t("brief.line.reminder_offer", { text, date, time: clock(line.at) });
      return queue ? title(queue) : text || t("brief.line.yes");
    case "done":
      return line.you ? t("brief.line.done_you", { text }) : name ? t("brief.line.done_them", { name, text }) : t("brief.line.done_anyone", { text });
    case "carried":
      return t("brief.line.carried", { text });
    case "carried_late":
      return tn("brief.line.carried_late", line.count ?? 0);
    case "waiting":
      return line.day ? t("brief.line.waiting_due", { name, text, date }) : t("brief.line.waiting", { name, text });
    case "waiting_answer":
      return t("brief.line.waiting_answer", { name, text });
    case "week_promise": {
      const late = line.state === "overdue";
      if (line.you) return t(late ? "brief.line.week.overdue" : "brief.line.week.due", { text, date });
      return t(late ? "brief.line.week.owed_overdue" : "brief.line.week.owed", { name, text, date });
    }
    case "send_question":
      return t("brief.line.send_question", { name, text });
    case "chase_answer":
      return t("brief.line.chase_answer", { name, text });
    case "decision":
      return t("brief.line.decision", { text });
    case "meeting":
      return t("brief.line.meeting", { text, time: clock(line.at) });
    case "prepare":
      return tn("brief.line.prepare", line.count ?? 0, { text, time: clock(line.at) });
    case "commitment":
      return t(`brief.line.commitment.${commitment(line)}`, { name, text });
    case "consequence": {
      const other = shortTitle(line.other ?? "");
      if (line.change === "passes") return t("brief.line.consequence.passes", { text, other, date });
      if (line.change === "clash_cleared") return t("brief.line.consequence.clash_cleared", { text, other, time: clock(line.at) });
      return t("brief.line.consequence.clash_made", { text, other, time: clock(line.at) });
    }
    case "doubted_claim":
      return t("brief.line.doubted", { name: text, quote: line.detail ?? "" });
    case "evidence": {
      if (line.change === "closed_differently") return t("brief.line.evidence.closed_differently", { text });
      if (line.change === "newer_fact") return t("brief.line.evidence.newer_fact", { text, date });
      return line.day ? t("brief.line.evidence.moved", { text, date }) : t("brief.line.evidence.moved_off", { text });
    }
    case "on_today": {
      // What Today already has a line for is counted here, never listed again.
      const n = line.count ?? 0;
      if (line.change === "due") return tn("brief.line.on_today.due", n);
      return line.change === "late" ? tn("brief.line.on_today.late", n) : line.change === "clash" ? tn("brief.line.on_today.clash", n) : tn("brief.line.on_today.need", n);
    }
    default:
      return text;
  }
}

/** Where a suggestion that waited for the brief is dealt with, since its line isn't on Today. */
const DIGEST_VIEW: Record<string, View> = { stale: "work/open", unfiled: "records/projects", escalate: "work/followups", learned: "records/knowledge", catch_up: "records/knowledge" };

/** Goes to the list a line without a record of its own is about, narrowed to what the line counts; undefined for any other line. */
export function lineView(line: Line): ((open: (view: View) => void) => void) | undefined {
  if (line.kind === "carried_late") {
    return (open) => {
      chooseFilters({ state: "overdue", person: line.person ?? "" });
      open("work/open");
    };
  }
  const view = line.kind === "digest" && line.change ? DIGEST_VIEW[line.change] : undefined;
  if (!view) return undefined;
  return (open) => {
    if (line.change === "stale") chooseFilters({ state: "stale" });
    open(view);
  };
}

/** Opens what a line is about: the list it counts, Today's own line, or its record; undefined for a line that opens nothing. */
function lineOpener(line: Line, on: { onOpenRecord: (kind: string, id: string) => void; onOpenView?: (view: View) => void }): (() => void) | undefined {
  const { onOpenView } = on;
  const view = lineView(line);
  if (view && onOpenView) return () => view(onOpenView);
  if (reminderOffer(line) || (!line.queue && !line.link)) return undefined;
  return () => {
    if (line.queue && reveal("line", line.queue)) return;
    if (line.link) on.onOpenRecord(line.link.kind, line.link.id);
  };
}

/** The reminder a line offers to set, when it offers one. */
const reminderOffer = (line: Line) => (line.kind === "yes" && line.change === "reminder_offer" && line.link && line.when ? { action: line.link.id, at: line.when } : null);

/** Brings lines of a kind the person turned off back onto Today. */
function ShowAgain(props: { quieted: string }) {
  const { t } = useWords();
  const attention = useAttention();
  const wrote = useContext(BriefWrites);
  return (
    <Button size="sm" className={styles.open} onClick={() => void Promise.resolve(attention.showAgain(props.quieted)).then(wrote)} aria-label={`${t("brief.show_again")}: ${attention.kindWords(props.quieted)}`}>
      {t("brief.show_again")}
    </Button>
  );
}

/** One line of the card: its words, which open what it is about from anywhere on the row, then its day and its side. A line about a to-do
 * finished since it was drawn keeps its place and its words, and says so where its day stood. */
function LineRow(props: { shown: Shown; over: Over | undefined; sideName: string; showAgain?: boolean; onOpen?: () => void }) {
  const { t } = useWords();
  const act = useAct();
  const own = useOwnWrite();
  const { shown, over } = props;
  const { line } = shown;
  const offer = line ? reminderOffer(line) : null;
  const remind = () => {
    if (!offer) return;
    void act(
      () => own(() => api.remind(offer.action, { at: offer.at })),
      (result) => ({ message: t("brief.remind.saved", { text: line?.text ?? "" }), undo: () => own(() => api.undo(result.changeset)) }),
    );
  };
  const meta = [shown.when, props.sideName, line?.on_today_line ? t("brief.line.on_today_marked") : "", line?.ready ? t("brief.ready") : ""].filter(Boolean);
  return (
    <li className={styles.line} data-kind={line?.kind ?? "week"} data-line={shown.key} data-over={over}>
      <span className={styles.what}>
        {shown.href ? (
          <a className={styles.words} href={shown.href}>
            {shown.words}
          </a>
        ) : props.onOpen ? (
          <button type="button" className={styles.words} onClick={props.onOpen}>
            {shown.words}
          </button>
        ) : (
          shown.words
        )}
        {offer && !over && (
          <Button size="sm" className={styles.open} onClick={remind}>
            {t("brief.remind")}
          </Button>
        )}
        {props.showAgain && line?.quieted && <ShowAgain quieted={line.quieted} />}
      </span>
      {(meta.length > 0 || over) && (
        <span className={styles.meta}>
          {meta.length > 0 && (
            <span className={over ? styles.held : undefined} data-line-meta="">
              {meta.map((part, n) => (
                <Fragment key={part}>
                  {n > 0 && " · "}
                  <span className={styles.part}>{part}</span>
                </Fragment>
              ))}
            </span>
          )}
          {over && <OverMark over={over} />}
        </span>
      )}
    </li>
  );
}

type Over = "done" | "dropped";

/** That the to-do a line is about is finished, in words beside a check. */
function OverMark(props: { over: Over }) {
  const { t } = useWords();
  return (
    <span className={styles.over} data-over-mark="">
      {props.over === "done" && <Icon name="check" size={16} />}
      {t(props.over === "done" ? "brief.card.done" : "brief.card.dropped")}
    </span>
  );
}

/** A group of the card: its name, and what stands beside it (under it on a narrow card). */
function Group(props: { id: string; name: string; children: ReactNode }) {
  return (
    <div className={styles.group} data-section={props.id}>
      <h3 className={styles.sub}>{props.name}</h3>
      <div className={styles.groupBody}>{props.children}</div>
    </div>
  );
}

/** The message on the card: one line saying where it stands, with its words behind a button that opens them in place. */
function MessageGroup(props: { message: NonNullable<Brief["message"]>; coverage?: Brief["coverage"] }) {
  const { t } = useWords();
  const id = useId();
  const [open, setOpen] = useState(false);
  const { message } = props;
  if (message.state === "ask") {
    return (
      <Group id="message" name={t("brief.message.who_title")}>
        <WhoFor message={message} untitled />
      </Group>
    );
  }
  const written = message.state === "draft" || message.state === "kept" || message.state === "waiting" || message.state === "sent";
  return (
    <Group id="message" name={t("brief.message.title", { names: message.to.map((p) => p.name).join(", ") })}>
      {written && (
        <div className={styles.one}>
          <span>{t(`brief.card.message.${message.state}`)}</span>
          <Button size="sm" aria-expanded={open} aria-controls={`${id}-message`} onClick={() => setOpen(!open)} data-message-toggle="">
            {t(open ? "brief.card.message.close" : message.state === "draft" ? "brief.card.message.read_draft" : "brief.card.message.read")}
          </Button>
        </div>
      )}
      <div id={`${id}-message`}>{(open || !written) && <Message message={message} coverage={props.coverage} untitled />}</div>
    </Group>
  );
}

/** Told each time the person changed the brief itself (the goals, the message, who it is for) or took that back, by the screen that holds a
 * brief still while it is read: what the person did shows there at once, and what changed from outside waits to be asked for. */
export const BriefWrites = createContext<() => void>(() => undefined);

/** Runs one of the brief's own writes, or its Undo, and says it is done once the server has answered. */
function useOwnWrite() {
  const wrote = useContext(BriefWrites);
  return async <T,>(run: () => Promise<T>): Promise<T> => {
    try {
      const answer = await run();
      wrote();
      return answer;
    } catch (err) {
      // Refused because it changed somewhere else: what it is now comes onto the page, for the person to choose again on.
      if (changedSince(err)) wrote();
      throw err;
    }
  };
}

/** The goals for the week: the proposed or confirmed ones, and a small form to set them (the cursor in the first field).
 * `untitled` leaves its own heading and what its list is out, where what holds it is already named after the goals. */
export function Goals(props: { goals: NonNullable<Brief["goals"]>; untitled?: boolean }) {
  const { t, tn } = useWords();
  const filter = useSideFilter();
  const act = useAct();
  const money = useMoney();
  const { goals } = props;
  const [editing, setEditing] = useState(false);
  const [rows, setRows] = useState<string[]>([]);
  const [problem, setProblem] = useState(false);
  const first = useRef<HTMLInputElement>(null);
  // A save names the confirmed goals on the screen, so goals saved in another window meanwhile are never written over unseen. While
  // the form is open they are behind it: when they are no longer the ones it was opened on, it says what they are now.
  const now = goals.confirmed ? goals.goals : [];
  const [openedOn, setOpenedOn] = useState<string[]>([]);
  const changed = editing && JSON.stringify(openedOn) !== JSON.stringify(now);
  // What is proposed comes from to-dos, each on a side (or none, which shows under every choice); the person's own confirmed goals are theirs whole.
  const shown = goals.confirmed ? goals.goals : goals.proposed.filter((_, n) => onSide(goals.proposed_sides?.[n], filter.choice));
  // Confirming or changing replaces the whole week's list, so it happens only where the whole list shows: under one side,
  // or in a brief built for one side, the goals are read-only, with the way to All.
  const readOnly = goals.editable === false || sideOfChoice(filter.choice) !== undefined;
  const id = useId();
  const own = useOwnWrite();
  const keep = async (list: string[]) => {
    await act(
      () => own(() => api.putGoals({ goals: list, seen: now, week: goals.first })),
      (result) => {
        setEditing(false);
        return { message: tn("brief.goals.saved", list.length), undo: () => own(() => undone(api.putGoals({ goals: result.previous, seen: result.goals, week: goals.first }))) };
      },
    );
  };
  const edit = () => {
    const start = shown.length > 0 ? shown : [""];
    setRows(start);
    setOpenedOn(now);
    setProblem(false);
    setEditing(true);
    window.setTimeout(() => first.current?.focus(), 0);
  };
  const save = () => {
    const list = rows.map((r) => r.trim()).filter(Boolean);
    if (list.length < goals.fewest) {
      setProblem(true);
      return;
    }
    void keep(list);
  };
  return (
    <div className={styles.block} data-block="goals">
      {!props.untitled && <h3 className={styles.sub}>{t("brief.goals.title")}</h3>}
      {readOnly ? (
        <>
          {shown.length > 0 && (
            <ol className={styles.goalList}>
              {shown.map((g) => (
                <li key={g}>{plainDates(g)}</li>
              ))}
            </ol>
          )}
          <p className="hint" data-goals-read-only>{t("brief.goals.side_only")}</p>
          <div className={styles.actions}>
            <Button onClick={() => setSideChoice("all")}>{t("brief.goals.show_all")}</Button>
          </div>
        </>
      ) : editing ? (
        <form
          className={styles.form}
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
        >
          <p className="hint">{tn("brief.goals.count", goals.fewest, { most: goals.most })}</p>
          <ul className={styles.rows}>
            {rows.map((row, n) => (
              <li key={n} className={styles.goalRow}>
                <label htmlFor={`${id}-${n}`} className="sr">
                  {t("brief.goals.field", { n: n + 1 })}
                </label>
                <input
                  id={`${id}-${n}`}
                  ref={n === 0 ? first : undefined}
                  type="text"
                  value={row}
                  maxLength={200}
                  placeholder={t("brief.goals.field", { n: n + 1 })}
                  onChange={(e) => setRows(rows.map((r, i) => (i === n ? e.target.value : r)))}
                />
                <Button onClick={() => setRows(rows.filter((_, i) => i !== n))}>
                  {t("brief.goals.drop", { n: n + 1 })}
                </Button>
              </li>
            ))}
          </ul>
          {changed && (
            <div role="status" data-goals-changed="">
              <p className="hint">{t(now.length > 0 ? "brief.goals.changed_saved" : "brief.goals.changed_none")}</p>
              {now.length > 0 && (
                <>
                  <ul className={styles.goalList}>
                    {now.map((g) => (
                      <li key={g}>{plainDates(g)}</li>
                    ))}
                  </ul>
                  <p className="hint">{t("brief.goals.changed_replace")}</p>
                </>
              )}
            </div>
          )}
          {problem && (
            <p className="hint" role="alert">
              {tn("brief.goals.too_few", goals.fewest)}
            </p>
          )}
          <div className={styles.actions}>
            {rows.length < goals.most && (
              <Button onClick={() => setRows([...rows, ""])}>
                {t("brief.goals.add")}
              </Button>
            )}
            <Button type="submit" variant="tonal">
              {t("brief.goals.save")}
            </Button>
            <Button onClick={() => setEditing(false)}>
              {t("brief.goals.cancel")}
            </Button>
          </div>
        </form>
      ) : (
        <>
          {shown.length > 0 ? (
            <>
              {!props.untitled && <p className="hint">{goals.confirmed ? t("brief.goals.confirmed") : tn("brief.goals.proposed", shown.length)}</p>}
              <ol className={styles.goalList}>
                {shown.map((g) => (
                  // A goal proposed from a to-do keeps its words, with any year-month-day written as a date reads.
                  <li key={g}>
                    <div>
                      {plainDates(g)}
                      {goals.changed?.[g] && <div className="hint" data-goal-changed={goals.changed[g].state}>{t(`brief.goals.change.${goals.changed[g].state}`, { day: goals.changed[g].day ? soonDay(goals.changed[g].day) : "" })}</div>}
                    </div>
                  </li>
                ))}
              </ol>
            </>
          ) : goals.confirmed ? null : goals.offer === "working" ? (
            <p className="hint" data-goals-offer="working">{t("brief.goals.offer.working")}</p>
          ) : goals.offer === "needs_go" ? (
            <p className="hint" data-goals-offer="needs_go">
              {goals.offer_estimate_usd != null ? t("brief.goals.offer.needs_go_cost", { cost: money(goals.offer_estimate_usd) }) : t("brief.goals.offer.needs_go")}
            </p>
          ) : goals.offer === "empty" ? (
            <p className="hint" data-goals-offer="empty">{t("brief.goals.offer.empty")}</p>
          ) : goals.offer === "over" ? (
            <p className="hint" data-goals-offer="over">{t("brief.goals.offer.over")}</p>
          ) : (
            <p className="hint" data-goals-offer="none">{t("brief.goals.none")}</p>
          )}
          <div className={styles.actions}>
            {!goals.confirmed && shown.length === 0 && goals.offer !== "working" && goals.offer !== "needs_go" && goals.can_offer && (
              <Button onClick={() => void act(() => own(() => api.offerGoals()), () => ({ message: t("brief.goals.offer.asked") }))}>{t("brief.goals.offer.ask")}</Button>
            )}
            {!goals.confirmed && shown.length >= goals.fewest && (
              <Button variant="tonal" onClick={() => void keep(shown)}>
                {tn("brief.goals.use", shown.length)}
              </Button>
            )}
            <Button onClick={edit}>{shown.length > 0 ? t("brief.goals.change") : t("brief.goals.set")}</Button>
          </div>
        </>
      )}
    </div>
  );
}

/** The message to whoever the person reports to: ask for it, see where it stands, read the draft, copy it. `untitled` leaves its heading
 * and what a draft is out, where what holds it is named after the message. */
export function Message(props: { message: NonNullable<Brief["message"]>; coverage?: Brief["coverage"]; untitled?: boolean }) {
  const { t, tn } = useWords();
  const act = useAct();
  const own = useOwnWrite();
  const money = useMoney();
  const { push } = useToasts();
  const { message } = props;
  const names = message.to.map((p) => p.name).join(", ");
  // Where the account can carry it out, Send drafts the message as an act that waits for the person's yes beside Copy.
  const draftAct = useDraftAct();
  const sending = useSendOptions(message.state === "draft" || message.state === "kept").data;
  const canSend = !!sending?.can_act && message.to.length > 0;
  // It names the week, so the briefing says where it stands afterwards, and a second press answers with the one that waits.
  const send = (text: string) =>
    void draftAct(
      {
        kind: "message",
        action: "send",
        account: sending?.account ?? undefined,
        week: message.week ?? undefined,
        recipients: message.to.map((p) => ({ person: p.person, kind: "email", role: "to", called_out: false, from_text: false })),
        parts: { subject: t("brief.message.subject"), body: text },
        secret_left_out: message.secret_left_out,
      },
      { once: `brief-message:${message.week ?? ""}`, settle: true },
    );
  const copy = async (text: string, accept: boolean) => {
    if ((await copyMessage(text)) === "blocked") {
      push({ message: t("brief.message.copy_blocked"), tone: "warn" });
      return;
    }
    if (accept) await act(() => own(() => api.briefMessageCopied()), () => ({ message: t("brief.message.copied") }));
    else push({ message: t("brief.message.copied") });
  };
  const ask = (
    <Button onClick={() => void act(() => own(() => api.askBriefMessage({})), () => ({ message: t("brief.message.asked") }))}>{t("brief.message.ask")}</Button>
  );
  // Where a message on its way out stands. Only one the person hasn't said yes to is waiting for that yes.
  const way = message.act_status ?? "draft";
  const toRead = way === "draft" || way === "stale";
  const where = message.why && (way === "failed" || way === "approved") ? t("brief.message.waiting.failed_why", { why: message.why }) : t(`brief.message.waiting.${way}`);
  let body: ReactNode;
  switch (message.state) {
    case "none":
      body = ask;
      break;
    case "stopped":
      body = (
        <>
          <p className="hint" data-message-where="stopped">
            {message.why ? t("brief.message.stopped_why", { why: message.why }) : t("brief.message.stopped")}
          </p>
          <p className="hint">{t("brief.message.stopped.again")}</p>
          {ask}
        </>
      );
      break;
    case "working":
      body = <p className="hint">{t("brief.message.working")}</p>;
      break;
    case "needs_go":
      body = <p className="hint">{message.estimate_usd != null ? t("brief.message.needs_go_cost", { cost: money(message.estimate_usd) }) : t("brief.message.needs_go")}</p>;
      break;
    case "waiting":
    case "sent":
      body = (
        <>
          <p className="hint" data-message-where={message.state} data-message-way={message.state === "waiting" ? way : undefined}>
            {message.state === "waiting" ? where : t("brief.message.sent", { when: message.sent_at ? dayAndTime(message.sent_at) : "" })}
          </p>
          {message.state === "waiting" && toRead && <BehindNote coverage={props.coverage} />}
          <p className={styles.message} data-message={message.state}>
            {message.text}
          </p>
          {message.state === "waiting" && message.act && (
            <div className={styles.actions}>
              <Button variant="tonal" onClick={() => showInOutgoing(message.act ?? "")}>
                {t(toRead ? "brief.message.send" : "brief.message.open")}
              </Button>
            </div>
          )}
        </>
      );
      break;
    default:
      body = (
        <>
          <p className="hint">{message.state === "draft" ? t("brief.message.draft") : t("brief.message.kept")}</p>
          {message.state === "draft" && (message.left_out_goals ?? 0) > 0 && (
            <p className="hint" data-left-out="">
              {tn("brief.message.left_out", message.left_out_goals ?? 0)}
            </p>
          )}
          <LeftOutNote show={message.secret_left_out} />
          <BehindNote coverage={props.coverage} />
          <p className={styles.message} data-message={message.state}>
            {message.text}
          </p>
          <div className={styles.actions}>
            {canSend && (
              <Button variant="tonal" onClick={() => send(message.text ?? "")}>
                {t("brief.message.send")}
              </Button>
            )}
            <Button variant={canSend ? undefined : "tonal"} onClick={() => void copy(message.text ?? "", message.state === "draft")}>
              {t("brief.message.copy")}
            </Button>
          </div>
        </>
      );
  }
  return (
    <div className={styles.block} data-block="message">
      {!props.untitled && <h3 className={styles.sub}>{t("brief.message.title", { names })}</h3>}
      {!props.untitled && message.state !== "waiting" && message.state !== "sent" && <p className="hint">{t(canSend ? "brief.message.hint_send" : "brief.message.hint")}</p>}
      {body}
    </div>
  );
}

/** Asked once, when nobody is marked as someone the person reports to: who the weekly message is for, or nobody. */
export function WhoFor(props: { message: NonNullable<Brief["message"]>; untitled?: boolean }) {
  const { t } = useWords();
  const act = useAct();
  const own = useOwnWrite();
  const id = useId();
  // The people on the job, but not the ones the person serves or who work for them: a customer, a supplier or staff is not
  // who they report to. The one they gave as their manager is picked to begin with.
  const said = (role: string | null | undefined) => (role ?? "").trim().toLowerCase();
  const not = ["customer", "supplier", "staff"].map((r) => t(`walkthrough.people.role.${r}`).toLowerCase());
  const choices = (props.message.choices ?? []).filter((c) => !not.includes(said(c.role)));
  const managers = choices.filter((c) => said(c.role) === t("walkthrough.people.role.manager").toLowerCase());
  const [chosenBy, setPicked] = useState<string | null>(null);
  const picked = chosenBy ?? (managers.length === 1 ? managers[0].person : "");
  const mark = () => {
    const chosen = choices.find((c) => c.person === picked);
    if (!chosen) return;
    void act(
      () => own(() => api.briefMessageFor({ person: chosen.person })),
      (result) => ({ message: t("brief.message.who_saved", { name: chosen.name }), undo: () => own(() => api.undo(result.changeset ?? "")) }),
    );
  };
  const nobody = () =>
    void act(
      () => own(() => api.briefMessageFor({ nobody: true })),
      () => ({ message: t("brief.message.who_none_saved"), undo: () => own(() => undone(api.briefMessageFor({ nobody: false }))) }),
    );
  return (
    <div className={styles.block} data-block="message" data-message-ask="">
      {!props.untitled && <h3 className={styles.sub}>{t("brief.message.who_title")}</h3>}
      <p className="hint">{t("brief.message.who_hint")}</p>
      <div className={styles.actions}>
        {choices.length > 0 && (
          <>
            <label htmlFor={`${id}-who`} className="sr">
              {t("brief.message.who_label")}
            </label>
            <Select id={`${id}-who`} value={picked} onChange={(e) => setPicked(e.target.value)}>
              <option value="">{t("brief.message.who_pick")}</option>
              {choices.map((c) => (
                <option key={c.person} value={c.person}>
                  {c.name}
                </option>
              ))}
            </Select>
            <Button variant="tonal" disabled={!picked} reason={picked ? undefined : t("brief.message.who_why_disabled")} onClick={mark}>
              {t("brief.message.who_save")}
            </Button>
          </>
        )}
        <Button onClick={nobody}>{t("brief.message.who_nobody")}</Button>
      </div>
    </div>
  );
}

/** What the card draws of a brief's own words: its sentence and its groups. */
interface Drawn {
  lead: Lead | null;
  groups: ShownGroup[];
  /** Every line the brief had when this was drawn, by key. */
  had: ReadonlySet<string>;
}

/** Keeps what the card drew for as long as it is read. Once each of its answers has been in (`idle`, one for each thing it is drawn from,
 * never all of them at the same moment: on a busy day there may be none), what it says is held under `key` (the day, the form and the
 * side) until that changes, the card is opened again, or the person asks for what is new or changes the brief itself (`release`): what
 * changes from outside waits for then. While nothing is held yet, or there was nothing to hold, it is what the answers say now. `opened` is whether its
 * answers have been in once under this key. */
function useHeld(key: string, live: Drawn, idle: boolean[]): { drawn: Drawn; held: boolean; opened: boolean; release: () => void } {
  const [turn, setTurn] = useState(0);
  const [kept, setKept] = useState<{ key: string; turn: number; drawn: Drawn | null } | null>(null);
  const [been, setBeen] = useState<{ at: string; idle: boolean[] } | null>(null);
  const at = `${key}|${turn}`;
  const before = been?.at === at ? been.idle : idle.map(() => false);
  const now = idle.map((x, n) => x || !!before[n]);
  if (now.some((x, n) => x !== before[n])) setBeen({ at, idle: now });
  const settled = now.every(Boolean);
  const worth = live.groups.length > 0 || !!live.lead?.about;
  const mine = kept?.key === key ? kept : null;
  if (settled && (!mine || mine.turn !== turn || (mine.drawn === null && worth))) setKept({ key, turn, drawn: worth ? live : null });
  return { drawn: mine?.drawn ?? live, held: !!mine?.drawn, opened: !!mine, release: () => setTurn((n) => n + 1) };
}

/** Which of these to-dos are finished by now, by id, as the server has them; `asking` until it first said. */
function useOver(todos: string[]): { over: Record<string, Over>; asking: boolean } {
  const asked = [...new Set(todos)].sort().slice(0, MOST_ASKED);
  const found = useQuery({ queryKey: ["brief", "closed", asked.join(",")], queryFn: () => api.briefClosed(asked), enabled: asked.length > 0, placeholderData: (before) => before });
  return { over: asked.length > 0 ? ((found.data?.closed ?? {}) as Record<string, Over>) : {}, asking: asked.length > 0 && found.isPending };
}
const MOST_ASKED = 50;

const NOTHING: Drawn = { lead: null, groups: [], had: new Set() };

/** What the card says of a brief as it stands now: its sentence, then its groups in their order with each thing once, without what is closed
 * by now, what Today's list above already counts, and what the sentence says. */
function drawnOf(data: Brief, on: { t: T; tn: Tn; title: (q: QueueLine) => string; queue: QueueLine[]; choice: string; week: ReturnType<typeof useWeek>; over: Record<string, Over> }): Drawn {
  const { t, tn, title, queue, week } = on;
  const had = new Set(linesOf(data));
  if (data.form === "monday") {
    const lines = week.byDay().filter((row) => !(row.link.kind === "action" && on.over[row.link.id])).map(
      (row): Shown => ({
        key: row.link.id,
        todo: row.link.kind === "action" ? row.link.id : null,
        record: `${row.link.kind}:${row.link.id}`,
        words: lineText(withoutDay(plainTitle(row.words, row.from_day), row.from_day), null, CARD_LINES),
        when: row.at && !(row.to_day && row.to_day !== row.from_day) ? t("brief.card.at", { date: soonDay(row.from_day), time: clock(row.at) }) : rowWhen(row, t, soonDay),
        side: row.side ?? null,
        note: week.filtered && !row.side ? t("queue.every_side") : undefined,
        href: rowHref(row),
      }),
    );
    const said = [week.sentence, sentenceWords(week.sentence), week.daysOff].find(fitsLead);
    return { lead: said ? { words: said, about: null } : null, groups: lines.length > 0 ? [{ key: "week", lines, more: 0 }] : [], had };
  }
  const byKey = new Map(queue.map((q) => [q.key, q]));
  const listed = new Set(queue.flatMap((q) => [q.key, ...(q.holds ?? [])]));
  const listedTodos = new Set(queue.flatMap((q) => q.actions ?? []));
  const shownOf = (line: Line): Shown => ({ key: line.key, todo: todoOf(line), record: recordOf(line), ...cardWords(line, line.queue ? byKey.get(line.queue) : undefined, t, tn, title), side: line.side ?? null, asks: line.kind === "yes", line });
  const groups = inOrder(
    data.form ?? "",
    data.sections.map((section) => ({
      key: section.key,
      more: section.more,
      lines: section.lines.filter((line) => !line.closed && onSide(line.side, on.choice) && !(line.kind === "on_today" && line.change === "need")).map(shownOf),
    })),
  );
  if (data.form === "evening") {
    const of = (key: string) => data.sections.find((s) => s.key === key);
    const done = (of("done")?.lines.length ?? 0) + (of("done")?.more ?? 0);
    const open = (of("carried")?.lines ?? []).reduce((n, line) => n + (line.kind === "carried_late" ? (line.count ?? 0) : 1), of("carried")?.more ?? 0);
    const words = done && open ? t("brief.card.evening.both", { done: tn("brief.card.evening.done", done), open: tn("brief.card.evening.still_open", open) }) : done ? t("brief.sentence.changed", { what: tn("brief.card.evening.done", done) }) : open ? tn("brief.card.evening.open", open) : data.quiet ? t("brief.quiet.evening") : "";
    return { lead: words ? { words, about: null } : null, groups: withoutRepeats(groups, null), had };
  }
  const onToday = (line: Line) => (line.queue ? listed.has(line.queue) : false) || listed.has(line.key) || listedTodos.has(todoOf(line) ?? "");
  for (const line of leadLines(data, onToday)) {
    if (!onSide(line.side, on.choice)) continue;
    const alone = leadWords(line, t, tn, title);
    const consequence = (line.related ?? []).find((x) => x.kind === "consequence");
    const both = consequence ? t("brief.sentence.consequence", { what: alone.replace(/[.!]+$/, ""), consequence: lineWords(consequence, undefined, t, tn, title, { day: soonDay }).replace(/[.!]+$/, "") }) : "";
    const words = [both, alone].find(fitsLead);
    if (!words) continue;
    const about = shownOf(line);
    return { lead: { words, about }, groups: withoutRepeats(groups, about, words === both && consequence ? [consequence.key] : []), had };
  }
  const quiet = !data.quiet ? "" : verifiedQuiet(data.coverage) ? quietWords(data.coverage, t) : t("brief.quiet.morning");
  return { lead: quiet ? { words: quiet, about: null } : null, groups: withoutRepeats(groups, null), had };
}

/** That the brief isn't up to date, on its title's own line: it opens the full briefing, which says which sources and why. */
function GapNote(props: { words: string; onOpen?: () => void }) {
  const inside = (
    <>
      <Icon name="clock" size={16} />
      <span>{props.words}</span>
    </>
  );
  return props.onOpen ? (
    <button type="button" className={styles.gap} data-brief-gap="" title={props.words} onClick={props.onOpen}>
      {inside}
    </button>
  ) : (
    <p className={styles.gap} data-brief-gap="" title={props.words}>
      {inside}
    </p>
  );
}

export function BriefCard(props: {
  workspace: string;
  onOpenRecord: (kind: string, id: string) => void;
  onOpenView?: (view: View) => void;
  /** Called when the card is closed for the day, so the screen around it can count it gone. */
  onClosed?: () => void;
  /** Called with the form the person asked for (or none), so the rail's own goals give way to the Monday form. */
  onAsked?: (form: Form | null) => void;
}) {
  const { t, tn } = useWords();
  const act = useAct();
  const [asked, setAsked] = useState<Form | null>(null);
  const { onAsked } = props;
  useEffect(() => onAsked?.(asked), [asked, onAsked]);
  useBriefClosings();
  const [unfolded, setUnfolded] = useState(false);
  const [allRows, setAllRows] = useState(false);
  const narrow = useIsNarrow();
  const dueBrief = useBrief(null);
  const due = dueBrief.data;
  const found = useBrief(asked);
  const queue = useQueue();
  const filter = useSideFilter();
  const id = useId();
  const title = useLineTitle();
  const noAccount = useReadiness() === "none";
  const readAgain = useReadAgain();
  const data = found.data ?? due;
  const week = useWeek(true, data?.form === "monday");
  // The morning brief shown for the first time on a day is kept, so the next one covers everything since it; once a day, and nothing refetches on it.
  const shownDay = data?.form === "morning" ? `${props.workspace}:${data.day}` : null;
  useEffect(() => {
    if (shownDay === null || shownBriefs.has(shownDay)) return;
    shownBriefs.add(shownDay);
    void api.briefSeen().catch(() => shownBriefs.delete(shownDay));
  }, [shownDay]);
  const monday = data?.form === "monday";
  // A reading of the week keeps its row for a to-do that was finished since, so the card asks before it draws the week.
  const ofWeek = useOver(monday ? week.every.flatMap((row) => (row.link.kind === "action" ? [row.link.id] : [])) : []);
  const live = data?.form ? drawnOf(data, { t, tn, title, queue: queue.data ?? [], choice: filter.choice, week, over: ofWeek.over }) : NOTHING;
  // A new reading of the week is news the person asked for, so the rows of the one before give way to it.
  const reading = monday ? `|${week.data?.read_at ?? ""}|${week.data?.state ?? ""}` : "";
  const { drawn, held, opened, release } = useHeld(`${data?.day}|${data?.form}|${filter.picked}${reading}`, live, [
    !!data && !found.isFetching,
    !queue.isPending && !queue.isFetching,
    !!data && (!monday || (!week.pending && !week.fetching && !ofWeek.asking)),
  ]);
  const fresh = held ? newSince(live.groups, live.lead?.about ?? null, drawn.had) : 0;
  const openNow = new Set([...(data?.sections ?? []).flatMap((s) => s.lines), ...(data?.next_meeting ? [data.next_meeting] : [])].filter((line) => !line.closed).map((line) => line.key));
  const keptLines = held ? [...(drawn.lead?.about ? [drawn.lead.about] : []), ...drawn.groups.flatMap((g) => g.lines)] : [];
  const { over } = useOver(keptLines.flatMap((x) => (x.todo && !openNow.has(x.key) ? [x.todo] : [])));
  const overOf = (x: Shown | null | undefined): Over | undefined => (held && x?.todo ? over[x.todo] : undefined);
  if (!data || data.form === null) return null;
  const form = data.form;
  // Closed, the card is gone until it is brought back; a form the person asked for shows whether or not it was closed.
  if (asked === null && closedFor(props.workspace, form, data.day)) return null;
  const others = data.forms.filter((f) => f !== form);
  const name = briefTitle(form, data, t);
  const showWords = (f: Form) => (f === "morning" ? t("brief.show.morning") : f === "evening" ? t("brief.show.evening") : t("brief.show.monday"));
  const isUnfolded = !narrow || unfolded;
  // What the person did to the brief itself shows at once: what the card kept is let go when the answer after it is in.
  const wrote = () => void found.refetch().then(release);
  const waitsForAccount = gapIsNoAccount(data.coverage, noAccount);
  const gap = waitsForAccount ? "" : gapWords(data.coverage, t);
  const allDone = drawn.had.size === 0 && data.sections.some((s) => s.lines.some((line) => line.closed));
  // Brought back once everything it told of is finished, the card says so and is never an empty box.
  const lead: Lead | null = drawn.lead ?? (allDone && drawn.groups.length === 0 ? { words: t("brief.card.all_done"), about: null } : null);
  const leadOver = overOf(lead?.about);
  const openLead = lead?.about?.line ? lineOpener(lead.about.line, props) : undefined;
  const first = opening(drawn.groups);
  const groups = allRows ? drawn.groups : first.groups;
  const whole = allRows || first.hidden === 0;
  // The side is said only while the lines shown are on more than one.
  const manySides = new Set(groups.flatMap((g) => g.lines.map((x) => x.side)).filter(Boolean)).size > 1;
  const sideName = (x: Shown) => x.note ?? (manySides ? (filter.options.find((o) => o.id === x.side)?.name ?? "") : "");
  const weekNote = !monday || drawn.groups.length > 0 || week.pending ? "" : week.failed ? t("week_ahead.load_failed") : week.emptyWords;
  const goals = monday ? data.goals : null;
  const showNew = () => {
    release();
    // The button goes with what it showed, so the cursor goes to the card's own name.
    document.getElementById(`${id}-head`)?.focus();
  };
  const close = () => {
    // The form that is due is closed with the one shown, so the card is gone and not another brief in its place.
    const closing = [...new Set([form, ...(due?.form ? [due.form] : [])])].filter((f) => !closedFor(props.workspace, f, data.day));
    const before = asked;
    for (const f of closing) closeFor(props.workspace, f, data.day);
    setAsked(null);
    props.onClosed?.();
    void act(
      async () => undefined,
      () => ({
        message: t("brief.closed"),
        undo: async () => {
          for (const f of closing) reopenFor(props.workspace, f, data.day);
          setAsked(before);
          return { undo: "done" as const };
        },
      }),
    );
  };
  const actions: MenuAction[] = [
    // Folded on a phone the card is its title and this menu, so the way to close it is here.
    ...(isUnfolded ? [] : [{ id: "close", label: t("brief.done_reading"), run: close }]),
    ...(props.onOpenView ? [{ id: "open-full", label: t("briefing.open_full"), run: () => props.onOpenView?.(briefingView(form)) }] : []),
    // A day with nothing in it has no other forms to ask for: the brief shows by itself at its time.
    ...(data.quiet ? [] : others.map((f) => ({ id: `show-${f}`, label: showWords(f), run: () => setAsked(f) }))),
    ...(monday && week.data?.read_again ? [{ id: "week-again", label: t("week_ahead.read_again"), run: readAgain }] : []),
    // Dismissing the week's briefing ends the offer for this week only.
    ...(form === "monday" || (!data.quiet && others.includes("monday"))
      ? [
          {
            id: "weekly-dismiss",
            label: t("brief.weekly.dismiss"),
            run: () =>
              void act(
                () => api.dismissWeekly(),
                () => ({ message: t("brief.weekly.dismissed"), undo: () => undone(api.undismissWeekly()) }),
              ).then(() => setAsked(null)),
          },
        ]
      : []),
  ];
  return (
    <section className={styles.card} aria-labelledby={`${id}-head`} data-brief={form} data-folded={!isUnfolded ? "" : undefined}>
      <div className={styles.head}>
        <h2 id={`${id}-head`} className={styles.title} tabIndex={-1} data-brief-title="">
          {narrow ? (
            <button type="button" className={styles.foldToggle} aria-expanded={isUnfolded} aria-controls={`${id}-body`} onClick={() => setUnfolded(!unfolded)}>
              {name}
            </button>
          ) : (
            name
          )}
        </h2>
        {isUnfolded && gap && <GapNote words={gap} onOpen={props.onOpenView && (() => props.onOpenView?.(briefingView(form)))} />}
        <div className={styles.headActions}>
          {isUnfolded && (
            <Button size="sm" variant="quiet" onClick={close}>
              {t("brief.done_reading")}
            </Button>
          )}
          <RowMenu label={name} actions={actions} />
        </div>
      </div>
      {isUnfolded && (
        <BriefWrites.Provider value={wrote}>
          <div id={`${id}-body`} className={styles.body} data-settling={opened ? undefined : ""}>
            {lead && (
              <div className={styles.lead} data-brief-sentence="" data-over={leadOver} data-mark={lead.about?.todo ? "" : undefined}>
                {openLead ? (
                  <button type="button" className={styles.words} onClick={openLead}>
                    {lead.words}
                  </button>
                ) : (
                  <p className={styles.words}>{lead.words}</p>
                )}
                {leadOver && <OverMark over={leadOver} />}
              </div>
            )}
            {waitsForAccount && (
              <div className={`hint ${styles.noAccount}`} data-brief-gap="">
                <p>{t("brief.sentence.gap_no_account")}</p>
                <AddAccountButton size="sm" label={t("queue.no_account.open")} />
              </div>
            )}
            {(goals || groups.length > 0 || fresh > 0 || weekNote || (monday && week.status) || data.message) && (
              <div className={styles.groups} data-brief-groups="">
                {/* The goals ask for a decision, so on the week's briefing they come before its rows. */}
                {goals && (
                  <Group id="goals" name={t(goals.first > todayOn(new Date()) ? "rail.goals.title.next" : "brief.goals.title")}>
                    <Goals goals={goals} untitled />
                  </Group>
                )}
                {monday && groups.length === 0 && (weekNote || week.status) && (
                  <Group id="week" name={heading("week", data, t)}>
                    {week.status && <p className="hint" data-week-ahead-status="">{week.status}</p>}
                    {weekNote && <p className="hint" data-week-ahead={week.failed ? "failed" : "empty"}>{weekNote}</p>}
                  </Group>
                )}
                {groups.map((group) => (
                  <Group key={group.key} id={group.key} name={heading(group.key, data, t)}>
                    {group.key === "week" && week.status && <p className="hint" data-week-ahead-status="">{week.status}</p>}
                    {group.lines.length > 0 && (
                      <ul className={styles.lines}>
                        {group.lines.map((x, n) => (
                          <LineRow
                            key={x.key}
                            shown={x}
                            over={overOf(x)}
                            sideName={sideName(x)}
                            showAgain={Boolean(x.line?.quieted) && group.lines.findIndex((y) => y.line?.quieted === x.line?.quieted) === n}
                            onOpen={x.line && lineOpener(x.line, props)}
                          />
                        ))}
                      </ul>
                    )}
                    {group.more > 0 && whole && <p className="hint">{tn("brief.more", group.more)}</p>}
                  </Group>
                ))}
                {first.hidden > 0 && (
                  <div className={styles.all}>
                    <MoreButton open={allRows} onPress={() => setAllRows(!allRows)}>
                      {allRows ? t("brief.rows.fewer") : tn("brief.rows.more", first.hidden)}
                    </MoreButton>
                  </div>
                )}
                {fresh > 0 && (
                  <div className={styles.all} data-brief-new="">
                    <Button size="sm" onClick={showNew}>
                      {tn("brief.rows.new", fresh)}
                    </Button>
                  </div>
                )}
                {data.message && <MessageGroup message={data.message} coverage={data.coverage} />}
              </div>
            )}
          </div>
        </BriefWrites.Provider>
      )}
    </section>
  );
}

/** The way back to a brief that was closed for the day: a link with its name. It draws nothing while the brief is on the page, or when
 * there is none. The cursor goes to the card it brings back. */
export function BriefLink(props: { workspace: string }) {
  const { t } = useWords();
  useBriefClosings();
  const { data } = useBrief(null);
  if (!data || data.form === null || !briefClosed(data, props.workspace)) return null;
  const { form, day: on } = data;
  const reopen = () => {
    reopenFor(props.workspace, form, on);
    requestAnimationFrame(() => document.querySelector<HTMLElement>("[data-brief-title]")?.focus());
  };
  return (
    <button type="button" className="link-button" data-brief-link={form} onClick={reopen}>
      {briefTitle(form, data, t)}
    </button>
  );
}
