// One entry of the calendar page (design 7.7): the button that opens its details beside the calendar, and the words that
// say what it is, when it is and where it comes from. The calendar an entry comes from is always a word (in the button's
// name for a screen reader), with the calendar's color as a small mark beside it when one is set (with several sides, the side's color
// on the entry's edge instead, and its name in the button's name), so nothing is told apart by color alone; the app's own entries have a dashed edge as well as their words.
import { plainTitle } from "../lib/title-dates";
import { useNoted } from "./NoteBox";
import { useAct } from "../lib/act";
import { api, type S } from "../lib/api";
import { day, wallTime } from "../lib/dates";
import { deliveryStatusWord, deliveryTitle } from "../lib/deliveries";
import { entryOnDate, eventPageView, recordView, viewHref } from "../lib/views";
import type { useWords } from "../lib/wording";
import { Button as AriaButton } from "react-aria-components";
import { Icon } from "../ui/Icon";
import { Pill } from "../ui/Pill";
import { SideMark } from "../ui/SideMark";
import { useCheckNow } from "../ui/RoundCheck";
import { DoneCheck } from "./DoneWays";
import { Tooltip } from "../ui/Tooltip";
import styles from "./Schedule.module.css";
import { undone } from "../lib/undo-outcome";

export type Entry = S["ScheduleEntryView"];
export type T = ReturnType<typeof useWords>["t"];

/** What the screen knows about the calendars: each one's name and color mark, by the id of its source. */
export interface Calendars {
  name: (id: string) => string | undefined;
  color: (id: string) => string | undefined;
  /** Whether a calendar can't be read until the person signs in again, so what it shows is from its last read. */
  stale?: (id: string) => boolean;
  /** When a calendar was last read (a date-time), by the id of its source; none when it never was. */
  readAt?: (id: string) => string | undefined;
  /** What kind of place a calendar is kept in, in words ("Google Calendar"), by the id of its source; none for one that names none. */
  service?: (id: string) => string | undefined;
  /** The calendars the person reads, each with its name and mark, for the legend; left out where there is no legend. */
  list?: Array<{ id: string; name: string; color: string | null }>;
  /** The side an entry is on, as its color slot and name, worked out once by the screen; none for an entry on no known side, or when the person has one side. */
  side?: (side: string | null | undefined) => { slot: number; name: string } | null;
  /** Whether there is more than one side, so an entry's color is its side's (with a neutral edge when its side is not known). */
  bySide?: boolean;
}

/** Whether an entry is a day the app keeps (a to-do due, a project's target day, a saved day), which is in no calendar. */
export const ofNoCalendar = (entry: Pick<Entry, "kind">): boolean => entry.kind === "due" || entry.kind === "target" || entry.kind === "fact";

/** Whether pressing an entry opens the saved input it was read from: a saved day with one. */
export const opensSource = (entry: Entry): boolean => entry.kind === "fact" && !!entry.source;

/** The page an entry leads straight to, with no details of its own beside the calendar: a target day its project's, a saved day the person
 * typed its own. None for an entry that opens its details, or the input it was read from. */
export const entryLink = (entry: Entry): string | null => (entry.kind === "target" || (entry.kind === "fact" && !entry.source) ? entryHref(entry) : null);

/** The names of the other calendars that hold the same entry (the same invitation in two accounts), none when it is in one. */
export function alsoIn(entry: Entry, calendars: Calendars): string[] {
  return (entry.also_in ?? []).flatMap((id) => {
    const name = calendars.name(id);
    return name ? [name] : [];
  });
}

/** The name of a place an entry was read from: its calendar's, the app's own, or a saved day; `first` where it starts a line. */
const placeName = (place: { kind: Entry["kind"]; source: string }, nameOf: (id: string) => string | undefined, t: T, first = false): string =>
  place.kind === "fact"
    ? t(first ? "schedule.place.saved_first" : "schedule.place.saved")
    : place.kind === "own"
      ? t("schedule.pane.calendar_own")
      : (nameOf(place.source) ?? t(first ? "schedule.place.calendar_first" : "schedule.place.calendar"));

/** Every place one payment was read from, for an entry that stands for more than one, its own first and each with its words there; none for
 * an entry read from one place. */
