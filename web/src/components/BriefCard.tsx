// The brief (design 6.32): a card at the top of Today with the morning brief, the evening wrap-up or the Monday briefing,
// whichever is due. Built by rules on the server, so every line here is a kind and its values worded from the sheet. A
// line that waits for the person's yes opens Today's own line; the rest open their record. The card closes for the day,
// which is remembered in this browser only and is no signal of anything. The Monday form also holds the week's goals
// (kept as confirmed) and the message to whoever the person reports to.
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
import { useQueue, useRailRows, useTodayCount, type QueueLine } from "../lib/today";
import { sameWords, sentenceWords, shortTitle, wholeShortTitle } from "../lib/title-dates";
import { useWords } from "../lib/wording";
import { gapIsNoAccount, gapNames, listOf, quietWords, verifiedQuiet } from "../lib/briefing-words";
import { useReadiness } from "../lib/ai-ready";
import { AddAccountButton } from "../ui/AddAccountButton";
import { Button } from "../ui/Button";
import { useLineTitle } from "./TodayQueue";
import { RowMenu } from "./RowMenu";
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
 * and every source behind only for want of one, `gap` gives that one reason and `addAccount` asks for the button that adds one. */
export function daySentence(data: Brief, words: (line: Line) => string, t: T, noAccount = false): { lead: string; gap: string; gapList: string[]; addAccount: boolean } {
  const bare = (line: Line) => words(line).replace(/[.!]+$/, "");
  const changed = data.sections.find((s) => s.key === "changed")?.lines ?? [];
  const first = changed.find((line) => line.kind !== "fact");
  const due = data.sections.find((s) => s.key === "risk")?.lines.find((line) => line.kind === "own_due");
  const last = due ?? data.next_meeting ?? changed[0];
  const prepare = data.sections.find((s) => s.key === "prepare")?.lines[0];
  let lead = "";
  if (first) {
    const consequence = (first.related ?? []).find((r) => r.kind === "consequence");
    lead = consequence ? t("brief.sentence.consequence", { what: bare(first), consequence: bare(consequence) }) : t("brief.sentence.changed", { what: bare(first) });
  } else if (prepare) {
    lead = t("brief.sentence.prepare", { what: bare(prepare) });
  } else if (last) {
    lead = t("brief.sentence.changed", { what: bare(last) });
  } else if (data.quiet && data.form === "morning" && verifiedQuiet(data.coverage)) {
    lead = quietWords(data.coverage, t);
  }
  if (gapIsNoAccount(data.coverage, noAccount)) return { lead, gap: t("brief.sentence.gap_no_account"), gapList: [], addAccount: true };
  const names = gapNames(data.coverage);
  // Several sources behind are one line each, never one run-on sentence.
  const many = data.coverage?.state === "preparing" && names.length > 1;
  const gap = data.coverage?.state !== "preparing" ? "" : many ? t("brief.sentence.gap_many") : names.length > 0 ? t("brief.sentence.gap", { sources: listOf(names) }) : t("brief.sentence.gap_new_mail");
  return { lead, gap, gapList: many ? names : [], addAccount: false };
}

/** Whether the brief is due, has something in it and was closed for the day: the card then leaves a button to bring it back. */
export function briefClosed(data: Brief | undefined, workspace: string): boolean {
  return !!data && data.form !== null && closedFor(workspace, data.form, data.day) && briefHasContent(data);
}

const longWeekdayFormat = new Intl.DateTimeFormat(undefined, { timeZone: "UTC", weekday: "long" });
const longWeekday = (iso: string) => {
  const [y, m, d] = clockDay(iso).split("-").map(Number);
  return longWeekdayFormat.format(new Date(Date.UTC(y, m - 1, d)));
};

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

