// The brief (design 6.32): a card of Today with the morning brief, the evening wrap-up or the Monday briefing, whichever is due.
// Built by rules on the server, so every line here is a kind and its values worded from the sheet. It is the day in one sentence, then
// a few lines in two groups at most, and the rest in place; a line's own words open it. "Done reading" closes it for the day, which is
// remembered in this browser only and is no signal of anything, and `BriefLink` brings it back. The Monday form also holds the week's
// goals (kept as confirmed) and the message to whoever the person reports to.
import { plainDates } from "../lib/read";
import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useId, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { useIsNarrow } from "../lib/media";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { useAttention } from "../lib/attention";
import { copyMessage } from "../lib/copy";
import { clockDay, day, dayAndTime, isAfternoon, wallTime } from "../lib/dates";
import { durationWords } from "../lib/duration";
import { chooseFilters } from "../lib/open-items";
import { onSide, setSideChoice, sideOfChoice, useSideFilter } from "../lib/sides";
import { briefingView, type View } from "../lib/views";
import { useMoney } from "../lib/money";
import { reveal } from "../lib/reveal";
import { showInOutgoing, useDraftAct, useSendOptions } from "../lib/acts";
import { useToasts } from "../lib/toasts";
import { useQueue, useRailRows, type QueueLine } from "../lib/today";
import { sameWords, sentenceWords, shortTitle, wholeShortTitle } from "../lib/title-dates";
import { useWords } from "../lib/wording";
import { gapIsNoAccount, gapNames, listOf, quietWords, verifiedQuiet } from "../lib/briefing-words";
import { useReadiness } from "../lib/ai-ready";
import { AddAccountButton } from "../ui/AddAccountButton";
import { Button } from "../ui/Button";
import { useLineTitle } from "./TodayQueue";
import { MoreButton } from "./RailPanel";
import { RowMenu, type MenuAction } from "./RowMenu";
import { WeekAhead } from "./WeekAhead";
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
const listeners = new Set<() => void>();
let version = 0;
const tell = () => {
  version += 1;
  for (const listener of listeners) listener();
};

function closeFor(workspace: string, form: string, on: string) {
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
  return briefHasContent(data);
}

// A brief that is still preparing is drawn even with nothing in it (a quiet card would read as "nothing happened" while a source is behind),
// and so is a morning brief that is verifiably quiet, which says so and on what it rests.
const briefHasContent = (data: Brief) =>
  !data.quiet || data.form === "monday" || !!data.message || !!data.goals || data.sections.length > 0 || data.coverage?.state === "preparing" || (data.form === "morning" && verifiedQuiet(data.coverage));

/** The day in one sentence, from the brief: its first changed line with the consequence that follows from it; on a day with
 * nothing of the person's own changed, the next meeting to prepare for, then what is due, then the next meeting; a detail read in a mail only when there is
 * none of those; on a verified quiet day, that it is quiet and what that rests on. While a
 * source is behind, `gap` says so. Either is empty when there is nothing to say. With no AI account of the person's own (`noAccount`)
 * and every source behind only for want of one, `gap` gives that one reason and `addAccount` asks for the button that adds one. `line` is
 * the line the sentence says and `said` the keys of every line in it, so the list under it says none of them again. */