export const allPlaces = (entry: Entry, nameOf: (id: string) => string | undefined, t: T): string[] => {
  const also = entry.also ?? [];
  return also.length === 0 ? [] : [entry, ...also].map((p) => t("schedule.place.words", { place: placeName(p, nameOf, t, true), title: p.title }));
};

/** Those places as a list, a line each. */
export const Places = (props: { places: string[] }) => (
  <ul className={styles.places}>
    {props.places.map((p, n) => (
      <li key={n}>{p}</li>
    ))}
  </ul>
);

/** Which entry, on which day (an entry that goes on over several days is one on each). */
export function entryKey(entry: Entry, date: string | null): string {
  return [entry.kind, entry.snapshot, date ?? "", entry.begins ?? ""].join("|");
}

/** The page of an entry in the app: a to-do's, the app's own entry's, the entry kept for a connected event, or, for an event
 * the app keeps no entry for, a read-only page of what its calendar says. */
export function entryHref(entry: Entry): string {
  if (entry.kind === "due" && entry.action) return viewHref(recordView("action", entry.action));
  if (entry.kind === "target") return viewHref(recordView("project", entry.snapshot));
  if (entry.kind === "fact") return viewHref(recordView("fact", entry.snapshot));
  if (entry.own) return viewHref(recordView("event", entryOnDate(entry.snapshot, entry.occurrence)));
  if (entry.entry) return viewHref(recordView("event", entry.entry));
  return viewHref(eventPageView(entry.snapshot, entry.start));
}

/** What some days hold, each kind counted under its own name ("1 entry · 2 due · 8 deliveries"): what has a time, what is all day, the to-dos due,
 * the deliveries, the target days and the saved days. An entry is counted once however many days it is drawn on; what was called off and a
 * finished to-do are not counted. */
export function heldWords(days: ReadonlyArray<{ all_day: Entry[]; timed: Entry[] }>, tn: ReturnType<typeof useWords>["tn"]): string[] {
  const count = (list: Entry[]) => new Set(list.filter((e) => !e.cancelled).map((e) => [e.kind, e.snapshot, e.start].join("|"))).size;
  const meeting = (e: Entry) => !ofNoCalendar(e) && e.kind !== "delivery";
  const every = days.flatMap((d) => [...d.all_day, ...d.timed]);
  const found: [string, number][] = [
    ["schedule.meetings", count(days.flatMap((d) => d.timed.filter(meeting)))],
    ["schedule.all_day_count", count(days.flatMap((d) => d.all_day.filter(meeting)))],
    ["schedule.due_count", count(every.filter((e) => e.kind === "due" && e.state !== "done"))],
    ["schedule.delivery_count", count(every.filter((e) => e.kind === "delivery"))],
    ["schedule.target_count", count(every.filter((e) => e.kind === "target"))],
    ["schedule.saved_count", count(every.filter((e) => e.kind === "fact"))],
  ];
  return found.filter(([, n]) => n > 0).map(([key, n]) => tn(key, n));
}

/** What the entry is called on the screen: a due date says so and where the to-do stands, and whose it is when it isn't the person's own; a
 * target day and a saved day say what kind of day they are. */
export function entryTitle(entry: Entry, t: T): string {
  if (entry.kind === "due") return t(`schedule.due_title.${entry.state ?? "open"}`, { title: dueWords(entry, t) });
  if (entry.kind === "target") return t("schedule.target_title", { name: entry.title });
  if (entry.kind === "fact") return t("schedule.saved_title", { kind: dayKind(entry, t), title: plainTitle(entry.title, entry.start) });
  return entry.title;
}

/** What kind of day a saved day is ("Renewal", "Bill"). */
export const dayKind = (entry: Pick<Entry, "day_kind">, t: T): string => t(entry.day_kind ? `schedule.timeline.fact.${entry.day_kind}` : "schedule.timeline.kind.fact");

/** A to-do's own words, with its owners when it is somebody else's. */
function dueWords(entry: Entry, t: T, title = entry.title): string {
  const whose = entry.whose ?? [];
  return whose.length > 0 ? t("schedule.due_title.whose", { title, who: whose.map((o) => o.name).join(", ") }) : title;
}