function LineRow(props: { line: Line; queue: QueueLine | undefined; showAgain?: boolean; onOpenRecord: (kind: string, id: string) => void; onOpenView?: (view: View) => void }) {
  const { t } = useWords();
  const act = useAct();
  const attention = useAttention();
  const words = useLineWords();
  const { line } = props;
  const offer = line.kind === "yes" && line.change === "reminder_offer" && line.link && line.when ? { action: line.link.id, at: line.when } : null;
  const remind = () => {
    if (!offer) return;
    void act(
      () => api.remind(offer.action, { at: offer.at }),
      (result) => ({ message: t("brief.remind.saved", { text: line.text ?? "" }), undo: () => api.undo(result.changeset) }),
    );
  };
  const view = lineView(line);
  const open = () => {
    if (view && props.onOpenView) {
      view(props.onOpenView);
      return;
    }
    if (line.queue && reveal("line", line.queue)) return;
    if (line.link) props.onOpenRecord(line.link.kind, line.link.id);
  };
  const opens = !offer && (Boolean(line.queue) || Boolean(line.link) || Boolean(view && props.onOpenView));
  const meta = [line.kind === "own_due" && line.person_name ? t("brief.line.own_due.for", { name: line.person_name }) : "", line.kind === "week_promise" && line.you && line.person_name ? t("brief.line.week.to", { name: line.person_name }) : "", line.on_today_line ? t("brief.line.on_today_marked") : "", line.kind === "on_today" && line.change === "need" ? (line.subjects ?? []).join(" · ") : "", line.ready ? t("brief.ready") : ""].filter(Boolean);
  return (
    <li className={styles.line} data-kind={line.kind}>
      <span className={styles.what}>{words(line, props.queue)}</span>
      {meta.length > 0 && <span className={styles.meta}>{meta.join(" · ")}</span>}
      {offer && (
        <Button size="sm" className={styles.open} onClick={remind}>
          {t("brief.remind")}
        </Button>
      )}
      {props.showAgain && line.quieted && (
        <Button size="sm" className={styles.open} onClick={() => void attention.showAgain(line.quieted ?? "")} aria-label={`${t("brief.show_again")}: ${attention.kindWords(line.quieted)}`}>
          {t("brief.show_again")}
        </Button>
      )}
      {opens && (
        <Button size="sm" className={styles.open} onClick={open} aria-label={line.kind === "on_today" || line.kind === "carried_late" ? `${t("brief.show_lines")}: ${words(line, props.queue)}` : undefined}>
          {line.kind === "on_today" || line.kind === "carried_late" ? t("brief.show_lines") : t("brief.open")}
        </Button>
      )}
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

/** The goals for the week: the proposed or confirmed ones, and a small form to set them (the cursor in the first field). */
export function Goals(props: { goals: NonNullable<Brief["goals"]> }) {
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
      <h3 className={styles.sub}>{t("brief.goals.title")}</h3>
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

export function BriefCard(props: {
  workspace: string;
  onOpenRecord: (kind: string, id: string) => void;
  onOpenView?: (view: View) => void;
  /** Called when the card is closed for the day, so the screen around it can count it gone. */
  onClosed?: () => void;
  /** Called with the form the person asked for (or none), so the rail's own This week card gives way to the Monday form. */
  onAsked?: (form: Form | null) => void;
}) {
  const { t, tn } = useWords();
  const act = useAct();
  const [asked, setAsked] = useState<Form | null>(null);
  const { onAsked } = props;
  useEffect(() => onAsked?.(asked), [asked, onAsked]);
  useBriefClosings();
  const [unfolded, setUnfolded] = useState<boolean | null>(null);
  // The card holds `ui.today.rail_rows` lines before one button says how many more there are, so a long day never makes the rail longer than the queue.
  const [allRows, setAllRows] = useState(false);
  const railRows = useRailRows();
  const narrow = useIsNarrow();
  const found = useBrief(asked);
  const queue = useQueue();
  const filter = useSideFilter();
  // How many things need the person is Today's own count (the heading's), so the two never disagree.
  const needing = useTodayCount(filter.picked);
  const id = useId();
  const words = useLineWords();
  const noAccount = useReadiness() === "none";
  const data = found.data;
  // The morning brief shown for the first time on a day is kept, so the next one covers everything since it; once a day, and nothing refetches on it.
  const shownDay = data?.form === "morning" ? `${props.workspace}:${data.day}` : null;
  useEffect(() => {
    if (shownDay === null || shownBriefs.has(shownDay)) return;
    shownBriefs.add(shownDay);
    void api.briefSeen().catch(() => shownBriefs.delete(shownDay));
  }, [shownDay]);
  if (!data || data.form === null) return null;
  const form = data.form;
  if (closedFor(props.workspace, form, data.day)) {
    if (!briefHasContent(data)) return null;
    return (
      <p className={styles.reopen} data-brief-closed={form}>
        <Button variant="quiet" onClick={() => reopenFor(props.workspace, form, data.day)}>
          {form === "morning" ? t("brief.show.morning") : form === "evening" ? t("brief.show.evening") : t("brief.show.monday")}
        </Button>
      </p>
    );
  }
  const byKey = new Map((queue.data ?? []).map((line) => [line.key, line]));
  const others = data.forms.filter((f) => f !== form);
  const title = form === "morning" ? t(isAfternoon(new Date(), data.afternoon_from_hour) ? "brief.title.afternoon" : "brief.title.morning") : form === "evening" ? t("brief.title.evening") : t("brief.title.monday");
  const showWords = (f: Form) => (f === "morning" ? t("brief.show.morning") : f === "evening" ? t("brief.show.evening") : t("brief.show.monday"));
  const quiet = form === "morning" ? t("brief.quiet.morning") : t("brief.quiet.evening");
  const isUnfolded = unfolded ?? (!narrow && form !== "morning");
  const sentence = daySentence(data, (line) => words(line, line.queue ? byKey.get(line.queue) : undefined, true), t, noAccount);
  return (
    <section className={styles.card} aria-labelledby={`${id}-head`} data-brief={form} data-folded={!isUnfolded ? "" : undefined}>
      <div className={styles.head}>
        <h2 id={`${id}-head`} className={styles.title}>
          <button type="button" className={styles.foldToggle} aria-expanded={isUnfolded} aria-controls={`${id}-body`} onClick={() => setUnfolded(!isUnfolded)}>
            {title}
          </button>
        </h2>
        <div className={styles.headActions}>
          {/* A day with nothing in it has no other forms to ask for: the brief shows by itself at its time. */}
          {/* Folded on a phone the card is one line, its title and its menu; the buttons come when it unfolds. */}
          {!data.quiet &&
            !(narrow && !isUnfolded) &&
            !props.onOpenView &&
            others.map((f) => (
              <Button key={f} size="sm" onClick={() => setAsked(f)}>
                {showWords(f)}
              </Button>
            ))}
          {/* One primary (the other form of the brief), then the card's menu: the week's briefing is offered until it is used or
              dismissed (dismissing ends the offer for this week only), and the card closes for the day. */}
          <RowMenu
            label={title}
            actions={[
              // Where the card has its own "Read the briefing" button, the other forms are in this menu: one button, not three.
              ...(props.onOpenView && !data.quiet ? others.map((f) => ({ id: `show-${f}`, label: showWords(f), run: () => setAsked(f) })) : []),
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
              {
                id: "close",
                label: t("brief.close"),
                run: () => {
                  closeFor(props.workspace, form, data.day);
                  props.onClosed?.();
                  void act(
                    async () => undefined,
                    () => ({ message: t("brief.closed"), undo: async () => (reopenFor(props.workspace, form, data.day), { undo: "done" as const }) }),
                  );
                },
              },
            ]}
          />
        </div>
      </div>
      {!(narrow && !isUnfolded) && (sentence.lead || sentence.gap || props.onOpenView) && (
        <div className={styles.dayline} data-brief-sentence="">
          {sentence.lead && <p className={styles.sentence}>{sentence.lead}</p>}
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
          {props.onOpenView && (
            <p className={styles.actions}>
              <Button size="sm" onClick={() => props.onOpenView?.(briefingView(form))}>
                {t("briefing.read")}
              </Button>
            </p>
          )}
        </div>
      )}
      {data.on_today > 0 && (
        <p className={styles.summary} data-brief-summary="">
          {tn("brief.on_today", data.on_today)}
        </p>
      )}
      <div id={`${id}-body`} hidden={!isUnfolded}>
        {form === "monday" && <WeekAhead headingLevel={3} leaveOutAgenda />}
        {/* The goals ask for a decision, so they come straight after the week, before the lines that follow. */}
        {data.goals && <Goals goals={data.goals} />}
        {data.message && (data.message.state === "ask" ? <WhoFor message={data.message} /> : <Message message={data.message} coverage={data.coverage} />)}
        {(() => {
          const filtered = data.sections
            .map((section) => ({ section, lines: section.lines.filter((line) => onSide(line.side, filter.choice)) }))
            .filter(({ section, lines }) => lines.length > 0 || section.lines.length === 0);
          let room = allRows ? Number.POSITIVE_INFINITY : railRows;
          const capped = filtered.map(({ section, lines }) => {
            const take = Math.min(lines.length, room);
            room -= take;
            return { section, lines: lines.slice(0, take), left: lines.length - take };
          });
          const hidden = capped.reduce((sum, c) => sum + c.left, 0);
          return (
            <>
              {capped
                .filter(({ section, lines }) => lines.length > 0 || section.lines.length === 0)
                .map(({ section, lines }) => (
                  <div key={section.key} className={styles.section} data-section={section.key}>
                    <h3 className={styles.sub}>{heading(section.key, t)}</h3>
                    <ul className={styles.lines}>
                      {lines.map((line, n) => (
                        <LineRow key={line.key} showAgain={Boolean(line.quieted) && lines.findIndex((x) => x.quieted === line.quieted) === n} line={line.kind === "on_today" && line.change === "need" && needing ? { ...line, count: needing } : line} queue={line.queue ? byKey.get(line.queue) : undefined} onOpenRecord={props.onOpenRecord} onOpenView={props.onOpenView} />
                      ))}
                    </ul>
                    {section.more > 0 && !hidden && <p className="hint">{tn("brief.more", section.more)}</p>}
                  </div>
                ))}
              {(hidden > 0 || (allRows && filtered.reduce((n, f) => n + f.lines.length, 0) > railRows)) && (
                <p className={styles.actions} data-brief-more="">
                  <Button variant="quiet" size="sm" aria-expanded={allRows} onClick={() => setAllRows(!allRows)}>
                    {allRows ? t("brief.rows.fewer") : tn("brief.rows.more", hidden)}
                  </Button>
                </p>
              )}
            </>
          );
        })()}
        {data.quiet && form !== "monday" && <p className={styles.quiet}>{quiet}</p>}
      </div>
    </section>
  );
}
