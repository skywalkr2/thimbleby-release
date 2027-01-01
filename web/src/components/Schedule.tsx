// The calendar page (design 7.7): Day, Week and Month views of everything the app knows is on a day (the person's
// calendars, the app's own entries, deliveries, to-dos with a day, target days and saved days), each entry a button that opens its details beside the calendar,
// and the Timeline, where each piece of work stands over the coming weeks (ScheduleTimeline). The arrows and the Today button
// move by the view's unit (a range, in the Timeline), the keys 1 to 4 pick the view (which is remembered on this
// browser), the "Showing" menu narrows the entries by side and calendar, the week's "Show weekends" switch is remembered too, and Escape closes the details and returns the cursor to the entry (the keys are listed in the shortcuts menu). The week
// falls back to Day in a space too narrow for its columns. Read and open only: nothing here changes a calendar.
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState, type TouchEvent } from "react";
import { ApiError, api, type S } from "../lib/api";
import { calendarNames, withoutAddress, clashesOf, clashPhrase, minutesOf, moveBy, rangeOf, rememberView, rememberWeekends, SHORT, startOfWeek, storedView, storedWeekends, VIEWS, weekdayIndex, type CalendarView } from "../lib/calendar";
import { RANGE_DAYS, RANGES, rememberRange, storedRange, type TimelineRange } from "../lib/timeline";
import { addDays, fullDay, shortDay, shortRange, todayOn, monthDayLong, monthYear, weekday, weekdayLong } from "../lib/dates";
import { typing } from "../lib/keys";
import { recordView, viewHref } from "../lib/views";
import { useIsNarrow, useWidth } from "../lib/media";
import { signInNeed } from "../lib/connections";
import { listOf } from "../lib/briefing-words";
import { onAnySide, onSide, useSideFilter } from "../lib/sides";
import { useWords } from "../lib/wording";
import { Button, MenuTriggerButton } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { MenuButton } from "../ui/MenuButton";
import { sideSlot } from "../ui/MarkDot";
import { IconButton } from "../ui/IconButton";
import { FilterSheet } from "../ui/FilterSheet";
import { ListDetail } from "../ui/ListDetail";
import { LoadFailed } from "../ui/LoadFailed";
import { useLoadFailure } from "../lib/load-failure";
import { SegmentedControl } from "../ui/SegmentedControl";
import { ViewTabs } from "../ui/ViewTabs";
import { Skeleton } from "../ui/Skeleton";
import { ScheduleSkeleton } from "./ScheduleSkeleton";
import { restoreFocus } from "./ModalPanel";
import { useNow } from "./RailSources";
import { AddMeeting, MeetingDrawer } from "./ScheduleCard";
import { NewEvent } from "./NewEvent";
import { ScheduleMenu } from "./ScheduleMenu";
import { EntryButton, entryKey, entryTitle, heldWords, ofNoCalendar, opensSource, type Calendars, type Entry } from "./ScheduleEntry";
import { choicesOf, kindChoice, kindChoices, kindsOf, ScheduleLegend, useHiddenCalendars } from "./ScheduleLegend";
import { ScheduleShowing } from "./ScheduleShowing";
import { EntryDetails } from "./ScheduleEntryPane";
import { clashCards, onAtOnce, overlapWhy, overlapWhyWords, TimeGrid, type DayEntries } from "./ScheduleGrid";
import { DayColumns } from "./ScheduleColumns";
import { ScheduleList } from "./ScheduleList";
import { GroupDetails } from "./ScheduleGroupPane";
import { ScheduleClash } from "./ScheduleClashPane";
import { groupKey, type GroupRef } from "./ScheduleGroupCard";
import { ScheduleStale } from "./ScheduleStale";
import { WeekAhead } from "./WeekAhead";
import { ScheduleSides, type KeySide } from "./ScheduleSides";
import { MonthGrid } from "./ScheduleMonth";
import { NeedsADateLink } from "./NeedsADate";
import { Timeline, type Lane } from "./ScheduleTimeline";
import { SourceDialog } from "../ui/SourceReader";
import styles from "./Schedule.module.css";

import { PageHeader } from "../ui/PageHeader";
/** How far, in pixels, a touch must travel sideways to count as a swipe. */
const SWIPE_MIN = 60;
/** The room, in pixels, the week's columns need: an hour column and about 96px for each of the working days; in less the
 * calendar shows Day. With the weekends shown it needs the room of seven days (`WEEKENDS_MIN`); in less they are left out. */
const WEEK_MIN = 544;
const WEEKENDS_MIN = 736;
/** The id the app's own calendar has among the calendars the legend lists (an entry's `data-source` says the same). */
const OWN_CALENDAR = "own";

type Page = S["ScheduleView"];
/** What the server says about the person's week and hours, kept from the last answer so the next request can be made at once. */
const FIRST_MEANS: Pick<Page, "week_starts_on" | "work_days" | "event_minutes"> = { week_starts_on: 0, work_days: [0, 1, 2, 3, 4], event_minutes: 60 };
/** The keys that pick a view, in the order of the view switch. */
const VIEW_KEYS: Record<string, CalendarView> = { "1": "day", "2": "week", "3": "month", "4": "timeline" };

/** The clash among a day's timed entries that holds these entries (its overlap or its shortfall, for the panel's words). */
function clashGroupOf(day: DayEntries | undefined, items: Entry[]): { overlap: number; travel: number; short: number } {
  const spans = (day?.timed ?? []).map((e) => ({ item: e, start: minutesOf(e.begins) ?? 0, end: Math.max(minutesOf(e.ends) ?? (minutesOf(e.begins) ?? 0) + SHORT, (minutesOf(e.begins) ?? 0) + 1) }));
  const found = day ? clashCards(day, spans).find((g) => items.every((e) => g.items.includes(e))) : undefined;
  return found ?? { overlap: 0, travel: 0, short: 0 };
}

/** The group of the Timeline's clashes an entry is in, if it is in one. */
function timelineGroupOf(pairs: readonly S["ScheduleClashView"][], entry: Entry): string | null {
  const id = `${entry.snapshot}#${entry.start}`;
  return pairs.find((c) => `${c.first.snapshot}#${c.first.start}` === id || `${c.second.snapshot}#${c.second.start}` === id)?.group ?? null;
}