/** Who added one of the app's own entries, read from the entry's `made_by`: the person's own say "Added by you", one the assistant
 * found says so, so the label is true. */
export function ownWords(entry: { made_by?: "assistant" | "person" | null }, t: T): string {
  return t(entry.made_by === "assistant" ? "made_by.added.assistant" : "schedule.entry.own");
}

/** Where the entry comes from, in words. */
export function fromWords(entry: Entry, calendars: Calendars, t: T): string {
  if (entry.kind === "due") return t("schedule.from_due");
  if (entry.kind === "target") return t("schedule.from_target");
  if (entry.kind === "fact") return t(entry.source ? "schedule.from_saved" : "schedule.from_saved_typed");
  if (entry.own) return ownWords(entry, t);
  const name = calendars.name(entry.source);
  const also = [...alsoIn(entry, calendars), ...(entry.also ?? []).map((p) => placeName(p, calendars.name, t))];
  if (name && also.length > 0) return t("schedule.from_source_also", { source: name, others: also.join(", ") });
  return name ? t("schedule.from_source", { source: name }) : t("schedule.from_source_unknown");
}

/** When the entry is on its day, short: its start, "Until" its end for one that began earlier, or nothing for an all-day entry. */
export function shortWhen(entry: Entry, t: T): string {
  if (entry.slot === "all_day") return "";
  if (entry.begins) return wallTime(entry.begins);
  return entry.ends ? t("today.agenda.until", { time: wallTime(entry.ends) }) : "";
}

/** When the entry is on a day, in full words, for its details. */
export function fullWhen(entry: Entry, date: string | null, t: T): string {
  if (!date) return t("schedule.pane.not_dated");
  if (entry.slot === "all_day") return t("schedule.event.all_day", { date: day(date) });
  if (entry.begins && entry.ends) return t("schedule.event.range_same_day", { date: day(date), start: wallTime(entry.begins), end: wallTime(entry.ends) });
  if (entry.begins) return t("schedule.event.day_and_time", { date: day(date), time: wallTime(entry.begins) });
  return entry.ends ? t("schedule.event.day_and_time", { date: day(date), time: t("today.agenda.until", { time: wallTime(entry.ends) }) }) : t("schedule.event.all_day", { date: day(date) });
}

/** Where an entry is, for its second line: the calendar it is in by name, "Added by you" for the app's own (or "Added by" the
 * assistant, for one it found), nothing for a due date (its title says it). The other calendars that hold the same entry are named in
 * its details ("Also in"), not on the row, where a count of calendars read as a double booking. */
export function calendarWords(entry: Entry, calendars: Calendars, t: T): string {
  if (ofNoCalendar(entry)) return "";
  if (entry.own) return ownWords(entry, t);
  return calendars.name(entry.source) ?? "";
}

/** The second line of an entry's block: when it begins, and where. The calendar's own name is the block's color and its name for a
 * screen reader and its tooltip, so the line stays short enough for a narrow column; the other calendars that hold it are in its details. */
export function blockLine(entry: Entry, calendars: Calendars, t: T): string {
  const { time, rest } = blockLineParts(entry, calendars, t);
  return [time, rest].filter(Boolean).join(" · ");
}

/** The same line in its two parts: the time, which is never cut or broken across lines, and the rest (the place, the calendars), which
 * is the part that shortens when the box is narrow. */
export function blockLineParts(entry: Entry, _calendars: Calendars, t: T): { time: string; rest: string } {
  return { time: shortWhen(entry, t), rest: entry.where?.trim() ?? "" };
}

/** How many calendars the identical entries folded into one row are held in: each calendar once (the app's own counts as one). */
export const calendarsOf = (items: readonly Entry[]): number => new Set(items.map((e) => (e.own ? "own" : ofNoCalendar(e) ? `${e.kind}:${e.snapshot}` : e.source))).size;

/** The words beside a row that stands for several identical entries: "in 3 calendars" when each is held in a calendar of its own (a public
 * holiday every calendar carries), else "3 copies" (one to-do made from a message several mailboxes hold). */
export function copiesWords(count: number, calendars: number, t: T): string {
  return calendars === count ? t("schedule.copies.calendars", { n: count }) : t("schedule.copies.same", { n: count });
}

