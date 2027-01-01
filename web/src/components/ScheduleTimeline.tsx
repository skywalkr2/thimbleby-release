// The Timeline view of the calendar page (design 7.7): where each piece of work stands over the coming weeks. One lane for each
// project that has something in the range, grouped under its side; on a lane each kind of thing has a shape of its own, a bar when it runs
// over several days, and the key names every shape drawn. A lane with more than it has rows for keeps its place and shows a count for each
// week, which opens that week's items under it. Days people don't work are hatched on the lanes they apply to, and each item is a button:
// focus or the pointer shows its details in the panel beside the lanes, which stays in view, and Enter opens a calendar entry's details
// (in the same panel) or the page of anything else. Without room for the panel the details are a card beside the item. In a window too
// narrow for the weeks the same items are a list by week, so nothing scrolls sideways. Every item has its kind, day and state in its name,
// so nothing is told apart by color or shape alone.
import { useEffect, useLayoutEffect, useRef, useState, type FocusEvent as ReactFocusEvent, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import type { S } from "../lib/api";
import { deliveryStatusWord } from "../lib/deliveries";
import { addDays, dayOfMonth, day, monthDay, monthDays, monthDayLong, weekday } from "../lib/dates";
import { ALONE_ROWS, breakable, byWeek, fitsTimeline, GROUP_ROWS, labelMaxFor, LABEL_W, packLane, PANEL_GAP, PANEL_W, panelBeside, PITCH_BESIDE, PITCH_MIN, runsOf, textWidth, TOUCH, weekOrder, weekStarts, daysBetween, type LabelWords } from "../lib/timeline";
import { useWidth } from "../lib/media";
import { recordView, toHash } from "../lib/views";
import { useWords } from "../lib/wording";
import { Definition, DefinitionList } from "../ui/DefinitionList";
import { Icon } from "../ui/Icon";
import { IconButton } from "../ui/IconButton";
import { placeCard } from "../ui/cardPlacement";
import { PaneTitle } from "../ui/PaneTitle";
import { allPlaces, entryKey, fullWhen, opensSource, Places, type Entry } from "./ScheduleEntry";
import styles from "./ScheduleTimeline.module.css";

export type TimelineData = S["TimelineView"];
export type Lane = S["TimelineLaneView"];
export type Item = S["TimelineItemView"];
type T = ReturnType<typeof useWords>["t"];

/** What is drawn for a thing: one shape for each kind, and one each for what is late and for what is done or has arrived. */
type Mark = "entry" | "todo" | "promise" | "target" | "saved" | "late" | "done";
const KIND_MARK: Record<Item["kind"], Mark> = { entry: "entry", todo: "todo", promise: "promise", target: "target", fact: "saved" };
/** A row holds a title of two lines; a single-line title is centred in it. */
const ROW = 40;

/** Where an item's own page is: a to-do's, a project's, a fact's. A calendar entry opens its details instead. */
export const itemView = (item: Item) => recordView(item.kind === "target" ? "project" : item.kind === "fact" ? "fact" : "action", item.id);

const kindWord = (item: Item, t: T) => (item.kind === "fact" && item.detail ? t(`schedule.timeline.fact.${item.detail}`) : t(`schedule.timeline.kind.${item.kind}`));

/** Whether an item is a delivery that has arrived: it is marked as every other view marks one, with a check and its word. */
const hasArrived = (item: Item): boolean => item.entry?.delivery?.status === "arrived";

/** How far an item has got, in words: a to-do's or a promise's state, how far a delivery has got, or that an entry is called off; empty for
 * anything else. */
const stateWord = (item: Item, t: T): string =>
  item.entry?.cancelled ? t("today.agenda.called_off") :
  item.entry?.state === "on_hold" ? t("schedule.timeline.state.on_hold") :
  item.entry?.state === "to_check" ? t("schedule.timeline.state.to_check") :
  item.kind === "todo" || item.kind === "promise" ? t(`schedule.timeline.state.${item.state}`) : ((item.entry && deliveryStatusWord(item.entry, t)) ?? "");

/** When an item is, in words: its day, or its days, and for a calendar entry its time. */
function whenOf(item: Item, t: T): string {
  if (item.kind === "entry" && item.entry && item.start === item.end) return fullWhen(item.entry, item.start, t);
  // A to-do past its day is drawn at today with the day it was due.
  if (item.state === "overdue" && item.detail) return t("schedule.timeline.when_overdue", { day: day(item.detail) });
  return item.start === item.end ? day(item.start) : t("schedule.timeline.when_range", { start: day(item.start), end: day(item.end) });
}

/** The day a mark or row shows beside an item's title: its day; for a to-do past its day, drawn at today, the day it was due ("due Oct 14"). */
function shownDay(item: Item, t: T, withWeekday = false): string {
  if (item.state === "overdue" && item.detail) return t("schedule.timeline.due_on", { day: monthDay(item.detail) });
  if (withWeekday && item.start !== item.end) {
    const ends = monthDays(item.start, item.end);
    return t("schedule.timeline.range_short", { start: `${weekday(item.start)} ${ends.start}`, end: ends.end });
  }
  return withWeekday ? `${weekday(item.start)} ${monthDay(item.start)}` : monthDay(item.start);
}

/** The words that name an item for a screen reader and for its details: what it is, what it is called, when, and, for a to-do
 * or a promise, where it stands. */
/** Whether an item is a calendar entry that is in a clash. */
const inClash = (item: Item, clashing?: ReadonlySet<string>): boolean => !!item.entry && !!clashing?.has(`${item.entry.snapshot}#${item.entry.start}`);

export function itemName(item: Item, t: T): string {
  const vars = { kind: kindWord(item, t), title: item.title, when: whenOf(item, t), state: stateWord(item, t) };
  return vars.state ? t("schedule.timeline.item", vars) : t("schedule.timeline.item_plain", vars);
}

/** The key of an item among the others on the page (a calendar entry shares the key its details open under). */
export const itemKey = (lane: Lane, item: Item): string => (item.entry ? entryKey(item.entry, item.start) : `${item.kind}|${item.id}|${item.start}|${lane.project ?? ""}`);

const markOf = (item: Item): Mark => (item.state === "done" || hasArrived(item) ? "done" : item.state === "overdue" ? "late" : KIND_MARK[item.kind]);

/** The drawing inside a mark that is more than a box or a ring: a promise is a speech bubble, a saved day a bookmark, what is late a
 * triangle with its point, and what is done a check. */
function MarkDrawing(props: { mark: string }) {
  if (props.mark === "late") return <Icon name="alert" size={16} />;
  if (props.mark === "done") return <Icon name="check" size={12} />;
  const path = props.mark === "promise" ? "M2.5 2.5h11v8H8l-3 3v-3H2.5z" : props.mark === "saved" ? "M4 1.75h8v12.5l-4-3.5-4 3.5z" : null;
  return path ? (
    <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
      <path d={path} fill="var(--surface)" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
    </svg>
  ) : null;
}

function Shape(props: { item: Item }) {
  const mark = markOf(props.item);
  return (
    <span className={styles.shape} data-shape={mark} data-state={mark === "done" ? "done" : props.item.state} aria-hidden="true">
      <MarkDrawing mark={mark} />
    </span>
  );
}

/** A thing's title on a lane: a saved day's in a few words, anything else's own. */
const laneWords = (item: Item): string => item.short || item.title;

/** Whether an item is an entry of a connected calendar, which is drawn in its calendar's or its side's color. */
const ofCalendar = (item: Item): item is Item & { entry: Entry } => item.kind === "entry" && !!item.entry && !item.entry.own;

/** A calendar entry opens its details and a saved day the input it was read from; anything else its page. */
function open(item: Item, onOpen: (entry: Entry, date: string) => void) {
  if (item.entry && (item.kind === "entry" || opensSource(item.entry))) onOpen(item.entry, item.start);
  else window.location.hash = toHash(itemView(item));
}

/** What a lane is called, with the project it is inside when that has no lane of its own. */
function laneTitle(lane: Lane, other: string, t: T): string {
  const name = lane.name || other;
  return lane.parent_name ? `${name}, ${t("schedule.timeline.under", { parent: lane.parent_name })}` : name;
}

/** The day an item is on the list: what is past due is held at today as one stack, so it is told apart by the day it was due. */
const dueDay = (item: Item): string => (item.state === "overdue" && item.detail ? item.detail : item.start);

/** The workspace's days off as one lane has them: a holiday the lane's side works is not a day off there. */
const offFor = (off: TimelineData["off_days"], lane: Lane) => off.filter((o) => !(o.kind === "holiday" && (lane.works_on ?? []).includes(o.day)));

type Active = { item: Item; lane: Lane };

function Details(props: { active: Active; off: TimelineData["off_days"]; other: string; calendarName: (id: string) => string | undefined }) {
  const { t } = useWords();
  const { item, lane } = props.active;
  // The days off that fall on the item's days, from the workspace's and from its lane.
  const offs = [...offFor(props.off, lane), ...lane.days_off].filter((o) => o.day >= item.start && o.day <= item.end);
  const owners = item.owners.map((o) => o.name).join(", ");
  const places = item.entry ? allPlaces(item.entry, props.calendarName, t) : [];
  const rows: [string, ReactNode][] = [
    [t("schedule.timeline.detail.kind"), kindWord(item, t)],
    [t("schedule.timeline.detail.when"), whenOf(item, t)],
    [t("schedule.timeline.detail.project"), lane.name || props.other],
    ...(owners ? [[t("schedule.timeline.detail.owner"), owners] as [string, string]] : []),
    ...(stateWord(item, t) ? [[t("schedule.timeline.detail.state"), stateWord(item, t)] as [string, string]] : []),
    ...(places.length > 0 ? [[t("schedule.timeline.detail.places"), <Places places={places} />] as [string, ReactNode]] : []),
    ...(offs.length > 0
      ? [[t("schedule.timeline.detail.off"), offs.map((o) => t("schedule.timeline.off_on", { day: day(o.day), reason: o.reason || t(`schedule.timeline.off.${o.kind}`) })).join("; ")] as [string, string]]
      : []),
  ];
  return (
    <section className={styles.details} aria-label={item.title} data-timeline-details="">
      <h3 className={styles.detailTitle}>{item.title}</h3>
      <DefinitionList>
        {rows.map(([name, value]) => (
          <Definition key={name}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </Definition>
        ))}
      </DefinitionList>
    </section>
  );
}

/** The key: each shape that is drawn, and none that isn't. `marks` are the items whose shape is on the page, `onLanes` those of them that stand
 * on the weeks, where what runs over several days is a bar and a clash has its edge. */
function Legend(props: { marks: Item[]; onLanes: Item[]; offDays: boolean; clashing?: ReadonlySet<string>; colorOf?: (entry: Entry) => string | undefined; nameOf?: (entry: Entry) => string | undefined; slotOf?: (entry: Entry) => { slot: number; name: string } | undefined }) {
  const { t } = useWords();
  const items = props.marks;
  const drawn = new Set(items.map(markOf));
  // A calendar's entries are drawn in its color, so each color in use is named by its calendar; entries with no calendar color stay "Calendar entry".
  const calendars = new Map<string, string>();
  // With several sides the marks are the side's colors, so the key names each side drawn, never a calendar.
  const sides = new Map<number, string>();
  for (const i of items) {
    if (!ofCalendar(i) || markOf(i) !== "entry") continue;
    const side = props.slotOf?.(i.entry);
    if (side) {
      sides.set(side.slot, side.name);
      continue;
    }
    const color = props.colorOf?.(i.entry);
    if (color && !calendars.has(color)) calendars.set(color, props.nameOf?.(i.entry) ?? t("schedule.timeline.legend.entry"));
  }
  // The app's own entries are the app's own calendar, named so in the key as they are in the details; "Calendar entry" is for the rest.
  const has = (test: (i: Item) => boolean) => items.some((i) => markOf(i) === "entry" && test(i));
  const own = has((i) => !!i.entry?.own);
  const plain = has((i) => !i.entry || (!i.entry.own && !props.colorOf?.(i.entry) && !props.slotOf?.(i.entry)));
  const finished = items.some((i) => i.state === "done");
  const arrived = items.some(hasArrived);
  type Key = { shape: string; label: string; of?: string; color?: string; slot?: number };
  const entries: Key[] = [
    ...[...sides].map(([slot, name]) => ({ shape: "entry", label: name, of: t("schedule.timeline.legend.entry_lead"), slot })),
    ...[...calendars].map(([color, name]) => ({ shape: "entry", label: name, of: t("schedule.timeline.legend.entry_lead"), color })),
    ...(own ? [{ shape: "entry", label: t("schedule.pane.calendar_own"), of: t("schedule.timeline.legend.entry_lead") }] : []),
    ...(plain ? [{ shape: "entry", label: t("schedule.timeline.legend.entry") }] : []),
    ...(["todo", "promise", "target", "saved"] as const).filter((m) => drawn.has(m)).map((m) => ({ shape: m, label: t(`schedule.timeline.legend.${m}`) })),
    ...(drawn.has("late") ? [{ shape: "late", label: t("schedule.timeline.legend.overdue") }] : []),
    ...(drawn.has("done") ? [{ shape: "done", label: t(finished && arrived ? "schedule.timeline.legend.done_or_arrived" : arrived ? "today.agenda.delivery.arrived" : "schedule.timeline.legend.done") }] : []),
    ...(props.onLanes.some((i) => i.start !== i.end) ? [{ shape: "bar", label: t("schedule.timeline.legend.bar") }] : []),
    ...(props.onLanes.some((i) => inClash(i, props.clashing)) ? [{ shape: "clash", label: t("schedule.timeline.legend.clash") }] : []),
    ...(props.offDays ? [{ shape: "off", label: t("schedule.timeline.legend.off") }] : []),
  ];
  if (entries.length === 0) return null;
  return (
    <ul className={styles.legend} aria-label={t("schedule.timeline.legend")}>
      {entries.map((k) => (
        <li key={`${k.shape}${k.label}${k.color ?? k.slot ?? ""}`}>
          <span className={styles.key} data-shape={k.shape} data-color={k.color} data-side-slot={k.slot} aria-hidden="true">
            <MarkDrawing mark={k.shape} />
          </span>
          {k.of && <span>{k.of}</span>}
          <span>{k.label}</span>
        </li>
      ))}
    </ul>
  );
}

/** A group of lanes under one side: lanes grouped by the side they are on, in the order the server gave, with no heading
 * when there is only one group. */
function groupsOf(lanes: Lane[]): { side: string | null; lanes: Lane[] }[] {
  const groups: { side: string | null; lanes: Lane[] }[] = [];
  for (const lane of lanes) {
    const last = groups[groups.length - 1];
    if (last && last.side === lane.side) last.lanes.push(lane);
    else groups.push({ side: lane.side ?? null, lanes: [lane] });
  }
  return groups;
}

export function Timeline(props: {
  data: TimelineData;
  /** The lanes the side filter leaves. */
  lanes: Lane[];
  sideName: (side: string) => string | undefined;
  selected: string | null;
  onOpen: (entry: Entry, date: string) => void;
  /** The color of the calendar an entry is on, so a calendar entry has its calendar's color as it has on every other view. */
  colorOf?: (entry: Entry) => string | undefined;
  /** The name of the calendar an entry is on, for the key. */
  nameOf?: (entry: Entry) => string | undefined;
  /** With several sides, the color slot of the side an entry is on: its mark takes the side's color, as on the other views. */
  slotOf?: (entry: Entry) => { slot: number; name: string } | undefined;
  /** Lanes (the dated chart) or List (the items by week): the person's choice. */
  layout?: "lanes" | "list";
  /** Where a project's page is, for a lane with nothing dated. */
  projectHref?: (project: string) => string;
  /** The calendar entries in a clash (`snapshot#start`): each is marked, with the word, where it is drawn. */
  clashing?: ReadonlySet<string>;
  /** The name of a calendar by the id of its source, for the places one payment was read from. */
  calendarName?: (id: string) => string | undefined;
  /** What the person chose (an entry, a clash): shown in the panel beside the lanes while there is one. */
  chosen?: Chosen | null;
  /** Told whether the panel stands beside the lanes; without it what is chosen opens as on the other views. */
  onPanel?: (beside: boolean) => void;
}) {
  const { t, tn } = useWords();
  const { data } = props;
  const frame = useRef<HTMLDivElement>(null);
  const width = useWidth(frame);
  // The fonts a label's day and title are drawn in, read from a label on the page once one is drawn (and again once the page's fonts have
  // loaded), so every label is given the room its words take in them.
  const [fonts, setFonts] = useState<{ date: string; title: string; loaded: boolean } | null>(null);
  const [fontsLoaded, setFontsLoaded] = useState(false);
  useLayoutEffect(() => {
    let live = true;
    void document.fonts?.ready.then(() => live && setFontsLoaded(true));
    return () => {
      live = false;
    };
  }, []);
  useLayoutEffect(() => {
    const label = frame.current?.querySelector<HTMLElement>(`[data-item-key] .${styles.label}`);
    const date = label?.querySelector<HTMLElement>(`.${styles.pointDate}`);
    const title = label?.querySelector<HTMLElement>(`.${styles.pointTitle}`);
    // From the parts, since a page gives no shorthand for a font with features the shorthand cannot say (the day's tabular figures).
    const fontOf = (el: HTMLElement | null | undefined) => {
      if (!el) return "";
      const cs = getComputedStyle(el);
      return cs.fontSize && cs.fontFamily ? `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}` : "";
    };
    const dateFont = fontOf(date);
    const titleFont = fontOf(title);
    if (dateFont && titleFont) setFonts((was) => (was && was.date === dateFont && was.title === titleFont && was.loaded === fontsLoaded ? was : { date: dateFont, title: titleFont, loaded: fontsLoaded }));
    // Read again when the labels may first be drawn: a new width or new lanes.
  }, [fontsLoaded, width, props.lanes]);
  const wide = fitsTimeline(width, data.days) && props.layout !== "list";
  const beside = wide && panelBeside(width, data.days);
  const onPanel = useRef(props.onPanel);
  onPanel.current = props.onPanel;
  const hasPanel = beside && props.lanes.some((l) => l.items.length > 0);
  useLayoutEffect(() => onPanel.current?.(hasPanel), [hasPanel]);
  // The pointer shows an item's details by moving over it, not by arriving: a layout change under a still pointer must not replace what
  // keyboard focus chose. The panel keeps the last item pointed at, so the pointer can go to it and nothing blinks between two items; a
  // card beside its item goes a moment after the pointer leaves both.
  const [active, setActive] = useState<Active | null>(null);
  const leaving = useRef(0);
  const pointAt = (found: Active) => {
    window.clearTimeout(leaving.current);
    setActive((now) => (now?.item === found.item ? now : found));
  };
  const leave = () => {
    window.clearTimeout(leaving.current);
    if (!beside) leaving.current = window.setTimeout(() => setActive(null), LEAVE_MS);
  };
  useEffect(() => () => window.clearTimeout(leaving.current), []);
  // Escape puts a card away without moving the pointer or the cursor.
  const cardShown = wide && !hasPanel && active !== null;
  useEffect(() => {
    if (!cardShown) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented) setActive(null);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [cardShown]);
  // The week open on each busy lane, by the lane's project: one at a time on a lane.
  const [openWeeks, setOpenWeeks] = useState<Record<string, string>>({});
  // A redraw can replace the button that has focus, when the lanes become the list or the list becomes the lanes.
  // The item is remembered and focus moves to the button that took its place, so Enter still opens it. A move to
  // another control is left where the person put it.
  const held = useRef<{ key: string; el: HTMLButtonElement } | null>(null);
  const holdFocus = (key: string, item: Item, lane: Lane, el: HTMLButtonElement) => {
    held.current = { key, el };
    window.clearTimeout(leaving.current);
    setActive({ item, lane });
  };
  const releaseFocus = (event: ReactFocusEvent<HTMLButtonElement>) => {
    if (event.currentTarget.isConnected) held.current = null;
    setActive(null);
  };
  useLayoutEffect(() => {
    const heldNow = held.current;
    if (!heldNow || heldNow.el.isConnected) return;
    const current = document.activeElement;
    if (current instanceof Element && current !== document.body) {
      held.current = null;
      return;
    }
    const root = frame.current;
    if (!root) return;
    const next = [...root.querySelectorAll<HTMLButtonElement>("button[data-item-key]")].find((button) => button.dataset.itemKey === heldNow.key);
    if (!next) return;
    held.current = { key: heldNow.key, el: next };
    next.focus();
  });
  const other = t("schedule.timeline.lane_other");
  const calendarName = props.calendarName ?? (() => undefined);
  // A lane with nothing in the range is named in one line under the chart, so no lane is a full row of nothing.
  const quiet = props.lanes.filter((l) => l.items.length === 0);
  const busy = props.lanes.filter((l) => l.items.length > 0);
  // The room the lanes have: the whole frame, or what the panel beside them leaves.
  const room = width === null ? null : beside ? width - PANEL_W - PANEL_GAP : width;
  const pitch = room === null ? PITCH_MIN * 2 : Math.max(beside ? PITCH_BESIDE : PITCH_MIN, (room - LABEL_W) / data.days);
  const wordsOf = (i: Item): LabelWords | null => {
    if (!fonts) return null;
    const range = i.end !== i.start;
    const date = textWidth(range ? t("schedule.timeline.range_short", monthDays(i.start, i.end)) : shownDay(i, t), fonts.date);
    const title = textWidth(laneWords(i), fonts.title);
    return date === null || title === null ? null : { date, title };
  };
  const packedOf = (lane: Lane) => packLane(lane.items, data.first, data.days, pitch, (i) => `${shownDay(i, t)} ${laneWords(i)}`, labelMaxFor(room), dueDay, wordsOf);
  // A busy lane draws every item while there is room for it (the least busy first); past that its weeks hold counts.
  const weekLanes: Lane[] = [];
  let left = ALONE_ROWS;
  for (const { lane, rows } of busy.map((lane) => ({ lane, rows: packedOf(lane).rows })).sort((a, b) => a.rows - b.rows)) {
    if (rows > GROUP_ROWS && rows > left) weekLanes.push(lane);
    else left -= rows;
  }
  const onLanes = busy.filter((l) => !weekLanes.includes(l)).flatMap((l) => l.items);
  const inOpenWeeks = weekLanes.flatMap((l) => byWeek(l.items, data.first, data.days).find((w) => w.first === openWeeks[l.project ?? ""])?.items ?? []);
  const groups = groupsOf(busy);
  const empty = props.lanes.length === 0 || busy.length === 0;
  // A lane's track is what is left of the frame beside the names; unknown while nothing is measured, so a day gets its least.
  const trackW = pitch * data.days;
  const todayX = data.today >= data.first && data.today <= data.last ? (daysBetween(data.first, data.today) + 0.5) * pitch : null;
  const heading = groups.length > 1 ? "h4" : "h3";
  const Head = heading;

  return (
    <div className={styles.frame} ref={frame} data-timeline="" data-mode={wide ? "wide" : "list"} data-beside={hasPanel ? "" : undefined} style={{ ["--panel" as string]: `${PANEL_W}px`, ["--panel-gap" as string]: `${PANEL_GAP}px` }}>
      <div className={styles.chart}>
      {!empty && wide && (
        <div className={styles.lanes} style={{ ["--label" as string]: `${LABEL_W}px` }} role="group" aria-label={t("schedule.timeline.lanes")}>
          <div className={styles.head} aria-hidden="true" data-axis="">
            <div className={styles.headName} />
            <div className={styles.headTrack} style={{ width: trackW }}>
              {data.days <= 14
                ? Array.from({ length: data.days }, (_, n) => {
                    const d = addDays(data.first, n);
                    return (
                      <span key={d} className={styles.dayCell} style={{ left: n * pitch, width: pitch }} data-today={d === data.today ? "" : undefined}>
                        {weekday(d)} {dayOfMonth(d)}
                      </span>
                    );
                  })
                : weekStarts(data.first, data.days).map((d, n) => (
                    <span key={d} className={styles.weekCell} style={{ left: n * 7 * pitch, width: Math.min(7, data.days - n * 7) * pitch }}>
                      {7 * pitch < YEAR_FROM ? monthDays(d, d).start : monthDay(d)}
                    </span>
                  ))}
              {todayX !== null && (
                <span className={styles.todayLabel} style={{ left: todayX }}>
                  {t("schedule.timeline.today")}
                </span>
              )}
            </div>
          </div>
          <p className="sr">{t("schedule.timeline.today_on", { date: day(data.today) })}</p>
          {groups.map((group) => (
            <section key={group.side ?? ""} className={styles.group} aria-label={group.side && groups.length > 1 ? t("schedule.timeline.side", { side: props.sideName(group.side) ?? "" }) : undefined}>
              {groups.length > 1 && !(group.lanes.length === 1 && group.side && props.sideName(group.side) === (group.lanes[0].name || other)) && (
                <h3 className={styles.side}>{group.side ? (props.sideName(group.side) ?? "") : other}</h3>
              )}
              {group.lanes.map((lane) => {
                const counted = weekLanes.includes(lane);
                const { placed, rows } = counted ? { placed: [], rows: 1 } : packedOf(lane);
                const off = runsOf([...offFor(data.off_days, lane), ...lane.days_off]);
                const own = lane.days_off.map((o) => t("schedule.timeline.off_on", { day: day(o.day), reason: o.reason || t(`schedule.timeline.off.${o.kind}`) }));
                const works = data.off_days.filter((o) => o.kind === "holiday" && (lane.works_on ?? []).includes(o.day)).map((o) => `${o.reason || t("schedule.timeline.off.holiday")}, ${day(o.day)}`);
                const id = `timeline-lane-${lane.project ?? "none"}`;
                return (
                  <div key={lane.project ?? "none"} className={styles.lane} data-lane={lane.project ?? ""} data-depth={lane.depth} data-counted={counted ? "" : undefined}>
                    <Head className={styles.laneName} id={id} style={{ paddingLeft: `calc(var(--space-2) + ${lane.depth} * var(--space-3))` }}>
                      <span className={styles.laneText}>{laneTitle(lane, other, t)}</span>
                    </Head>
                    {own.length > 0 && <p className="sr">{t("schedule.timeline.off_lane", { days: own.join("; ") })}</p>}
                    {works.length > 0 && <p className="sr">{t("schedule.timeline.works_on", { days: works.join("; ") })}</p>}
                    <div className={styles.track} style={{ width: trackW, minHeight: counted ? undefined : rows * ROW + 8 }}>
                      {off.map((r) => (
                        <span
                          key={`${r.kind}-${r.from}`}
                          className={styles.off}
                          data-off={r.kind}
                          aria-hidden="true"
                          title={r.reason || t(`schedule.timeline.off.${r.kind}`)}
                          style={{ left: daysBetween(data.first, r.from) * pitch, width: (daysBetween(r.from, r.to) + 1) * pitch }}
                        />
                      ))}
                      {todayX !== null && <span className={styles.todayLine} style={{ left: todayX }} aria-hidden="true" />}
                      {counted && (
                        <BusyTrack
                          lane={lane}
                          name={laneTitle(lane, other, t)}
                          data={data}
                          pitch={pitch}
                          openWeek={openWeeks[lane.project ?? ""] ?? null}
                          onOpenWeek={(week) => {
                            setActive(null);
                            setOpenWeeks((now) => ({ ...now, [lane.project ?? ""]: week ?? "" }));
                          }}
                          escapeIsTaken={!!props.chosen || !!props.selected}
                          row={(item) => (
                            <ItemRow item={item} lane={lane} short clashing={props.clashing} selected={props.selected} onOpen={props.onOpen} colorOf={props.colorOf} slotOf={props.slotOf} onPoint={pointAt} onLeave={leave} onHold={holdFocus} onRelease={releaseFocus} />
                          )}
                        />
                      )}
                      {!counted && <ul className={styles.items} aria-label={t("schedule.timeline.items", { lane: lane.name || other })}>
                        {placed.map(({ item, x, w, row, point, flip, stub, below, stubAt }) => {
                          const range = !point && item.start !== item.end;
                          const key = itemKey(lane, item);
                          return (
                            <li key={key + item.title} className={styles.slot} style={{ left: x, width: w, top: 2 + row * ROW, height: (below ? 2 * ROW : ROW) - 4 }} onMouseMove={() => pointAt({ item, lane })} onMouseLeave={leave}>
                              <button
                                type="button"
                                className={styles.mark}
                                data-kind={item.kind}
                                data-state={item.state}
                                data-bar={point ? undefined : stub || w > TOUCH ? "" : undefined}
                                data-stub={stub ? "" : undefined}
                                data-flip={flip ? "" : undefined}
                                data-below={below ? "" : undefined}
                                data-entry-key={item.entry ? key : undefined}
                                data-item-key={key}
                                aria-haspopup={item.entry && opensSource(item.entry) ? "dialog" : undefined}
                                data-color={ofCalendar(item) ? props.colorOf?.(item.entry) : undefined}
                                data-side-slot={ofCalendar(item) ? props.slotOf?.(item.entry)?.slot : undefined}
                                data-selected={props.selected === key ? "" : undefined}
                                data-clash={inClash(item, props.clashing) ? "" : undefined}
                                aria-label={inClash(item, props.clashing) ? `${itemName(item, t)} ${t("schedule.clash.head")}.` : itemName(item, t)}
                                onFocus={(event) => holdFocus(key, item, lane, event.currentTarget)}
                                onBlur={(event) => releaseFocus(event)}
                                onClick={() => open(item, props.onOpen)}
                              >
                                {below && <span className={styles.lead} style={{ width: stubAt }} aria-hidden="true" />}
                                <Shape item={item} />
                                {stub !== undefined && <span className={styles.stub} style={{ width: stub }} aria-hidden="true" />}
                                {range && (
                                  <span className={styles.label} data-range-label="">
                                    <span className={styles.pointDate} aria-hidden="true">
                                      {t("schedule.timeline.range_short", monthDays(item.start, item.end))}
                                    </span>
                                    <span className={item.entry?.cancelled ? `${styles.pointTitle} ${styles.struck}` : styles.pointTitle} title={item.title}>{laneWords(item)}</span>
                                  </span>
                                )}
                                {point && (
                                  <span className={styles.label}>
                                    <span className={styles.pointDate} aria-hidden="true">
                                      {shownDay(item, t)}
                                    </span>
                                    <span className={item.entry?.cancelled ? `${styles.pointTitle} ${styles.struck}` : styles.pointTitle} title={item.title}>{laneWords(item)}</span>
                                  </span>
                                )}
                              </button>
                            </li>
                          );
                        })}
                      </ul>}
                    </div>
                  </div>
                );
              })}
            </section>
          ))}
        </div>
      )}
      {!empty && wide && quiet.length > 0 && (
        <p className={styles.quiet} data-quiet="">
          {tn("schedule.timeline.quiet_count", quiet.length)}{" "}
          {quiet.map((l, n) => (
            <span key={l.project ?? `none-${n}`}>
              {n > 0 && ", "}
              {l.project && props.projectHref ? <a href={props.projectHref(l.project)}>{l.name || other}</a> : l.name || other}
            </span>
          ))}
        </p>
      )}
      {!empty && !wide && <WeekList clashing={props.clashing} data={data} lanes={props.lanes} other={other} selected={props.selected} onOpen={props.onOpen} colorOf={props.colorOf} slotOf={props.slotOf} onHold={holdFocus} onRelease={releaseFocus} />}
      {!empty && <Legend clashing={props.clashing} colorOf={props.colorOf} nameOf={props.nameOf} slotOf={props.slotOf} marks={wide ? [...onLanes, ...inOpenWeeks] : props.lanes.flatMap((l) => l.items)} onLanes={wide ? onLanes : []} offDays={wide && (data.off_days.length > 0 || props.lanes.some((l) => l.days_off.length > 0))} />}
      </div>
      {hasPanel && (
        <Panel chosen={props.chosen ?? null}>
          {active ? <Details active={active} off={data.off_days} other={other} calendarName={calendarName} /> : <p className={styles.quiet}>{t("schedule.timeline.hint")}</p>}
        </Panel>
      )}
      {wide && !empty && !hasPanel && <p className="sr">{t("schedule.timeline.hint")}</p>}
      {wide && !empty && !hasPanel && !props.selected && active && (
        <BesideItem frame={frame.current} itemKey={itemKey(active.lane, active.item)} key={itemKey(active.lane, active.item)} onEnter={() => window.clearTimeout(leaving.current)} onLeave={leave}>
          <Details active={active} off={data.off_days} other={other} calendarName={calendarName} />
        </BesideItem>
      )}
    </div>
  );
}

/** The width, in pixels, from which a week's date has room for its year when that isn't this one; the page's own heading says it too. */
const YEAR_FROM = 84;
/** How many things a week's count names, when its column has the width for a name on a line. */
const NAMED = 3;
/** The width, in pixels, from which a week's column holds names on lines of their own; a narrower one names the one that matters most. */
const NAMES_FROM = 120;

/** The track of a lane with more than it has rows for: each week that holds something is a button over its days, with how many and what
 * matters most, and a press opens that week's items under the row, in the lane. Another press or Escape closes them. */
function BusyTrack(props: { lane: Lane; name: string; data: TimelineData; pitch: number; openWeek: string | null; onOpenWeek: (week: string | null) => void; escapeIsTaken: boolean; row: (item: Item) => ReactNode }) {
  const { t, tn } = useWords();
  const { data, lane } = props;
  const buttons = useRef(new Map<string, HTMLButtonElement>());
  const weeks = byWeek(lane.items, data.first, data.days).map((w) => ({
    first: w.first,
    items: weekOrder(w.items, data.today, (i) => ({
      start: i.start,
      end: i.end,
      due: i.state === "overdue" ? dueDay(i) : undefined,
      must: !!i.must,
      over: i.state === "done" || hasArrived(i) || !!i.entry?.cancelled,
      title: i.title,
    })),
  }));
  const named = props.pitch * 7 >= NAMES_FROM ? NAMED : 1;
  const close = (event: ReactKeyboardEvent) => {
    if (event.key !== "Escape" || !props.openWeek || props.escapeIsTaken) return;
    event.preventDefault();
    event.stopPropagation();
    buttons.current.get(props.openWeek)?.focus();
    props.onOpenWeek(null);
  };
  return (
    <div className={styles.counts} role="group" aria-label={t("schedule.timeline.by_week_of", { lane: props.name })} style={{ gridTemplateColumns: `repeat(${weeks.length}, ${7 * props.pitch}px)` }} data-week-counts="" onKeyDown={close}>
      {weeks.map((w, n) => {
        if (w.items.length === 0) return null;
        const open = props.openWeek === w.first;
        const id = `timeline-week-${lane.project ?? "none"}-${w.first}`;
        const first = w.items.slice(0, NAMED).map(laneWords).join(", ");
        return [
          <button
            key={w.first}
            type="button"
            ref={(el) => {
              if (el) buttons.current.set(w.first, el);
              else buttons.current.delete(w.first);
            }}
            className={styles.count}
            style={{ gridColumn: n + 1 }}
            data-week-count={w.first}
            aria-expanded={open}
            aria-controls={open ? id : undefined}
            aria-label={tn("schedule.timeline.week_open", w.items.length, { date: monthDayLong(w.first), names: first })}
            onClick={() => props.onOpenWeek(open ? null : w.first)}
          >
            <span className={styles.countN}>{tn("schedule.timeline.week_things", w.items.length)}</span>
            {w.items.slice(0, named).map((i) => (
              <span key={itemKey(lane, i) + i.title} className={named > 1 ? styles.countName : styles.countOne}>{named > 1 ? laneWords(i) : breakable(laneWords(i))}</span>
            ))}
          </button>,
          open && (
            <section key={`${w.first}-open`} id={id} className={styles.opened} aria-label={t("schedule.timeline.week_of", { date: monthDayLong(w.first) })} data-week-open={w.first}>
              <p className={styles.openedHead}>{t("schedule.timeline.week_of", { date: monthDayLong(w.first) })}</p>
              <ul className={styles.rows} aria-label={t("schedule.timeline.week_list")}>
                {w.items.map((i) => (
                  <li key={itemKey(lane, i) + i.title}>{props.row(i)}</li>
                ))}
              </ul>
            </section>
          ),
        ];
      })}
    </div>
  );
}

/** What the person chose, for the panel: its name, its details and what closes it. */
export interface Chosen {
  title: string;
  detail: ReactNode;
  onClose: () => void;
}

/** The one panel beside the lanes: what the person chose until they close it, else the item pointed at or focused, else how to use it. It
 * stays in view while the page scrolls, with a scroll of its own for what is longer than the window. */
function Panel(props: { chosen: Chosen | null; children: ReactNode }) {
  const { t } = useWords();
  const { chosen } = props;
  return (
    <aside
      className={styles.panel}
      aria-label={chosen ? chosen.title : t("schedule.timeline.details")}
      data-timeline-panel=""
      data-detail-pane={chosen ? "" : undefined}
      onKeyDown={(event) => {
        if (chosen && event.key === "Escape" && !event.defaultPrevented) {
          event.stopPropagation();
          chosen.onClose();
        }
      }}
    >
      {chosen ? (
        <>
          <div className={styles.panelHead}>
            <h2 className={styles.detailTitle}>
              <PaneTitle title={chosen.title} />
            </h2>
            <IconButton icon="close" label={t("action.close")} onPress={chosen.onClose} />
          </div>
          <div className={styles.panelBody}>{chosen.detail}</div>
        </>
      ) : (
        <div className={styles.panelBody}>{props.children}</div>
      )}
    </aside>
  );
}

/** How long a card stays after the pointer has left its item, so the pointer can cross to it. */
const LEAVE_MS = 200;

/** The details as a card beside their item, where the window has no room for the panel: placed as the other views' card is, never over the
 * item itself. */
function BesideItem(props: { frame: HTMLElement | null; itemKey: string; onEnter: () => void; onLeave: () => void; children: ReactNode }) {
  const card = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState<{ left: number; top: number } | null>(null);
  const { frame, itemKey: key } = props;
  useLayoutEffect(() => {
    const item = frame && [...frame.querySelectorAll<HTMLElement>("button[data-item-key]")].find((b) => b.dataset.itemKey === key);
    if (!frame || !item || !card.current) return;
    const whole = frame.getBoundingClientRect();
    const box = item.getBoundingClientRect();
    const header = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--header-h")) || 0;
    const size = { w: card.current.offsetWidth, h: card.current.offsetHeight };
    const area = { left: Math.max(0, whole.left), right: Math.min(whole.right, document.documentElement.clientWidth), top: header, bottom: window.innerHeight };
    const fits = area.right - box.right >= size.w + 12 || box.left - area.left >= size.w + 12;
    // With no room at either side of the item the card goes under it, or over it at the window's foot.
    const placed = fits
      ? placeCard({ thing: box, others: [], area, size, gap: 12, margin: 8 })
      : { left: Math.max(area.left, Math.min(box.left, area.right - size.w)), top: box.bottom + 8 + size.h <= area.bottom ? box.bottom + 8 : box.top - 8 - size.h };
    setAt({ left: placed.left - whole.left, top: placed.top - whole.top });
  }, [frame, key]);
  return (
    <div ref={card} className={styles.card} data-timeline-card="" style={at ? { left: at.left, top: at.top } : { visibility: "hidden", left: 0, top: 0 }} onMouseEnter={props.onEnter} onMouseLeave={props.onLeave}>
      {props.children}
    </div>
  );
}

/** The same items as a list by week, for a window too narrow for the weeks: a heading for each week that has something, then a
 * row for each item with its shape, its day and its lane. */
function WeekList(props: RowMarks & { data: TimelineData; lanes: Lane[]; other: string; onHold: Hold; onRelease: (event: ReactFocusEvent<HTMLButtonElement>) => void }) {
  const { t } = useWords();
  const { data, lanes, other, ...row } = props;
  const all = lanes.flatMap((lane) => lane.items.map((item) => ({ item, lane })));
  all.sort((a, b) => dueDay(a.item).localeCompare(dueDay(b.item)) || a.item.title.localeCompare(b.item.title));
  const weeks = weekStarts(data.first, data.days)
    .map((first) => ({ first, rows: all.filter((r) => r.item.start >= first && r.item.start < addDays(first, 7)) }))
    .filter((w) => w.rows.length > 0);
  return (
    <div className={styles.weeks} data-week-list="">
      {weeks.map((w) => (
        <section key={w.first} aria-label={t("schedule.timeline.week_of", { date: monthDayLong(w.first) })} className={styles.week}>
          <h3 className={styles.weekHead}>{t("schedule.timeline.week_of", { date: monthDayLong(w.first) })}</h3>
          <ul className={styles.rows} aria-label={t("schedule.timeline.week_list")}>
            {w.rows.map(({ item, lane }) => (
              <li key={itemKey(lane, item) + item.title}>
                <ItemRow item={item} lane={lane} laneName={laneTitle(lane, other, t)} {...row} />
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

type Hold = (key: string, item: Item, lane: Lane, el: HTMLButtonElement) => void;
/** What every row needs of the page: what is chosen, what a press opens, and the color of the calendar or side an entry is on. */
interface RowMarks {
  clashing?: ReadonlySet<string>;
  selected: string | null;
  onOpen: (entry: Entry, date: string) => void;
  colorOf?: (entry: Entry) => string | undefined;
  slotOf?: (entry: Entry) => { slot: number; name: string } | undefined;
}

/** One item as a row of a list: its shape, its title, the day, and its lane where `laneName` gives one. `short` shows a saved day in a few
 * words; its name for a screen reader is then its whole sentence, as a mark's on a lane is. */
function ItemRow(props: RowMarks & { item: Item; lane: Lane; laneName?: string; short?: boolean; onPoint?: (found: Active) => void; onLeave?: () => void; onHold: Hold; onRelease: (event: ReactFocusEvent<HTMLButtonElement>) => void }) {
  const { t } = useWords();
  const { item, lane } = props;
  const key = itemKey(lane, item);
  const clash = inClash(item, props.clashing);
  return (
    <button
      type="button"
      className={styles.row}
      data-kind={item.kind}
      data-state={item.state}
      data-side-slot={ofCalendar(item) ? props.slotOf?.(item.entry)?.slot : undefined}
      data-color={ofCalendar(item) ? props.colorOf?.(item.entry) : undefined}
      data-entry-key={item.entry ? key : undefined}
      data-item-key={key}
      aria-haspopup={item.entry && opensSource(item.entry) ? "dialog" : undefined}
      aria-label={props.short ? (clash ? `${itemName(item, t)} ${t("schedule.clash.head")}.` : itemName(item, t)) : undefined}
      data-selected={props.selected === key ? "" : undefined}
      onFocus={(event) => props.onHold(key, item, lane, event.currentTarget)}
      onBlur={props.onRelease}
      onMouseMove={() => props.onPoint?.({ item, lane })}
      onMouseLeave={props.onLeave}
      onClick={() => open(item, props.onOpen)}
    >
      <Shape item={item} />
      <span className="sr">{kindWord(item, t)}: </span>
      <span className={item.entry?.cancelled ? `${styles.rowTitle} ${styles.struck}` : styles.rowTitle}>{props.short ? laneWords(item) : item.title}</span>
      {clash && (
        <span className={styles.rowClash} data-clash-mark="">
          <Icon name="alert" size={14} />
          {t("schedule.clash.head")}
        </span>
      )}
      <span className={styles.rowDay}>{shownDay(item, t, true)}</span>
      {props.laneName && <span className={styles.rowLane}>{props.laneName}</span>}
      {stateWord(item, t) && <span className="sr">. {stateWord(item, t)}</span>}
    </button>
  );
}