/** What a Timeline clash's pairs say for the panel's words: the longest overlap, or the travel time and how far short the gap is. */
function timelineGroupFacts(pairs: readonly S["ScheduleClashView"][], group: string): { overlap: number; travel: number; short: number } {
  const mine = pairs.filter((c) => c.group === group);
  const overlap = Math.max(0, ...mine.filter((c) => c.kind === "overlap").map((c) => c.minutes));
  const travel = mine.filter((c) => c.kind === "travel");
  return { overlap, travel: overlap > 0 ? 0 : Math.max(0, ...travel.map((c) => c.travel_minutes)), short: overlap > 0 ? 0 : Math.max(0, ...travel.map((c) => c.minutes)) };
}

function findEntry(entries: DayEntries[], rest: Entry[], key: string): { entry: Entry; date: string | null } | null {
  for (const d of entries) {
    for (const entry of [...d.all_day, ...d.timed]) if (entryKey(entry, d.date) === key) return { entry, date: d.date };
  }
  const entry = rest.find((e) => entryKey(e, null) === key);
  return entry ? { entry, date: null } : null;
}

export function Schedule() {
  const { t, tn } = useWords();
  const filter = useSideFilter();
  const [pick, setPick] = useState<CalendarView>(storedView);
  // The Timeline's range: the person's last pick on this browser, else what the workspace's setting says (read with the answer).
  const [rangePick, setRangePick] = useState<TimelineRange | null>(storedRange);
  // Whether the week shows the weekend: the person's last choice on this browser, none when they never chose.
  const [weekendsPick, setWeekendsPick] = useState<boolean | null>(storedWeekends);
  // The day being looked at; none means today, wherever the server says today is.
  const [anchor, setAnchor] = useState<string | null>(null);
  const [means, setMeans] = useState<Pick<Page, "week_starts_on" | "work_days" | "event_minutes"> & { today: string | null }>({ ...FIRST_MEANS, today: null });
  const region = useRef<HTMLDivElement>(null);
  const width = useWidth(region);
  const phone = useIsNarrow();
  const now = useNow();

  // The week needs room for its columns; without it the calendar shows Day. A width not yet known counts as enough.
  const room = width ?? Number.POSITIVE_INFINITY;
  const fits = (v: CalendarView) => (phone && v === "week" ? true : v === "week" ? room >= WEEK_MIN : true);
  const view: CalendarView = fits(pick) ? pick : "day";
  // The weekend is drawn when the person asked for it and there is room for seven days (on a phone the week is a list by day, which has room).
  const roomForWeekend = phone || room >= WEEKENDS_MIN;
  const weekends = weekendsPick === true && !roomForWeekend ? false : weekendsPick;
  const asList = phone && view === "week";

  const today = means.today ?? todayOn(now);
  const date = anchor ?? today;
  const range = useMemo(() => rangeOf(view, date, means.week_starts_on, means.work_days, today, weekends), [view, date, means.week_starts_on, means.work_days, today, weekends]);
  const isTimeline = view === "timeline";
  const page = useQuery({ queryKey: ["today", "schedule", range.first, range.days], queryFn: () => api.schedule(range.first, range.days), placeholderData: keepPreviousData, enabled: !isTimeline });
  // The Timeline starts on the first day of the week of the day being looked at, or of this week when none is.
  const timelineFrom = anchor === null ? null : startOfWeek(anchor, means.week_starts_on);
  const timeline = useQuery({ queryKey: ["today", "schedule", "timeline", timelineFrom, rangePick], queryFn: () => api.scheduleTimeline(timelineFrom, rangePick), placeholderData: keepPreviousData, enabled: isTimeline });
  const needs = useQuery({ queryKey: ["open-items"], queryFn: api.openItems, enabled: isTimeline });
  // Lanes (the dated chart) or List (the same items by week): the person's choice, remembered on this browser; a long list never changes shape on its own.
  const [layout, setLayout] = useState<"lanes" | "list">(() => {
    try {
      return window.localStorage.getItem("cockpit:schedule:timeline-layout") === "list" ? "list" : "lanes";
    } catch {
      return "lanes";
    }
  });
  const chooseLayout = (next: "lanes" | "list") => {
    setLayout(next);
    try {
      window.localStorage.setItem("cockpit:schedule:timeline-layout", next);
    } catch {
      // Storage can be blocked; the choice then lasts until the page is closed.
    }
  };
  const rangeName: TimelineRange = rangePick ?? timeline.data?.default_range ?? "ten_weeks";
  const tl = timeline.data;
  const watch = useQuery({ queryKey: ["watch"], queryFn: api.watchSources });
  const data = page.data;
  useEffect(() => {
    const known = data ?? tl;
    if (known) setMeans((m) => (m.today === known.today && m.week_starts_on === known.week_starts_on && m.work_days.join() === known.work_days.join() ? m : { ...m, today: known.today, week_starts_on: known.week_starts_on, work_days: known.work_days }));
    if (data) setMeans((m) => (m.event_minutes === data.event_minutes ? m : { ...m, event_minutes: data.event_minutes }));
  }, [data, tl]);

  // Whether the app's own calendar holds an entry in what is drawn, so it is listed among the calendars.
  const hasOwn = (data?.days ?? []).some((d) => [...d.all_day, ...d.timed].some((e) => e.own)) || (tl?.lanes ?? []).some((l) => l.items.some((i) => i.entry?.own));
  // The sides' names, as one string so the calendars' names are worked out again only when a side is renamed or added.
  const sideNames = filter.options.map((o) => `${o.id}\u0000${o.name}`).join("\u0001");
  const calendars: Calendars = useMemo(() => {
    const found = watch.data ?? [];
    // A calendar is named by its side or its own label, never by its account's address.
    const calendarLike = found.filter((s) => (s.reads ?? []).includes("calendar"));
    const short = calendarNames(calendarLike, (side) => filter.options.find((o) => o.id === side)?.name, { numbered: (name, n) => t("schedule.calendar.numbered", { name, n }), fallback: t("schedule.calendar.fallback") });
    const names = new Map(found.map((s) => [s.id, short.get(s.id) ?? (withoutAddress(s.label, s.account) || t("schedule.calendar.fallback"))]));
    // Each calendar has a color: the one the person picked, else one the app gave it, so two calendars are told apart.
    const services = new Map(found.flatMap((s) => (s.connector_label ? [[s.id, s.connector_label] as const] : [])));
    const colors = new Map(found.flatMap((s) => (s.shown_color || s.color ? [[s.id, (s.shown_color ?? s.color) as string] as const] : [])));
    const list = found.filter((s) => s.enabled && (s.reads ?? []).includes("calendar")).map((s) => ({ id: s.id, name: names.get(s.id) ?? s.label, color: filter.offered ? null : (s.shown_color ?? s.color ?? null) }));
    // The same test the banner above the calendar uses, so a calendar the banner names has its entries marked.
    const stale = new Set(found.filter((s) => signInNeed(s) !== null).map((s) => s.id));
    // When each calendar was last read, so an entry that may be out of date says how old it is.
    const readAt = new Map(found.flatMap((s) => (s.read_at ? [[s.id, s.read_at] as const] : [])));
    // The app's own calendar is one of the calendars while it holds an entry: it is listed, and its entries can be hidden like any other's.
    const withOwn = hasOwn ? [...list, { id: OWN_CALENDAR, name: t("schedule.pane.calendar_own"), color: null }] : list;
    const order = filter.options.map((o) => o.id);
    const side = (id: string | null | undefined) => {
      const at = id && filter.offered ? order.indexOf(id) : -1;
      return at < 0 ? null : { slot: sideSlot(at), name: filter.options[at].name };
    };
    return { name: (id) => names.get(id), color: (id) => colors.get(id), service: (id) => services.get(id), stale: (id) => stale.has(id), readAt: (id) => readAt.get(id), list: withOwn, side, bySide: filter.offered };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [watch.data, sideNames, hasOwn, filter.offered]);
  // The calendars and kinds the person hid: an entry shows unless every calendar that holds it, or a kind it is, is hidden.
  const [hidden, toggleCalendar] = useHiddenCalendars();
  const visible = (e: Entry) =>
    (ofNoCalendar(e) ? !kindsOf(e).some((kind) => hidden.has(kind)) : e.own ? !hidden.has(OWN_CALENDAR) : [e.source, ...(e.also_in ?? [])].some((id) => !hidden.has(id))) ||
    // A payment told in several places shows while any of them does.
    (e.also ?? []).some((p) => !hidden.has(p.kind === "fact" ? kindChoice("saved") : p.kind === "own" ? OWN_CALENDAR : p.source));

  // An entry of a calendar that serves several sides shows under each of them and under no other; any other entry under its own side.
  const shownUnder = (e: Entry) => (e.sides && e.sides.length > 0 ? onAnySide(e.sides, filter.picked, e.views) : filter.shows(e.side, e.views, e.in_project));
  // What each shown day holds under the side filter: an entry on no side shows under every choice.
  const days: DayEntries[] = useMemo(() => {
    const byDate = new Map((data?.days ?? []).map((d) => [d.date, d]));
    return range.shown.map((d) => {
      const found = byDate.get(d);
      return {
        date: d,
        all_day: (found?.all_day ?? []).filter((e) => shownUnder(e) && visible(e)),
        timed: (found?.timed ?? []).filter((e) => shownUnder(e) && visible(e)),
        clashes: (data?.clashes ?? []).filter((c) => c.day === d),
        left_out: (data?.left_out ?? []).filter((c) => c.day === d),
      };
    });
    // shownUnder and visible are rebuilt every render from filter.picked and hidden, which the memo is keyed on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, range, filter.picked, hidden]);
  // What the days a week leaves out hold, under the same filters: how many entries, and the first day that has one.
  const leftOut = useMemo(() => {
    const rows = view === "week" ? (data?.days ?? []).filter((d) => d.date >= range.first && d.date < addDays(range.first, 7) && !range.shown.includes(d.date)) : [];
    const held = rows.map((d) => ({ date: d.date, entries: [...d.all_day, ...d.timed].filter((e) => shownUnder(e) && visible(e)) })).filter((d) => d.entries.length > 0);
    // An entry over both days is one entry.
    const count = new Set(held.flatMap((d) => d.entries.map((e) => [e.kind, e.snapshot, e.action ?? "", e.begins ?? e.start].join("|")))).size;
    return { count, first: held[0]?.date ?? null };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, range, view, filter.picked, hidden]);
  // The days nobody works.
  const off = useMemo(() => new Map((data?.off_days ?? []).map((o) => [o.day, o.reason])), [data]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const onItsWay = useMemo(() => (data?.on_its_way ?? []).filter((e) => shownUnder(e)), [data, filter.picked]);

  // What the Timeline holds under the same filters: each item shows or not by what its entry says, as on the other views, and a lane with
  // nothing left on it goes.
  const lanes: Lane[] = useMemo(
    () =>
      (tl?.lanes ?? []).flatMap((l) => {
        // A lane with nothing in the range is named under the chart, on its own side; one the filters emptied is not said to hold nothing.
        if (l.items.length === 0) return onSide(l.side, filter.picked, l.views, l.in_project) ? [l] : [];
        const items = l.items.filter((i) => (i.entry ? shownUnder(i.entry) && visible(i.entry) : onSide(l.side, filter.picked, l.views, l.in_project)));
        return items.length > 0 ? [{ ...l, items }] : [];
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [tl, filter.picked, hidden],
  );
  // The kinds of thing in view that are in no calendar, which Showing offers beside the calendars: what the side filter leaves, hidden or not.
  const inView = isTimeline ? (tl?.lanes ?? []).flatMap((l) => l.items.flatMap((i) => i.entry ?? [])) : (data?.days ?? []).flatMap((d) => [...d.all_day, ...d.timed]);
  const kinds = kindChoices(inView.filter(shownUnder), t);
  const timelineEntries = useMemo(() => new Map(lanes.flatMap((l) => l.items.flatMap((i) => (i.entry ? [[entryKey(i.entry, i.start), { entry: i.entry, date: i.start }] as const] : [])))), [lanes]);

  // An entry being added where the person pressed an empty place on a day (or from an empty day's own "Add").
  const [adding, setAdding] = useState<{ day: string; time?: string } | null>(null);
  // The entry whose details are open.
  const [picked, setPicked] = useState<string | null>(null);
  const found = picked ? (isTimeline ? (timelineEntries.get(picked) ?? null) : findEntry(days, onItsWay, picked)) : null;
  const pickedRef = useRef(picked);
  pickedRef.current = picked;
  useEffect(() => {
    if (picked && (isTimeline ? tl : data) && !found) setPicked(null);
  }, [picked, data, tl, isTimeline, found]);
  // A group of meetings (a clash) opened from its "+N more": the pane lists every meeting, and each opens its own details in the same pane.
  const [grouped, setGrouped] = useState<GroupRef | null>(null);
  // Whether the Timeline has its panel beside the lanes, where what is chosen shows instead of in a card of its own.
  const [panel, setPanel] = useState(false);
  const groupedRef = useRef(grouped);
  groupedRef.current = grouped;
  const groupItems = grouped ? grouped.keys.flatMap((k) => (isTimeline ? (timelineEntries.get(k) ?? []) : (findEntry(days, [], k) ?? []))) : [];
  useEffect(() => {
    if (grouped && data && !page.isPlaceholderData && groupItems.length === 0) setGrouped(null);
  }, [grouped, data, groupItems.length, page.isPlaceholderData]);
  // The saved input a saved day was read from, open in a dialog, with the key of what was pressed (the cursor goes back to it).
  const [reading, setReading] = useState<{ entry: Entry; key: string } | null>(null);
  const open = (entry: Entry, on: string | null) => (opensSource(entry) ? setReading({ entry, key: entryKey(entry, on) }) : setPicked(entryKey(entry, on)));
  // The Timeline's clashes: a run of pairs that share an entry is one clash, opened as the same panel from its line or an entry's own line.
  const timelineById = useMemo(() => new Map(lanes.flatMap((l) => l.items.flatMap((i) => (i.entry ? [[`${i.entry.snapshot}#${i.entry.start}`, { entry: i.entry, date: i.start }] as const] : [])))), [lanes]);
  const timelineClashRef = (group: string): GroupRef | null => {
    const pairs = (tl?.clashes ?? []).filter((c) => c.group === group);
    const ends = pairs.flatMap((c) => [timelineById.get(`${c.first.snapshot}#${c.first.start}`), timelineById.get(`${c.second.snapshot}#${c.second.start}`)]);
    const found = [...new Map(ends.flatMap((x) => (x ? [[entryKey(x.entry, x.date), x] as const] : []))).values()];
    if (pairs.length === 0 || found.length < 2) return null;
    return { date: pairs[0].day, time: "", start: `tl:${group}`, keys: found.map((x) => entryKey(x.entry, x.date)), clash: true };
  };
  // The line an open entry's details give when other entries are on at the same time and are no clash: which, and why not.
  const overlapLine = (entry: Entry, day: DayEntries | undefined): string => {
    if (!day || entry.slot !== "timed") return "";
    const id = (e: { snapshot: string; start: string }) => `${e.snapshot}#${e.start}`;
    const clashing = new Set(day.clashes.flatMap((c) => (id(c.first) === id(entry) ? [id(c.second)] : id(c.second) === id(entry) ? [id(c.first)] : [])));
    const others = day.timed.filter((e) => id(e) !== id(entry) && !clashing.has(id(e)) && onAtOnce(entry, e));
    if (others.length === 0) return "";
    const why = others.flatMap((o) => overlapWhy([entry, o], day)).filter((w, n, all) => all.indexOf(w) === n);
    return [t("schedule.overlap.pane", { names: others.map((o) => o.title).join(", ") }), overlapWhyWords(why, t)].filter(Boolean).join(". ");
  };
  // A day's first clash, as the pane opens it (the Month's mark and a list's heading open it).
  const clashRefOf = (date: string, among?: Entry[]): GroupRef | null => {
    const day = days.find((d) => d.date === date);
    if (!day) return null;
    const cards = clashCards(day, day.timed.map((e) => ({ item: e, start: minutesOf(e.begins) ?? 0, end: Math.max(minutesOf(e.ends) ?? (minutesOf(e.begins) ?? 0) + SHORT, (minutesOf(e.begins) ?? 0) + 1) })));
    const card = among ? cards.find((c) => among.every((e) => c.items.includes(e))) : cards[0];
    return card ? { date, time: "", start: String(card.start), keys: card.items.map((e) => entryKey(e, date)), clash: true } : null;
  };
  const openGroup = (group: GroupRef) => {
    setPicked(null);
    setGrouped(group);
  };
  // Back from one meeting's details to the group's list: the cursor goes to the meeting it came from.
  const backToGroup = () => {
    const key = pickedRef.current;
    setPicked(null);
    if (key) restoreFocus(() => Array.from(document.querySelectorAll<HTMLElement>("[data-group-pane] [data-entry-key]")).find((el) => el.getAttribute("data-entry-key") === key));
  };
  const close = () => {
    const key = pickedRef.current;
    const group = groupedRef.current;
    if (!key && !group) return;
    setPicked(null);
    setGrouped(null);
    // Focus goes back to what opened the pane: the entry, or the "+N more" of its group.
    if (key) restoreFocus(() => Array.from(document.querySelectorAll<HTMLElement>("[data-entry-key]")).find((el) => el.getAttribute("data-entry-key") === key));
    else if (group) restoreFocus(() => document.querySelector<HTMLElement>(`[${group.clash ? "data-clash-open" : "data-group-more"}="${groupKey(group.date, group.start)}"]`));
  };

  const go = (n: number) => {
    // The Timeline moves by the range it shows, from its own first day.
    const next = isTimeline ? addDays(tl?.first ?? startOfWeek(date, means.week_starts_on), n * RANGE_DAYS[tl?.range ?? rangeName]) : moveBy(view, date, n);
    setAnchor(next === today ? null : next);
  };
  const choose = (next: CalendarView) => {
    setPick(next);
    rememberView(next);
  };
  const chooseRange = (next: TimelineRange) => {
    setRangePick(next);
    rememberRange(next);
  };
  const openDay = (on: string) => {
    setAnchor(on === today ? null : on);
    choose("day");
  };
  // Keys are read from refs so one listener serves every render.
  const viewRef = useRef(view);
  viewRef.current = view;
  const keys = useRef({ go, choose, close, fits });
  keys.current = { go, choose, close, fits };
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey || typing(event.target)) return;
      if (document.querySelector("[data-modal-open]")) return;
      if (event.key === "Escape") {
        if (pickedRef.current || groupedRef.current) {
          event.preventDefault();
          keys.current.close();
        }
        return;
      }
      const arrow = event.key === "ArrowLeft" || event.key === "ArrowRight";
      const picks = VIEW_KEYS[event.key];
      if (!arrow && !picks) return;
      if (picks) {
        event.preventDefault();
        if (keys.current.fits(picks)) keys.current.choose(picks);
        return;
      }
      // The arrows only with the cursor on the screen's own content or on no control at all: a menu or a group of options
      // keeps its arrows.
      const target = event.target instanceof Node ? event.target : null;
      if (target !== document.body && !(region.current && target && region.current.contains(target))) return;
      event.preventDefault();
      // Shift moves a week in Day view; the other views already move by that much or more.
      keys.current.go((event.key === "ArrowRight" ? 1 : -1) * (event.shiftKey && viewRef.current === "day" ? 7 : 1));
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  // On the phone layout a sideways swipe moves by the view's unit, as the arrows do (they stay, so nobody is left without a way
  // to move). A swipe is mostly sideways and long enough; one that is mostly up or down is the page scrolling and moves nothing.
  const touch = useRef<{ x: number; y: number } | null>(null);
  const swipeStart = (event: TouchEvent) => {
    const [first] = Array.from(event.touches);
    touch.current = event.touches.length === 1 && first && document.documentElement.hasAttribute("data-narrow") && !typing(event.target) ? { x: first.clientX, y: first.clientY } : null;
  };
  const swipeEnd = (event: TouchEvent) => {
    const from = touch.current;
    touch.current = null;
    const [end] = Array.from(event.changedTouches);
    if (!from || !end) return;
    const across = end.clientX - from.x;
    const down = end.clientY - from.y;
    if (Math.abs(across) < SWIPE_MIN || Math.abs(across) < Math.abs(down) * 1.5) return;
    keys.current.go(across < 0 ? 1 : -1);
  };

  const unit = view === "month" ? "month" : view === "day" ? "day" : isTimeline ? "timeline" : "week";
  // The clashes the days shown hold, each with the day it is on and how many meetings are in it.
  const found_clashes = days.flatMap((d) => clashCards(d, d.timed.map((e) => ({ item: e, start: minutesOf(e.begins) ?? 0, end: Math.max(minutesOf(e.ends) ?? (minutesOf(e.begins) ?? 0) + SHORT, (minutesOf(e.begins) ?? 0) + 1) }))).map((g) => ({ date: d.date, meetings: g.items.length, overlap: g.overlap > 0 })));
  const clashes = found_clashes.map((c) => c.date);
  // The line that names the clashes jumps to the first one on the grid (or its mark in a month).
  const toClash = () => region.current?.querySelector<HTMLElement>("[data-clash],[data-clash-mark]")?.scrollIntoView?.({ block: "nearest" });
  // The week's "so what" in one line: the clashes and what the days hold, each kind by its name (the days of the month, in a month).
  const inRange = days.filter((d) => view !== "month" || d.date.slice(0, 7) === date.slice(0, 7));
  const held = heldWords(inRange, tn);
  // Nothing at all is listed in the days shown: a parcel on its way, a called-off meeting or a finished to-do is something.
  const bare = inRange.every((d) => d.all_day.length === 0 && d.timed.length === 0);
  // The Timeline's line is how many items it shows, so the title block is as tall on it as on the other views.
  const timelineCount = lanes.reduce((n, l) => n + l.items.length, 0);
  // The kinds it counts, each named in the line under the title ("entries, to-dos and saved days"); for one thing, what that one is.
  const named = (["entry", "todo", "promise", "target", "fact"] as const).filter((kind) => lanes.some((l) => l.items.some((i) => i.kind === kind)));
  const kindsNamed = listOf(named.map((kind) => t(`schedule.timeline.${timelineCount === 1 ? "one" : "many"}.${kind}`)));
  // The Timeline counts clashes the way every screen does: a run of pairs that share a meeting is one clash.
  const timelineClashes = clashesOf(tl?.clashes ?? []);
  const timelineMeetings = new Set(
    (tl?.clashes ?? []).flatMap((c) => [`${c.group}|${c.first.snapshot}#${c.first.start}`, `${c.group}|${c.second.snapshot}#${c.second.start}`]),
  ).size;
  // Nothing drawn, no clash named: a clash is a thing on the page, so a Timeline that holds nothing says nothing of one.
  const subtitle = isTimeline ? (timelineCount > 0 ? (
      <>
        {timelineClashes.length > 0 && (
          <span data-timeline-clashes="" title={t(timelineClashes.length === 1 ? "schedule.clash.sub.one" : "schedule.clash.sub.other", { day: monthDayLong(timelineClashes[0].day) })}>
            {clashPhrase(tn, timelineClashes.length, timelineMeetings, (tl?.clashes ?? []).some((c) => c.kind === "overlap"), weekday(timelineClashes[0].day))}
            {(() => {
              const ref = timelineClashRef(timelineClashes[0].group);
              return ref ? (
                <>
                  {" "}
                  <button type="button" className="link-button" data-clash-jump="" data-clash-open={groupKey(ref.date, ref.start)} onClick={() => openGroup(ref)}>
                    {t(timelineClashes.length === 1 ? "schedule.clash.show_it" : "schedule.clash.show_first")}
                  </button>
                </>
              ) : null;
            })()}
          </span>
        )}
        {timelineClashes.length > 0 && timelineCount > 0 && " · "}
        {timelineCount > 0 && <span data-timeline-count="">{tn("schedule.timeline.count", timelineCount, { span: t(`schedule.timeline.span.${tl?.range ?? rangeName}`), kinds: kindsNamed })}</span>}
      </>
    ) : undefined) : clashes.length === 0 && held.length === 0 ? (!page.isSuccess || page.isPlaceholderData || !bare ? undefined : (
      <span className={styles.summary} data-summary=""><span className={styles.summaryPart} data-meetings="">{t("schedule.summary.none")}</span></span>
    )) : (
      <span className={styles.summary} data-summary="">
        {clashes.length > 0 && (
          <span className={styles.summaryPart} data-clash-summary="">
            <span data-clash-count="">{tn(`schedule.clashes.${unit === "month" ? "month" : unit === "day" ? "day" : "week"}`, clashes.length)}</span>
            {view !== "day" && <button type="button" className="link-button" data-clash-jump="" title={t(clashes.length === 1 ? "schedule.clash.sub.one" : "schedule.clash.sub.other", { day: weekdayLong(clashes[0]) })} onClick={toClash}>
              {t(clashes.length === 1 ? "schedule.clash.show_it" : "schedule.clash.show_first")}
            </button>}
          </span>
        )}
        {held.length > 0 && (
          <span className={styles.summaryPart} data-meetings="">
            {held.join(" · ")}
          </span>
        )}
      </span>
    );
  const back = { day: t("schedule.back.day"), week: t("schedule.back.week"), month: t("schedule.back.month"), timeline: t("schedule.back.timeline") }[unit];
  const forward = { day: t("schedule.forward.day"), week: t("schedule.forward.week"), month: t("schedule.forward.month"), timeline: t("schedule.forward.timeline") }[unit];
  // A range is short everywhere ("Nov 2 – 6"), so the row of moves and the range stays one line.
  const rangeText = (first: string, last: string) => t("schedule.range", shortRange(first, last));
  const heading = isTimeline
    ? tl
      ? rangeText(tl.first, tl.last)
      : t("schedule.view.timeline")
    : view === "day"
      ? phone
        ? shortDay(date)
        : fullDay(date)
      : view === "month"
        ? monthYear(date)
        : rangeText(range.shown[0], range.shown[range.shown.length - 1]);
  // Whether the week on screen holds a day nobody works: the "Show weekends" switch reads on when it does.
  const weekendDrawn = view === "week" && range.shown.some((d) => !means.work_days.includes(weekdayIndex(d)));
  const viewNames: Record<CalendarView, string> = { day: t("schedule.view.day"), week: t("schedule.view.week"), month: t("schedule.view.month"), timeline: t("schedule.view.timeline") };
  const needDate = (needs.data?.actions ?? []).filter((a) => a.needs_date && !a.due && onSide(a.side, filter.picked, a.views, !!a.project_name));
  const options = VIEWS.filter(fits).map((v) => ({ value: v, label: viewNames[v] }));
  // The page the entry would be added to could not be read: Add waits for it, with its reason beside it.
  const pageFailure = useLoadFailure(page);
  const timelineFailure = useLoadFailure(timeline);
  const dead = isTimeline ? timelineFailure.failed : pageFailure.failed;
  // The sides with an entry in the range on screen, in the person's order: the key to the colors of the entries drawn.
  const drawnSides = new Set([...days.flatMap((d) => [...d.all_day, ...d.timed]), ...onItsWay].map((e) => e.side).filter((x): x is string => !!x));
  // Past a phone the key to the sides' colors stands in the bar's one row; on a phone it stays above the days.
  const keySides: KeySide[] = filter.options.flatMap((o) => {
    const found = calendars.side?.(o.id);
    return found && drawnSides.has(o.id) ? [{ id: o.id, name: found.name, slot: found.slot }] : [];
  });
  const frameKey = phone ? <ScheduleSides sides={keySides} /> : null;
  const empty = days.every((d) => d.all_day.length === 0 && d.timed.length === 0);
  // A week with nothing at a set time keeps its columns and leaves out the empty hours.
  const noHours = view === "week" && days.every((d) => d.timed.length === 0);

  // Past a phone the moves, the range and the adds stand on the title's row, at its right; on a phone they are a row of their own under it.
  const moves = (
    <>
      <div className={styles.nav} role="group" aria-label={t("schedule.nav")}>
        <IconButton icon="chevron" label={back} className={styles.back} variant="secondary" onPress={() => go(-1)} />
        <Button onClick={() => setAnchor(null)} data-today-button="">{t("schedule.today")}</Button>
        <IconButton icon="chevron" label={forward} variant="secondary" onPress={() => go(1)} />
      </div>
      <h2 className={styles.range} aria-live="polite">
        {isTimeline ? (
          // The Timeline's span is chosen inside its dates: the range is the menu's button, so one control says which weeks and how many.
          <MenuButton
            placement="bottom start"
            trigger={
              <MenuTriggerButton variant="quiet" className={styles.rangeButton} describedBy="schedule-range-menu">
                {heading}
                <span id="schedule-range-menu" hidden>
                  {t("schedule.timeline.range_menu")}
                </span>
                <Icon name="chevron-down" size={16} />
              </MenuTriggerButton>
            }
            groups={[{ id: "range", title: t("schedule.timeline.range_show"), selected: tl?.range ?? rangeName, entries: RANGES.map((r) => ({ id: r, label: t(`schedule.timeline.range.${r}`), run: () => chooseRange(r) })) }]}
          />
        ) : (
          heading
        )}
      </h2>
    </>
  );
  const adds = (
    <div className={styles.addActions} role="group" aria-label={t("schedule.add_actions")}>
      <NewEvent today={today} />
      <AddMeeting today={today} minutes={means.event_minutes} primary held={dead} />
    </div>
  );
  // The week's weekend switch: on while the week on screen draws a day nobody works; the person's choice is remembered on this browser.
  const weekendsOn = weekendsPick ?? weekendDrawn;
  const weekendBox = useRef<HTMLInputElement>(null);
  const setWeekends = (on: boolean) => {
    setWeekendsPick(on);
    rememberWeekends(on);
  };
  // Said above the days while the week leaves out a day that holds something. Without room for seven days the press opens that day instead.
  const weekendHolds = view === "week" && leftOut.first !== null && (
    <div className={styles.holds} data-weekend-holds="">
      <p>{tn("schedule.weekend_holds", leftOut.count)}</p>
      {roomForWeekend ? (
        <Button
          size="sm"
          onClick={() => {
            setWeekends(true);
            // The line goes with the press, so the cursor moves to the switch it turned on.
            weekendBox.current?.focus();
          }}
        >
          {t("schedule.weekend_show")}
        </Button>
      ) : (
        <Button size="sm" onClick={() => openDay(leftOut.first!)}>
          {t("schedule.weekend_show_day", { day: fullDay(leftOut.first) })}
        </Button>
      )}
    </div>
  );
  const weekendsSwitch =
    view === "week" ? (
      <label className={styles.weekends} data-weekends="">
        <input
          type="checkbox"
          role="switch"
          ref={weekendBox}
          checked={weekendsOn}
          onChange={() => setWeekends(!weekendsOn)}
        />
        {t("schedule.weekends")}
      </label>
    ) : null;
  const offered = choicesOf(calendars, kinds).all;
  const rangeSwitch = isTimeline ? (
    <span className={styles.rangeSwitch} data-range-switch="">
      <SegmentedControl<"lanes" | "list"> label={t("schedule.timeline.layout")} value={layout} onChange={chooseLayout} options={[{ value: "lanes", label: t("schedule.timeline.layout.lanes") }, { value: "list", label: t("schedule.timeline.layout.list") }]} className={styles.views} />
    </span>
  ) : null;
  // What is chosen, by its name and its details: an entry, a clash, or the entries of one time.
  const chosenTitle = found ? entryTitle(found.entry, t) : grouped?.clash ? t("clash.panel.label") : grouped ? t(grouped.allDay ? "schedule.group.all_all_day" : "schedule.group.all", { n: grouped.keys.length, time: grouped.time, date: grouped.allDay ? shortDay(grouped.date) : "" }) : "";
  const chosenDetail =
    found ? (
      <>
        {grouped && (
          <Button variant="secondary" size="sm" onClick={backToGroup} data-group-back="">
            {grouped.clash ? t("clash.panel.back") : t(grouped.allDay ? "schedule.group.back_all_day" : "schedule.group.back", { n: grouped.keys.length })}
          </Button>
        )}
        {!grouped && found.date && (() => {
          const own = isTimeline ? (timelineGroupOf(tl?.clashes ?? [], found.entry) ?? null) : null;
          const ref = isTimeline ? (own ? timelineClashRef(own) : null) : clashRefOf(found.date, [found.entry]);
          return ref ? (
            <Button variant="secondary" size="sm" onClick={() => openGroup(ref)} data-see-clash="">
              {t("clash.panel.see")}
            </Button>
          ) : null;
        })()}
        <EntryDetails entry={found.entry} date={found.date} calendars={calendars} overlap={found.date && !isTimeline ? overlapLine(found.entry, days.find((d) => d.date === found.date)) : ""} />
      </>
    ) : grouped?.clash && groupItems.length > 0 ? (
      <ScheduleClash
        items={groupItems.map((g) => g.entry)}
        group={isTimeline ? timelineGroupFacts(tl?.clashes ?? [], grouped.start.slice(3)) : clashGroupOf(days.find((d) => d.date === grouped.date), groupItems.map((g) => g.entry))}
        date={grouped.date}
        pairs={isTimeline ? (tl?.clashes ?? []) : (days.find((d) => d.date === grouped.date)?.clashes ?? [])}
        calendars={calendars}
        onOpen={(entry) => open(entry, groupItems.find((g) => g.entry === entry)?.date ?? grouped.date)}
        onFine={close}
      />
    ) : grouped && groupItems.length > 0 ? (
      <GroupDetails items={groupItems.map((g) => g.entry)} date={grouped.date} calendars={calendars} onOpen={open} allDay={grouped.allDay} />
    ) : null;
  const viewTabs = <ViewTabs<CalendarView> label={t("schedule.views")} value={view} onChange={choose} options={options} className={styles.views} />;
  return (
    <section className="panel-section" aria-labelledby="schedule-title" ref={region}>
      <PageHeader
        id="schedule-title"
        title={t("schedule.title")}
        subtitle={subtitle}
        // The line under the title keeps its place only while the page is still being read: once it has loaded, or couldn't, no bar is drawn.
        reserveSubtitle={isTimeline ? !timelineFailure.failed && (timeline.isPending || timeline.isPlaceholderData) : !pageFailure.failed && (page.isPending || page.isPlaceholderData)}
        className={styles.header}
        // The account line is told from the sign-in states, not from the days, so it holds its place while the days load and nothing moves when they come.
        banners={<ScheduleStale nameOf={calendars.name} />}
        // Past a phone the moves and the range stand on the title's row with the page's adds. On a phone the tab bar's plus hands something in rather than adding to the schedule, so both adds are in the menu at the right of the title's row.
        actions={phone ? undefined : <>{moves}{adds}</>}
        more={phone ? <ScheduleMenu today={today} minutes={means.event_minutes} held={dead} /> : undefined}
        // Past a phone the views stand at the left of the tab row and the one "Showing" menu at its right end (the weekend switch beside it); no row of its own.
        tabs={phone ? undefined : <div className={styles.tabsRow} data-bar-row="">{viewTabs}{rangeSwitch}</div>}
        filters={phone ? undefined : <>{weekendsSwitch}<ScheduleShowing calendars={calendars} kinds={kinds} hidden={hidden} onToggle={toggleCalendar} /></>}
      />
      {phone && (
        <div className={styles.bar}>
          <div className={`${styles.row} ${styles.navRow}`} data-bar-row="" data-nav-row="">
            {moves}
          </div>
          {/* The views have a row of their own: their four words and the switches beside them don't fit on one. */}
          <div className={styles.row} data-bar-row="">
            {viewTabs}
          </div>
          <div className={styles.row} data-bar-row="" data-switches-row="">
            {rangeSwitch}
            {weekendsSwitch}
            {/* On a phone what Showing holds is one Filter sheet, so the bar stays the moves and the views (the side is the page's "Filter by side"). */}
            {offered.length > 0 ? (
              <FilterSheet active={offered.some((c) => hidden.has(c.id)) ? 1 : 0}>
                <ScheduleLegend calendars={calendars} kinds={kinds} hidden={hidden} onToggle={toggleCalendar} />
              </FilterSheet>
            ) : null}
          </div>
        </div>
      )}
      {/* The assistant's reading of this week sits at the top of the week's view as one line (this week only: it reads no other). */}
      {view === "week" && anchor === null && <WeekAhead compact entries={new Set(days.flatMap((d) => [...d.all_day, ...d.timed]).filter((e) => e.kind !== "fact" && e.kind !== "target").map((e) => `${e.kind}|${e.snapshot}`)).size} shown={{ first: range.shown[0], last: range.shown[range.shown.length - 1] }} />}
      <ListDetail
        title={chosenTitle}
        onClose={close}
        floating
        anchorTo={picked ? `[data-entry-key="${picked.replace(/["\\]/g, "\\$&")}"]` : grouped ? `[${grouped.clash ? "data-clash-open" : "data-group-more"}="${groupKey(grouped.date, grouped.start)}"]` : undefined}
        detail={isTimeline && panel ? null : chosenDetail}
      >
        {isTimeline ? (
          !timelineFailure.failed && timeline.isPending ? (
            <Skeleton />
          ) : timelineFailure.failed || !tl ? (
            <LoadFailed message={t("schedule.timeline.load_failed")} onRetry={() => void timeline.refetch()} />
          ) : (
            <div className={styles.frame} data-swipe="" data-view={view} data-shown={view} onTouchStart={swipeStart} onTouchEnd={swipeEnd} onTouchCancel={() => (touch.current = null)}>
              {/* A Timeline with nothing dated in its range says so, with the way to add something, so it never reads as still loading. */}
              {timelineCount === 0 && (
                <div className={styles.emptyDay} data-empty-timeline="">
                  <p>{t("schedule.timeline.empty", { span: t(`schedule.timeline.span.${tl?.range ?? rangeName}`) })}</p>
                  <Button size="sm" icon="plus" onClick={() => setAdding({ day: today })}>
                    {t("meeting.add_short")}
                  </Button>
                </div>
              )}
              <Timeline clashing={new Set((tl?.clashes ?? []).flatMap((c) => [`${c.first.snapshot}#${c.first.start}`, `${c.second.snapshot}#${c.second.start}`]))} data={tl} lanes={lanes} sideName={(side) => filter.options.find((o) => o.id === side)?.name} selected={picked} onOpen={open} colorOf={(e) => (calendars.bySide ? undefined : calendars.color(e.source))} nameOf={(e) => calendars.name(e.source)} slotOf={(e) => (calendars.bySide ? (calendars.side?.(e.side) ?? undefined) : undefined)} calendarName={calendars.name} chosen={chosenDetail ? { title: chosenTitle, detail: chosenDetail, onClose: close } : null} onPanel={setPanel} layout={layout} projectHref={(project) => viewHref(recordView("project", project))} />
            </div>
          )
        ) : !pageFailure.failed && page.isPending ? (
          <ScheduleSkeleton view={view === "month" ? "month" : asList ? "list" : "grid"} days={range.shown.length} />
        ) : pageFailure.failed || !data ? (
          <LoadFailed message={t("schedule.load_failed")} detail={pageFailure.error instanceof ApiError && pageFailure.error.detail ? pageFailure.error.detail : null} onRetry={() => void page.refetch()} />
        ) : (
          <div className={styles.frame} data-swipe="" data-view={view} data-shown={view} onTouchStart={swipeStart} onTouchEnd={swipeEnd} onTouchCancel={() => (touch.current = null)}>
            {/* Said above the week, where it is seen before the days: the weekend is left out for want of room, never silently. */}
            {view === "week" && weekendsPick === true && !roomForWeekend && !empty && <p className={styles.none} data-weekdays-only="">{t("schedule.weekdays_only")}</p>}
            {!page.isPlaceholderData && weekendHolds}
            {page.isPlaceholderData ? (
              // The answer for a new range is on its way: the days of the new range are never drawn from the answer for another one (a bare
              // lane for a day that holds entries). The frame stays, so a swipe or a key goes on working; its days wait for their answer.
              <ScheduleSkeleton view={view === "month" ? "month" : asList ? "list" : "grid"} days={range.shown.length} />
            ) : view === "month" ? (
              <>
                {frameKey}
                <MonthGrid days={days} today={data.today} month={date} limit={data.month_entries} calendars={calendars} selected={picked} onOpen={open} onOpenDay={openDay} listBelow={phone} off={off} clashOf={(on) => clashRefOf(on)} onOpenClash={openGroup} />
              </>
            ) : asList ? (
              <>
                {frameKey}
                <ScheduleList days={days} today={data.today} calendars={calendars} selected={picked} onOpen={open} onOpenClash={(on, among) => { const ref = clashRefOf(on, among); if (ref) openGroup(ref); }} />
              </>
            ) : noHours ? (
              <DayColumns days={days} today={data.today} off={off} calendars={calendars} selected={picked} onOpen={open} onOpenGroup={openGroup} onAdd={dead ? undefined : (day) => setAdding({ day })} />
            ) : (
              <>
                {view === "day" && empty && (
                  <div className={styles.emptyDay} data-empty-day="">
                    <p>{date === today ? t("schedule.empty_day.today") : t("schedule.empty_day.other", { day: fullDay(date) })}</p>
                    <Button size="sm" icon="plus" disabled={dead} onClick={() => setAdding({ day: date })}>
                      {t("meeting.add_short")}
                    </Button>
                  </div>
                )}
                <TimeGrid off={off} lead={frameKey} onAdd={dead ? undefined : (day, time) => setAdding({ day, time })} onOpenGroup={openGroup} days={days} today={data.today} startsAt={data.grid_starts} endsAt={data.grid_ends} now={now} calendars={calendars} selected={picked} onOpen={open} />
              </>
            )}
          </div>
        )}
        {isTimeline && <NeedsADateLink rows={needDate} note="schedule.timeline.needs_link" />}
        {!isTimeline && data && onItsWay.length > 0 && (
          <section className={styles.waiting} aria-labelledby="schedule-on-its-way">
            <h2 id="schedule-on-its-way" className={styles.caption}>
              {t("today.agenda.on_its_way")}
            </h2>
            <ul className={styles.waitList}>
              {onItsWay.map((e, i) => (
                <li key={`${entryKey(e, null)}:${i}`}>
                  <EntryButton entry={e} date={null} calendars={calendars} time={false} selected={picked === entryKey(e, null)} onOpen={open} t={t} />
                </li>
              ))}
            </ul>
          </section>
        )}
      </ListDetail>
      {reading && (
        <SourceDialog
          source={reading.entry.source}
          quote={reading.entry.quote ?? undefined}
          onClose={() => setReading(null)}
          opener={() => Array.from(document.querySelectorAll<HTMLElement>("[data-entry-key]")).find((el) => el.getAttribute("data-entry-key") === reading.key)}
        />
      )}
      {adding && <MeetingDrawer today={today} minutes={means.event_minutes} initial={adding} onClose={() => setAdding(null)} />}
    </section>
  );
}