/** The entry as a button. `time` puts its start before its title (a list of titles), left off where the grid's position says it.
 * `block` is the grid's block: the title, then the time and calendar on a line under it, so a block says what it is at a glance. */
export function EntryButton(props: {
  entry: Entry;
  date: string | null;
  calendars: Calendars;
  time: boolean;
  block?: boolean;
  /** A row of a clash card: the calendar's mark and the title, nothing else. */
  clash?: boolean;
  /** The block is too short for a second line of its own: the line runs on after the title. */
  short?: boolean;
  /** The block is one lane of several side by side: its title may be cut to two lines, so the whole of it shows on hover and on focus. */
  lane?: boolean;
  /** The first lane of a side-by-side clash: it starts with the word "Clash" and its icon, so a clash is never told by the icon alone. */
  tag?: boolean;
  /** How many identical entries this one stands for, when more than one. */
  count?: number;
  /** How many calendars those identical entries are held in (`calendarsOf`), so the count says "in 3 calendars" or "3 copies". */
  heldIn?: number;
  /** A to-do's due date is written with its title alone (the to-do's own mark says what it is), where a day's width is short: the whole
   * title, "Due:" included, shows on hover and focus. */
  bare?: boolean;
  /** An all-day entry that goes on over several days is one bar: it joins the day before and the day after when they hold it. */
  join?: { from?: boolean; to?: boolean };
  /** The entry is in a day's column among several (Week, Month): a delivery says what is in it before the shop's name, and how far it has got
   * is a mark with its words on hover and for a screen reader, so neither takes the room of the name. */
  tight?: boolean;
  selected: boolean;
  onOpen: (entry: Entry, date: string | null) => void;
  t: T;
}) {
  const { entry, t } = props;
  const act = useAct();
  const noted = useNoted();
  const done = () =>
    act(
      () => api.actionStatus(entry.action as string, "done"),
      (result) => ({ message: noted(t("toast.action_done_named", { text: entry.title }), result.request, result.questions_closed), undo: () => undone(api.actionStatus(entry.action as string, "open")) }),
      undefined,
      { once: `entry-done:${entry.action}` },
    );
  const [checked, tick] = useCheckNow(done);
  const status = deliveryStatusWord(entry, t);
  // A to-do that is done says so by a check mark with its word, in place of the circle that would tick it.
  const finished = entry.kind === "due" && entry.state === "done";
  const when = props.time ? shortWhen(entry, t) : "";
  // With more than one side the entry's color is its side's (its 3px edge; the key is the side filter's chips), and an entry whose side is
  // not known has a neutral edge. With one side the calendar's own color tells calendars apart.
  const found = props.calendars.side?.(entry.side) ?? null;
  const slot = found?.slot ?? null;
  const sideName = found?.name ?? "";
  const color = !props.calendars.bySide && !entry.own && !ofNoCalendar(entry) ? props.calendars.color(entry.source) : undefined;
  const stale = !entry.own && !ofNoCalendar(entry) && !!props.calendars.stale?.(entry.source);
  const line = props.block && !props.clash ? blockLineParts(entry, props.calendars, t) : null;
  const calledOffWhy = entry.cancelled && entry.called_off_why ? t("today.agenda.called_off_why", { why: entry.called_off_why }) : "";
  const full = [entryTitle(entry, t), shortWhen(entry, t), calendarWords(entry, props.calendars, t), calledOffWhy].filter(Boolean).join(" · ");
  const attrs = {
    className: [props.clash ? styles.clashRow : styles.chip, props.block ? styles.block : "", entry.own || ofNoCalendar(entry) ? styles.own : "", props.selected ? styles.selected : ""].filter(Boolean).join(" "),
    "data-entry-key": entryKey(entry, props.date),
    "data-kind": entry.kind,
    "data-color": color,
    "data-side-slot": slot ?? undefined,
    "data-source": entry.own ? "own" : ofNoCalendar(entry) ? "" : entry.source,
    "data-state": entry.kind === "due" ? entry.state : undefined,
    "data-selected": props.selected ? "" : undefined,
    "data-short": props.short ? "" : undefined,
    "data-lane": props.lane ? "" : undefined,
    "data-tagged": props.tag ? "" : undefined,
    "data-stale": stale ? "" : undefined,
    "data-join-from": props.join?.from ? "" : undefined,
    "data-join-to": props.join?.to ? "" : undefined,
  };
  const inner = (
    <>
      {props.tag && (
        // The first lane of a clash starts with the icon and the word on a line of its own, so a clash is never told by the icon alone.
        <span className={styles.clashTag} data-clash-tag="">
          <Icon name="alert" size={14} />
          {t("schedule.clash.head")}
        </span>
      )}
      {color && (!props.block || props.clash) && <span className={styles.mark} data-color={color} aria-hidden="true" />}
      {status && props.tight && (
        <span className={styles.statusMark} data-status-mark={entry.delivery?.status} title={status}>
          <Icon name={entry.delivery?.status === "arrived" ? "check" : "truck"} size={14} />
          <span className="sr">{status}: </span>
        </span>
      )}
      {finished && (
        <span className={styles.statusMark} data-status-mark="done">
          <Icon name="check" size={14} />
          {props.bare && <span className="sr">{t("schedule.timeline.state.done")}: </span>}
        </span>
      )}
      {when && <span className={styles.when}>{when}</span>}
      <span className={entry.cancelled ? `${styles.name} ${styles.struck}` : styles.name}>{props.bare && entry.kind === "due" && (entry.state === "open" || finished) ? dueWords(entry, t, plainTitle(entry.title, props.date)) : props.tight && entry.delivery ? deliveryTitle(entry.title) : entryTitle(entry, t)}</span>
      {props.count && props.count > 1 && (
        <>
          <span className={styles.times}>
            <span className={styles.sep}>{" · "}</span>
            {copiesWords(props.count, props.heldIn ?? props.count, t)}
          </span>
        </>
      )}
      {props.clash && <SideMark side={entry.side} />}
      {entry.cancelled && <Pill tone="warn">{t(entry.held ? "calledoff.on_hold" : "today.agenda.called_off")}</Pill>}
      {status && !props.tight && <Pill tone={entry.delivery?.status === "arrived" ? "ok" : "neutral"}>{status}</Pill>}
      {line && (line.time || line.rest) && (
        <span className={styles.line} data-entry-line="">
          {line.time && (
            <span className={styles.lineTime} data-entry-time="">
              {line.time}
            </span>
          )}
          {line.rest && (
            <span className={styles.linePlace}>
              {line.time && <span className={styles.sep}>{" · "}</span>}
              {line.rest}
            </span>
          )}
        </span>
      )}
      {stale && (
        <span className={styles.staleNote} data-stale-note="" aria-hidden="true">
          {t("schedule.entry.stale_short")}
        </span>
      )}
      <span className="sr">
        , {fromWords(entry, props.calendars, t)}
        {sideName ? `, ${t("schedule.entry.side_sr", { side: sideName })}` : ""}
        {stale ? `. ${t("schedule.entry.stale")}` : ""}
      </span>
    </>
  );
  // A lane of a side-by-side clash cuts its title to two lines, and so does a chip of the Month or of a list: the whole of it shows on
  // hover and on keyboard focus (a tooltip does both; a native title does only the first). A block of the grid keeps its title.
  const tipText = props.lane ? full : props.time && !props.block && !props.clash ? entryTitle(entry, t) : null;
  const link = entryLink(entry);
  const reader = opensSource(entry) ? ({ "aria-haspopup": "dialog" } as const) : {};
  const button = link ? (
    <a {...attrs} href={link} title={full}>
      {inner}
    </a>
  ) : tipText ? (
    <Tooltip text={tipText} placement="top">
      <AriaButton {...attrs} {...reader} onPress={() => props.onOpen(entry, props.date)}>
        {inner}
      </AriaButton>
    </Tooltip>
  ) : (
    <button type="button" {...attrs} {...reader} title={props.block || props.clash ? full : undefined} onClick={() => props.onOpen(entry, props.date)}>
      {inner}
    </button>
  );
  // A to-do among the entries has the same mark as on the To-dos list; a calendar's entry has none, only its calendar's edge.
  return entry.kind === "due" && entry.action && !finished ? (
    <span className={styles.dueRow} data-due-row="">
      <DoneCheck small checked={checked} text={entry.title} onClick={tick} />
      {button}
    </span>
  ) : (
    button
  );
}