export function daySentence(data: Brief, words: (line: Line) => string, t: T, noAccount = false): { lead: string; line: Line | null; said: string[]; gap: string; gapList: string[]; addAccount: boolean } {
  const bare = (line: Line) => words(line).replace(/[.!]+$/, "");
  const changed = data.sections.find((s) => s.key === "changed")?.lines ?? [];
  const first = changed.find((line) => line.kind !== "fact");
  const due = data.sections.find((s) => s.key === "risk")?.lines.find((line) => line.kind === "own_due");
  const last = due ?? data.next_meeting ?? changed[0];
  const prepare = data.sections.find((s) => s.key === "prepare")?.lines[0];
  const line = first ?? prepare ?? last ?? null;
  const consequence = (first?.related ?? []).find((r) => r.kind === "consequence");
  const said = [line?.key, consequence?.key].filter((key): key is string => !!key);
  let lead = "";
  if (first) {
    lead = consequence ? t("brief.sentence.consequence", { what: bare(first), consequence: bare(consequence) }) : t("brief.sentence.changed", { what: bare(first) });
  } else if (prepare) {
    lead = t("brief.sentence.prepare", { what: bare(prepare) });
  } else if (last) {
    lead = t("brief.sentence.changed", { what: bare(last) });
  } else if (data.quiet && data.form === "morning" && verifiedQuiet(data.coverage)) {
    lead = quietWords(data.coverage, t);
  }
  if (gapIsNoAccount(data.coverage, noAccount)) return { lead, line, said, gap: t("brief.sentence.gap_no_account"), gapList: [], addAccount: true };
  const names = gapNames(data.coverage);
  // Several sources behind are one line each, never one run-on sentence.
  const many = data.coverage?.state === "preparing" && names.length > 1;
  const gap = data.coverage?.state !== "preparing" ? "" : many ? t("brief.sentence.gap_many") : names.length > 0 ? t("brief.sentence.gap", { sources: listOf(names) }) : t("brief.sentence.gap_new_mail");
  return { lead, line, said, gap, gapList: many ? names : [], addAccount: false };
}

/** Whether the brief is due, has something in it and was closed for the day: the card then draws nothing, and `BriefLink` brings it back. */
export function briefClosed(data: Brief | undefined, workspace: string): boolean {
  return !!data && data.form !== null && closedFor(workspace, data.form, data.day) && briefHasContent(data);
}

const longWeekdayFormat = new Intl.DateTimeFormat(undefined, { timeZone: "UTC", weekday: "long" });
const longWeekday = (iso: string) => {
  const [y, m, d] = clockDay(iso).split("-").map(Number);
  return longWeekdayFormat.format(new Date(Date.UTC(y, m - 1, d)));
};

/** What a brief is called: its form, and past noon the morning one is the afternoon's. */
function briefTitle(form: Form, data: Brief, t: T): string {
  if (form === "morning") return t(isAfternoon(new Date(), data.afternoon_from_hour) ? "brief.title.afternoon" : "brief.title.morning");
  return t(form === "evening" ? "brief.title.evening" : "brief.title.monday");
}

const clock = (at: string | null | undefined) => (at ? wallTime(`T${at}`) : "");

function heading(key: string, t: T): string {
  switch (key) {
    case "today":
      return t("brief.section.today");
    case "changed":
      return t("brief.section.changed");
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
function lineText(text: string | null | undefined, due: string | null | undefined): string {
  return wholeShortTitle(text ?? "", due).replace(/[.!]+$/, "");
}

/** What an invitation's line says. A meeting that repeats is one line: new with its first date, called off or back on with how
 * many dates, and any other change with the first date it was made to, the first on each other day of the week, and that later ones
 * have it too. */
function invitation(line: Line, t: T): string {
  if (line.state !== "series") return oneInvitation(line, t);
  const vars = { name: line.person_name ?? "", text: lineText(line.text, line.day), date: day(line.day), time: clock(line.at), count: line.count ?? 0 };
  if (line.change === "new") return t(`brief.line.invitation.new_series${line.person_name ? "" : "_unnamed"}${line.at ? "_at" : ""}`, vars);
  if (line.change === "cancelled" || line.change === "restored") return t(`brief.line.invitation.${line.change}_series`, vars);
  const others = (line.also ?? []).map((x) => (x.at && x.at !== line.at ? t("brief.line.invitation.date_at", { date: day(x.day), time: clock(x.at) }) : day(x.day)));
  if (others.length > 0) return t("brief.line.invitation.later_dates_on", { line: oneInvitation(line, t), dates: listOf(others) });
  return t("brief.line.invitation.later_dates", { line: oneInvitation(line, t) });
}

function oneInvitation(line: Line, t: T): string {
  const vars = { name: line.person_name ?? "", text: lineText(line.text, line.day), date: day(line.day), time: clock(line.at), from: [day(line.from_day), clock(line.from_at)].filter(Boolean).join(" "), place: line.detail ?? "" };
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

/** What a line says. A line that waits for the person's yes is titled as Today's own line is, so the two never disagree. */
export function useLineWords(): (line: Line, queue: QueueLine | undefined, whole?: boolean) => string {
  const { t, tn } = useWords();
  const title = useLineTitle();
  return (line, queue, whole) => lineWords(line, queue, t, tn, title, whole);
}

/** `whole` is for the day's one sentence: its words are never stopped halfway, and a detail is said in its own words alone. */
function lineWords(line: Line, queue: QueueLine | undefined, t: T, tn: Tn, title: (q: QueueLine) => string, whole = false): string {
  const name = line.person_name ?? "";
  const text = whole ? sentenceWords(line.text ?? "", line.day).replace(/[.!]+$/, "") : lineText(line.text, line.day);
  const date = day(line.day);
  switch (line.kind) {
    case "closed":
      return name ? t("brief.line.closed", { name, text }) : t("brief.line.closed_rule", { text });
    case "moved":
      if (line.change === "meeting") return t("brief.line.moved_meeting", { text, date });
      return name ? t("brief.line.moved", { name, text, date }) : t("brief.line.moved_unnamed", { text, date });
    case "moved_ahead":
      return t("brief.line.moved_ahead", { text, date });
    case "news":
      if (line.detail) return name ? t("brief.line.news", { name, text, detail: line.detail }) : t("brief.line.news_unnamed", { text, detail: line.detail });
      return name ? t("brief.line.news_bare", { name, text }) : t("brief.line.news_bare_unnamed", { text });
    case "fact":
      return line.detail && !whole && !sameWords(line.text ?? "", line.detail) ? t("brief.line.fact.evidence", { text, evidence: line.detail }) : text;
    case "requested_action":
      return t("brief.line.requested_action", { name, text });
    case "invitation":
      return invitation(line, t);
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
      return t(line.change === "promised_by" ? "brief.line.commitment.promised_by" : "brief.line.commitment.promised_to", { name, text });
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
  return (
    <Button size="sm" className={styles.open} onClick={() => void attention.showAgain(props.quieted)} aria-label={`${t("brief.show_again")}: ${attention.kindWords(props.quieted)}`}>
      {t("brief.show_again")}
    </Button>
  );
}

/** One line of the brief: its own words open what it is about. */
function LineRow(props: { line: Line; queue: QueueLine | undefined; showAgain?: boolean; onOpen?: () => void }) {
  const { t } = useWords();
  const act = useAct();
  const words = useLineWords();
  const { line } = props;
  const offer = reminderOffer(line);
  const remind = () => {
    if (!offer) return;
    void act(
      () => api.remind(offer.action, { at: offer.at }),
      (result) => ({ message: t("brief.remind.saved", { text: line.text ?? "" }), undo: () => api.undo(result.changeset) }),
    );
  };
  const meta = [line.kind === "own_due" && line.person_name ? t("brief.line.own_due.for", { name: line.person_name }) : "", line.kind === "week_promise" && line.you && line.person_name ? t("brief.line.week.to", { name: line.person_name }) : "", line.on_today_line ? t("brief.line.on_today_marked") : "", line.ready ? t("brief.ready") : ""].filter(Boolean);
  const said = words(line, props.queue);
  return (
    <li className={styles.line} data-kind={line.kind}>
      <span className={styles.what}>
        {props.onOpen ? (
          <button type="button" className={`link-button ${styles.words}`} onClick={props.onOpen}>
            {said}
          </button>
        ) : (
          said
        )}
        {meta.length > 0 && <span className={styles.meta}> {meta.join(" · ")}</span>}
      </span>
      {offer && (
        <Button size="sm" className={styles.open} onClick={remind}>
          {t("brief.remind")}
        </Button>
      )}
      {props.showAgain && line.quieted && <ShowAgain quieted={line.quieted} />}
    </li>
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
 * `untitled` leaves its own heading out, where what holds it is already named after the goals. */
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
              <p className="hint">{goals.confirmed ? t("brief.goals.confirmed") : tn("brief.goals.proposed", shown.length)}</p>
              <ol className={styles.goalList}>
                {shown.map((g) => (
                  // A goal proposed from a to-do keeps its words, with any year-month-day written as a date reads.
                  <li key={g}>{plainDates(g)}</li>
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

/** The message to whoever the person reports to: ask for it, see where it stands, read the draft, copy it. */
export function Message(props: { message: NonNullable<Brief["message"]>; coverage?: Brief["coverage"] }) {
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
      <h3 className={styles.sub}>{t("brief.message.title", { names })}</h3>
      {message.state !== "waiting" && message.state !== "sent" && <p className="hint">{t(canSend ? "brief.message.hint_send" : "brief.message.hint")}</p>}
      {body}
    </div>
  );
}

/** Asked once, when nobody is marked as someone the person reports to: who the weekly message is for, or nobody. */
export function WhoFor(props: { message: NonNullable<Brief["message"]> }) {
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
      <h3 className={styles.sub}>{t("brief.message.who_title")}</h3>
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

/** A group of the brief: a heading and the lines under it, with how many more the brief itself left out. */
interface Group {
  key: string;
  lines: Line[];
  more: number;
}

/** The groups the card opens on: the first two that have lines, up to `most` lines each, and the room one of them leaves goes to the other. */
function openingGroups(groups: Group[], most: number): Group[] {
  const [a, b] = groups.filter((g) => g.lines.length > 0);
  if (!a) return [];
  const second = b?.lines.length ?? 0;
  const first = Math.min(a.lines.length, Math.max(most, 2 * most - second));
  const shown = [{ ...a, lines: a.lines.slice(0, first) }];
  return b ? [...shown, { ...b, lines: b.lines.slice(0, 2 * most - first) }] : shown;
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
  // Two groups of `ui.today.rail_rows` lines at most, before one press shows every group and line, so a long day never makes a long card.
  const [allRows, setAllRows] = useState(false);
  const railRows = useRailRows();
  const narrow = useIsNarrow();
  const due = useBrief(null).data;
  const found = useBrief(asked);
  const queue = useQueue();
  const filter = useSideFilter();
  const id = useId();
  const words = useLineWords();
  const noAccount = useReadiness() === "none";
  const data = found.data ?? due;
  // The morning brief shown for the first time on a day is kept, so the next one covers everything since it; once a day, and nothing refetches on it.
  const shownDay = data?.form === "morning" ? `${props.workspace}:${data.day}` : null;
  useEffect(() => {
    if (shownDay === null || shownBriefs.has(shownDay)) return;
    shownBriefs.add(shownDay);
    void api.briefSeen().catch(() => shownBriefs.delete(shownDay));
  }, [shownDay]);
  if (!data || data.form === null) return null;
  const form = data.form;
  // Closed, the card is gone until it is brought back; a form the person asked for shows whether or not it was closed.
  if (asked === null && closedFor(props.workspace, form, data.day)) return null;
  const byKey = new Map((queue.data ?? []).map((line) => [line.key, line]));
  const queueOf = (line: Line) => (line.queue ? byKey.get(line.queue) : undefined);
  const others = data.forms.filter((f) => f !== form);
  const title = briefTitle(form, data, t);
  const showWords = (f: Form) => (f === "morning" ? t("brief.show.morning") : f === "evening" ? t("brief.show.evening") : t("brief.show.monday"));
  const isUnfolded = !narrow || unfolded;
  const sentence = daySentence(data, (line) => words(line, queueOf(line), true), t, noAccount);
  const lead = sentence.lead || (data.quiet && form !== "monday" ? t(form === "morning" ? "brief.quiet.morning" : "brief.quiet.evening") : "");
  const openLead = sentence.lead && sentence.line ? lineOpener(sentence.line, props) : undefined;
  // What the sentence says and what the page counts beside the list are not said again; what Today already lists comes after what is news.
  const groups: Group[] = data.sections
    .map((section) => ({ key: section.key, more: section.more, lines: section.lines.filter((line) => onSide(line.side, filter.choice) && !sentence.said.includes(line.key) && !(line.kind === "on_today" && line.change === "need")) }))
    .filter((g) => g.lines.length > 0 || g.more > 0)
    .sort((a, b) => Number(a.key === "today") - Number(b.key === "today"));
  const opening = openingGroups(groups, railRows);
  const count = (list: Group[]) => list.reduce((n, g) => n + g.lines.length, 0);
  const hidden = count(groups) - count(opening);
  const whole = allRows || hidden === 0;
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
              {title}
            </button>
          ) : (
            title
          )}
        </h2>
        <div className={styles.headActions}>
          {isUnfolded && (
            <Button size="sm" variant="quiet" onClick={close}>
              {t("brief.done_reading")}
            </Button>
          )}
          <RowMenu label={title} actions={actions} />
        </div>
      </div>
      {isUnfolded && (
        <div id={`${id}-body`} className={styles.body}>
          {(lead || sentence.gap) && (
            <div className={styles.dayline} data-brief-sentence="">
              {lead && (
                <div className={styles.sentence}>
                  {openLead ? (
                    <button type="button" className={`link-button ${styles.words}`} onClick={openLead}>
                      {lead}
                    </button>
                  ) : (
                    lead
                  )}
                </div>
              )}
              {sentence.lead && sentence.line?.quieted && <ShowAgain quieted={sentence.line.quieted} />}
              {sentence.gap && (
                <div className="hint" data-brief-gap="">
                  <p>{sentence.gap}</p>
                  {sentence.addAccount && <AddAccountButton size="sm" label={t("queue.no_account.open")} />}
                  {sentence.gapList.length > 0 && (
                    <ul>
                      {sentence.gapList.map((name, i) => (
                        <li key={`${name}:${i}`}>{name}</li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </div>
          )}
          {form === "monday" && <WeekAhead headingLevel={3} leaveOutAgenda />}
          {/* The goals ask for a decision, so they come straight after the week, before the lines that follow. */}
          {data.goals && <Goals goals={data.goals} />}
          {data.message && (data.message.state === "ask" ? <WhoFor message={data.message} /> : <Message message={data.message} coverage={data.coverage} />)}
          {groups.length > 0 && (
            <div className={styles.groups}>
              {(whole ? groups : opening).map((group) => (
                <div key={group.key} className={styles.section} data-section={group.key}>
                  <h3 className={styles.sub}>{heading(group.key, t)}</h3>
                  {group.lines.length > 0 && (
                    <ul className={styles.lines}>
                      {group.lines.map((line, n) => (
                        <LineRow key={line.key} showAgain={Boolean(line.quieted) && group.lines.findIndex((x) => x.quieted === line.quieted) === n} line={line} queue={queueOf(line)} onOpen={lineOpener(line, props)} />
                      ))}
                    </ul>
                  )}
                  {group.more > 0 && whole && <p className="hint">{tn("brief.more", group.more)}</p>}
                </div>
              ))}
            </div>
          )}
          {hidden > 0 && (
            <MoreButton open={allRows} onPress={() => setAllRows(!allRows)}>
              {allRows ? t("brief.rows.fewer") : tn("brief.rows.more", hidden)}
            </MoreButton>
          )}
        </div>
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
