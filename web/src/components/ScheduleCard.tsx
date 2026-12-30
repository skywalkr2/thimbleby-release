// The Schedule card of Today (design 7.7): what comes next on a tinted band, the next few entries under it, one line each, and the rest
// in place. What is over leaves the card. When little is left of the day it goes on to tomorrow, and a day off in the week ahead is its
// last line. The card is always drawn: with nothing in it, it says so, and with no calendar connected it offers one link to connect one.
// Where an entry is, who added it and what is to be taken up at it are on its own page, which its title opens.
import { useQuery } from "@tanstack/react-query";
import { useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { withoutAddress } from "../lib/calendar";
import { listOf } from "../lib/briefing-words";
import { addDays, clockDay, clockTime, nearDay, onTheClock, todayOn } from "../lib/dates";
import { deliveryDetails, deliveryRange, deliveryStatusWord, isOnItsWay } from "../lib/deliveries";
import { useSideFilter } from "../lib/sides";
import { useCalendarColor } from "../lib/marks";
import { useQueue, useRailRows } from "../lib/today";
import { layOutDay } from "../lib/agenda-day";
import { USUAL_MINUTES, useEventMinutes } from "../lib/event-minutes";
import { Icon } from "../ui/Icon";
import { DotLine } from "../ui/DotLine";
import { useWords } from "../lib/wording";
import { useChangeThis } from "./ChangeThis";
import { LearnedLines } from "./Learned";
import { RowMenu, type MenuAction } from "./RowMenu";
import { SafeLink, domainOf } from "./SafeText";
import { entryOnDate, eventPageView, recordView, viewHref } from "../lib/views";
import { Button, ButtonLink } from "../ui/Button";
import { Drawer } from "../ui/Drawer";
import { Select } from "../ui/Select";
import { Skeleton } from "../ui/Skeleton";
import { IconButton } from "../ui/IconButton";
import { MarkDot, type CalendarColor } from "../ui/MarkDot";
import { Pill } from "../ui/Pill";
import { Empty, Failed, MoreButton, RailPanel } from "./RailPanel";
import { SourceProblems, useNow, useSourceState } from "./RailSources";
import { DateField } from "../ui/DateField";
import { FormField } from "../ui/FormField";
import styles from "./ScheduleCard.module.css";

type T = ReturnType<typeof useWords>["t"];

type Event = S["AgendaItemView"];

interface DayGroup {
  date: string;
  events: Event[];
}

/** Events by the days they fall on (today onward): the connected calendars' events with all-day ones first, then the
 * app's own entries. */
export function groupByDay(events: Event[], today: string): DayGroup[] {
  const days = new Map<string, Event[]>();
  for (const event of events) {
    for (const date of event.days) {
      if (date < today) continue;
      days.set(date, [...(days.get(date) ?? []), event]);
    }
  }
  return [...days.keys()]
    .sort()
    .map((date) => {
      const all = days.get(date)!;
      const connected = all.filter((e) => !e.own);
      return {
        date,
        events: [
          ...connected.filter((e) => e.all_day),
          ...connected.filter((e) => !e.all_day),
          ...all.filter((e) => e.own),
        ],
      };
    });
}

function whenText(event: Event, date: string, t: T): string {
  if (event.all_day) return deliveryRange(event, t) ?? t("today.agenda.all_day");
  const startDay = clockDay(event.start);
  const endDay = event.end ? clockDay(event.end) : undefined;
  if (date > startDay) {
    return event.end && endDay === date ? t("today.agenda.until", { time: clockTime(event.end) }) : t("today.agenda.all_day");
  }
  return event.end && endDay === date
    ? t("today.agenda.range", { start: clockTime(event.start), end: clockTime(event.end) })
    : clockTime(event.start);
}

/** The one time a line of the card opens with: when the entry begins, "Until" its end for one that began on an earlier day, or "All day". */
function startText(event: Event, date: string, t: T): string {
  return event.all_day || date > clockDay(event.start) ? whenText({ ...event, delivery: null }, date, t) : clockTime(event.start);
}

/** The page an entry has in the app: its own, that of the entry kept for a connected calendar's event, or what the calendar says. */
function pageOf(event: Event): string {
  if (event.own) return viewHref(recordView("event", entryOnDate(event.snapshot, event.occurrence)));
  return viewHref(event.entry ? recordView("event", event.entry) : eventPageView(event.snapshot, event.start));
}

/** A day's entries in the order the card draws them, what was called off after what stands. */
const standingFirst = (events: Event[]): Event[] => [...events.filter((e) => !e.cancelled), ...events.filter((e) => e.cancelled)];

/** How many days ahead the card says a day off. */
const DAYS_AHEAD = 7;

/** The Schedule card, which is always drawn, and whether it has anything to tell: `drawn` is true when the calendars have events from
 * today on, a calendar couldn't be read, or there is a calendar to connect (`onAddSource` opens Sources with the add form, offered
 * once setup is finished; `connectHref` is the link offered otherwise); `settled` is true once everything it asks has answered. */
export function useScheduleCard(onAddSource?: () => void, connectHref?: string): { settled: boolean; drawn: boolean; card: ReactNode } {
  const { t, tn } = useWords();
  const railRows = useRailRows();
  const { problems } = useSourceState(undefined, "", "calendar");
  const watch = useQuery({ queryKey: ["watch"], queryFn: api.watchSources });
  const agenda = useQuery({ queryKey: ["today", "agenda"], queryFn: api.agenda });
  const week = useQuery({ queryKey: ["week-ahead"], queryFn: api.weekAhead });
  const calendarColor = useCalendarColor();
  const now = useNow();
  const today = todayOn(now);
  const tomorrow = addDays(today, 1);
  const usual = useEventMinutes();
  const filter = useSideFilter();
  const [showAll, setShowAll] = useState(false);
  const [showOnItsWay, setShowOnItsWay] = useState(false);
  const events = (agenda.data ?? []).filter((e) => filter.shows(e.side, e.views));
  // The meetings that are named in a clash line on Today say so in their own row.
  // An entry the app keeps is named by its entry; a connected calendar's meeting, by its page (the snapshot and its start).
  const clashLines = (useQueue().data ?? []).filter((l) => l.kind === "clash");
  const clashEntries = new Set(clashLines.flatMap((l) => [l.entry, l.other_entry, l.event_page, l.other_event_page, ...(l.items ?? []).flatMap((part) => [part.entry, part.event_page])]).filter((x): x is string => !!x));
  const clashes = (e: Event) => (!!e.entry && clashEntries.has(e.entry)) || clashEntries.has(`${e.snapshot}@${e.start}`);
  // A source that doesn't say what it reads may be a calendar.
  const calendars = (watch.data ?? []).filter((s) => s.enabled && (!s.reads || s.reads.includes("calendar")));
  // With one calendar its color tells nothing apart, so it is drawn from the second on, with the calendar's name.
  const calendarOf = (e: Event): Calendar | null => {
    const source = calendars.length > 1 && !e.own ? calendars.find((s) => s.id === e.source) : undefined;
    return source ? { color: calendarColor(source.id), name: withoutAddress(source.label, source.account) } : null;
  };
  const groups = groupByDay(events, today);
  const on = (date: string) => layOutDay(groups.find((group) => group.date === date)?.events ?? [], now, usual);
  const todays = on(today);
  const tomorrows = on(tomorrow);
  // Deliveries with no date yet are on no day: one line at the card's end opens them.
  const onItsWay = events.filter(isOnItsWay);
  const count = events.filter((e) => !e.cancelled && e.days.includes(today)).length;
  const settled = !agenda.isPending && !watch.isPending && !week.isPending;
  // With no calendar connected the card offers one link to connect one: to the add form once setup is finished, else to Connections.
  const connect = watch.data && calendars.length === 0 && (onAddSource || connectHref) ? { label: t("today.agenda.connect"), ...(onAddSource ? { run: onAddSource } : { href: connectHref }) } : undefined;
  const drawn = agenda.isError || groups.length > 0 || onItsWay.length > 0 || problems.length > 0 || (!!connect && !!onAddSource);

  // What comes next is always on the card; the other lines are the all-day entries, then the timed ones, as many as fit.
  const next = todays.upcoming.find((e) => !e.cancelled);
  const others = [...todays.allDay, ...todays.upcoming.filter((e) => e !== next)];
  const fit = next ? railRows : railRows + 1;
  const kept = new Set(showAll ? others : others.slice(0, fit));
  const lines = [...todays.allDay, ...todays.upcoming].filter((e) => e === next || kept.has(e));
  const hidden = others.length - fit;
  const left = [...todays.allDay, ...todays.upcoming].filter((e) => !e.cancelled).length;
  // A day with little left in it goes on to tomorrow: its first entry, or up to three of them once today is done.
  const ahead = standingFirst([...tomorrows.allDay, ...tomorrows.upcoming]).slice(0, left === 0 ? 3 : left <= 2 ? 1 : 0);
  const nextTomorrow = left === 0 ? ahead.find((e) => !e.all_day && !e.cancelled) : undefined;
  const empty = groups.every((group) => group.date !== today && group.date !== tomorrow);

  const daysOff = (week.data?.days_off ?? []).filter((d) => d.day > today && d.day <= addDays(today, DAYS_AHEAD));
  const dayOffLine =
    daysOff.length === 0 ? null : daysOff.length === 1 ? t("today.schedule.day_off", { day: nearDay(daysOff[0].day, true), reason: daysOff[0].reason }) : t("today.schedule.days_off", { days: listOf(daysOff.map((d) => nearDay(d.day))) });

  const row = (event: Event, date: string, i: number, first: boolean) => (
    <AgendaRow key={`${event.snapshot}:${event.start}:${i}`} event={event} date={date} next={first} clash={clashes(event)} calendar={calendarOf(event)} />
  );
  const said = problems.length > 0 ? t("today.agenda.not_read") : t(empty ? "today.agenda.nothing_near" : "today.agenda.nothing_more");

  const card = (
    <RailPanel
      id="schedule"
      title={t("today.schedule.heading")}
      short={t("today.schedule.title")}
      count={agenda.data ? count : null}
      countHidden
      countText={tn("today.agenda.count", count)}
      summary={agenda.data ? (count > 0 ? tn("today.agenda.count", count) : problems.length > 0 ? t("today.rail.not_read") : t("today.agenda.none_today")) : ""}
      action={
        <>
          <AddMeeting today={today} minutes={usual} compact />
          <ButtonLink variant="quiet" size="sm" href={viewHref("schedule")} aria-label={t("schedule.open")}>
            {t("today.schedule.open")}
          </ButtonLink>
        </>
      }
      footer={dayOffLine ? <span data-day-off="">{dayOffLine}</span> : undefined}
    >
      {agenda.isPending || watch.isPending ? (
        <Skeleton />
      ) : agenda.isError ? (
        <Failed text={t("today.agenda.load_failed")} retry={() => void agenda.refetch()} />
      ) : empty && connect && onItsWay.length === 0 ? (
        <Empty inline text={t("today.agenda.connect_first")} button={connect} />
      ) : (
        <>
          {lines.length > 0 && (
            <ul className={styles.list} aria-label={t("today.agenda.today")}>
              {lines.map((event, i) => row(event, today, i, event === next))}
            </ul>
          )}
          {hidden > 0 && (
            <MoreButton open={showAll} onPress={() => setShowAll(!showAll)}>
              {showAll ? t("today.agenda.fewer") : tn("today.agenda.more", hidden)}
            </MoreButton>
          )}
          {left === 0 && problems.length === 0 && <p className={styles.said}>{said}</p>}
          {problems.length > 0 && (
            <Empty inline text={said}>
              <SourceProblems problems={problems} />
            </Empty>
          )}
          {ahead.length > 0 && (
            <div data-tomorrow="">
              <h3 className={styles.label} id="agenda-tomorrow">
                {t("today.agenda.tomorrow")}
              </h3>
              <ul className={styles.list} aria-labelledby="agenda-tomorrow">
                {ahead.map((event, i) => row(event, tomorrow, i, event === nextTomorrow))}
              </ul>
            </div>
          )}
          {onItsWay.length > 0 && (
            <div>
              <MoreButton open={showOnItsWay} onPress={() => setShowOnItsWay(!showOnItsWay)}>
                {t("today.agenda.on_its_way_count", { n: onItsWay.length })}
              </MoreButton>
              {showOnItsWay && (
                <ul className={styles.list} aria-label={t("today.agenda.on_its_way")}>
                  {onItsWay.map((event, i) => (
                    <AgendaRow key={`${event.snapshot}:${i}`} event={event} date={null} calendar={null} />
                  ))}
                </ul>
              )}
            </div>
          )}
        </>
      )}
    </RailPanel>
  );
  return { settled, drawn, card };
}

/** The button that adds a meeting to the agenda (`compact`: its plus alone, named "Add an entry"), opening a drawer with a short form to fill: what, the day (today to begin with),
 * the time (none: all day), when it ends (with a time) and, for a person with more than one side, which side it belongs to. The server makes the person's own calendar entry, or merges the meeting into one already
 * there and says so; Undo takes an added one back. The drawer closes once it is added; a refusal leaves what was typed. */
export function AddMeeting(props: { today: string; compact?: boolean; primary?: boolean; minutes?: number; /** Held while the page it adds to could not be loaded. */ held?: boolean }) {
  const { t } = useWords();
  const [open, setOpen] = useState(false);
  return (
    <>
      {props.compact ? (
        <IconButton icon="plus" size="sm" label={t("meeting.add_an_entry")} onPress={() => setOpen(true)} />
      ) : (
        <Button size="sm" variant={props.primary ? "primary" : "secondary"} icon={props.primary ? "plus" : undefined} disabled={props.held} reason={props.held ? t("meeting.add_why_load") : undefined} onClick={() => setOpen(true)}>
          {t("meeting.open")}
        </Button>
      )}
      {open && <MeetingDrawer today={props.today} minutes={props.minutes} onClose={() => setOpen(false)} />}
    </>
  );
}

/** A time "HH:MM" some minutes later, or none when that passes midnight. */
function later(start: string, minutes: number): string {
  const [h, m] = start.split(":").map(Number);
  const total = h * 60 + m + minutes;
  return total >= 24 * 60 ? "" : `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

/** The start a new entry begins with when the person gives none: the next round hour today, 9:00 on another day; none (all day) when
 * today has no round hour left. */
export function firstStart(day: string, today: string, now: Date): string {
  if (day !== today) return "09:00";
  const next = (Math.floor(onTheClock(now).minutes / 60) + 1) * 60;
  return next >= 24 * 60 ? "" : `${String(Math.floor(next / 60)).padStart(2, "0")}:00`;
}

/** `initial`: the day and the start of the place on the calendar that was pressed, so the entry begins there. */
export function MeetingDrawer(props: { today: string; minutes?: number; initial?: { day?: string; time?: string }; onClose: () => void }) {
  const { t } = useWords();
  const act = useAct();
  const base = useId();
  const now = useNow();
  const minutes = props.minutes ?? USUAL_MINUTES;
  const [what, setWhat] = useState("");
  const [on, setOn] = useState(props.initial?.day ?? "");
  const day_ = on || props.today;
  // A timed entry is the usual one: it starts at the place pressed or the next round hour, ends an hour later and follows the start; "All day" is a tick.
  const firstAt = props.initial?.time ?? firstStart(day_, props.today, now);
  const [at, setAt] = useState(firstAt);
  const [allDay, setAllDay] = useState(firstAt === "");
  const [until, setUntil] = useState(firstAt ? later(firstAt, minutes) : "");
  const [untilChosen, setUntilChosen] = useState(false);
  const [where, setWhere] = useState("");
  const [repeat, setRepeat] = useState<"" | "day" | "week" | "two_weeks" | "month">("");
  const [stops, setStops] = useState("");
  // No part is chosen until the person picks one: an entry with nobody else on it and no part has no preparation.
  const [role, setRole] = useState<"" | "attend" | "run" | "brief_only">("");
  // What is less often wanted (the repeat, the part, the side) is behind "More".
  const [more, setMore] = useState(false);
  // Pressed once with something wrong: the message stands beside the field that needs fixing.
  const [tried, setTried] = useState(false);
  // The side is asked only when there is a choice: Personal and each business, starting at the one the screen shows.
  const filter = useSideFilter();
  const [side, setSide] = useState<string | null>(null);
  const sideNow = side ?? (filter.offered ? (filter.options.find((o) => o.id === filter.choice) ?? filter.options[0])?.id : undefined) ?? "";
  const endBad = !allDay && until !== "" && at !== "" && until <= at;
  const stopsBad = repeat !== "" && stops !== "" && stops < day_;
  const whatField = useRef<HTMLTextAreaElement>(null);
  // The title field grows with what is typed, so the whole title can be read (never one line that scrolls its start out of sight).
  useLayoutEffect(() => {
    const field = whatField.current;
    if (!field) return;
    field.style.height = "auto";
    field.style.height = `${field.scrollHeight}px`;
  }, [what]);
  // A second Enter, or a second press of Add, while a save is still answering makes nothing: one entry for one go.
  const saving = useRef(false);
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    if (saving.current) return;
    const title = what.trim();
    // Asked to add with something wrong, the cursor goes to the field that needs fixing, and its message stands beside it.
    if (!title) {
      setTried(true);
      return void whatField.current?.focus();
    }
    if (endBad) {
      setTried(true);
      return void document.getElementById(`${base}-until`)?.focus();
    }
    if (stopsBad) {
      setTried(true);
      setMore(true);
      return void window.setTimeout(() => document.getElementById(`${base}-stops`)?.focus(), 0);
    }
    if (!day_) return;
    saving.current = true;
    setBusy(true);
    const timed = !allDay && at !== "";
    const done = await act(
      () =>
        api.addMeeting({
          what: title,
          day: day_,
          time: timed ? at : null,
          until: timed && until ? until : null,
          side: sideNow || null,
          where: where.trim() || null,
          repeat: repeat || null,
          repeat_until: repeat && stops ? stops : null,
          role: role || null,
        }),
      (added) =>
        added.merged
          ? { message: t("meeting.merged", { what: added.merged_with ?? title }) }
          : { message: t("meeting.added", { what: title }), undo: () => api.undo(added.changeset ?? "") },
    ).finally(() => {
      saving.current = false;
      setBusy(false);
    });
    if (done) props.onClose();
  };
  return (
    <Drawer
      open
      clear
      title={t("meeting.title")}
      onClose={props.onClose}
      dirty={what.trim() !== "" || where.trim() !== ""}
      footer={
        <>
          <Button onClick={props.onClose}>{t("action.cancel")}</Button>
          <Button type="submit" form={`${base}-form`} variant="primary" disabled={busy}>
            {t("meeting.add")}
          </Button>
        </>
      }
    >
      <form
        id={`${base}-form`}
        className="meeting-line"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <FormField id={`${base}-what`} label={t("meeting.what")}>
          <textarea
            id={`${base}-what`}
            ref={whatField}
            rows={1}
            className="grows"
            value={what}
            aria-invalid={(tried && !what.trim()) || undefined}
            aria-describedby={tried && !what.trim() ? `${base}-what-bad` : undefined}
            onChange={(e) => setWhat(e.target.value.replace(/\s*\n\s*/g, " "))}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                void submit();
              }
            }}
          />
        </FormField>
        {tried && !what.trim() && (
          <p className="problem-note" role="alert" id={`${base}-what-bad`}>
            <Icon name="alert" size={16} />
            {t("meeting.add_why_name")}
          </p>
        )}
        <div className="meeting-times">
        <FormField id={`${base}-day`} label={t("meeting.day")}>
          <DateField
            id={`${base}-day`}
            value={day_}
            onChange={(e) => {
              setOn(e.target.value);
              // A start that was only the next round hour of today is the next one of the day now picked.
              if (!untilChosen && !props.initial?.time && at === firstAt && e.target.value) {
                const next = firstStart(e.target.value, props.today, now);
                setAt(next);
                setUntil(next ? later(next, minutes) : "");
              }
            }}
          />
        </FormField>
        {!allDay && (
          <>
            <FormField id={`${base}-time`} label={t("meeting.time")}>
              <DateField
                id={`${base}-time`}
                kind="time"
                value={at}
                onChange={(e) => {
                  setAt(e.target.value);
                  // The end follows the start, unless the person chose one.
                  if (!untilChosen) setUntil(e.target.value ? later(e.target.value, minutes) : "");
                }}
              />
            </FormField>
            <FormField id={`${base}-until`} label={t("meeting.until")}>
              <DateField id={`${base}-until`} kind="time" value={until} aria-invalid={endBad || undefined} aria-describedby={endBad ? `${base}-until-bad` : undefined} onChange={(e) => {
                setUntilChosen(true);
                setUntil(e.target.value);
              }} />
            </FormField>
          </>
        )}
        </div>
        <label className="meeting-allday" data-all-day="">
          <input
            type="checkbox"
            checked={allDay}
            onChange={(e) => {
              setAllDay(e.target.checked);
              // Unticked with no start, the next round hour of the day is the start.
              if (!e.target.checked && at === "") {
                const next = firstStart(day_, props.today, now) || "09:00";
                setAt(next);
                if (!untilChosen) setUntil(later(next, minutes));
              }
            }}
          />
          {t("meeting.all_day")}
        </label>
        {endBad && (
          <p className="problem-note" role="alert" id={`${base}-until-bad`}>
            <Icon name="alert" size={16} />
            {t("meeting.until_bad")}
          </p>
        )}
        <FormField id={`${base}-where`} label={t("meeting.where")}>
          <input id={`${base}-where`} type="text" value={where} autoComplete="off" onChange={(e) => setWhere(e.target.value)} />
        </FormField>
        <button type="button" className="link-button meeting-more" aria-expanded={more} aria-controls={`${base}-more`} onClick={() => setMore(!more)} data-more-options="">
          {t(more ? "meeting.fewer" : "meeting.more")}
        </button>
        {more && (
          <div id={`${base}-more`} className="meeting-line meeting-more-fields" data-more-fields="">
            <FormField id={`${base}-repeat`} label={t("meeting.repeat")}>
              <Select id={`${base}-repeat`} value={repeat} onChange={(e) => setRepeat(e.target.value as typeof repeat)}>
                <option value="">{t("meeting.repeat.none")}</option>
                {(["day", "week", "two_weeks", "month"] as const).map((every) => (
                  <option key={every} value={every}>
                    {t(`meeting.repeat.${every}`)}
                  </option>
                ))}
              </Select>
            </FormField>
            {repeat !== "" && (
              <FormField id={`${base}-stops`} label={t("meeting.repeat_until")}>
                <DateField id={`${base}-stops`} value={stops} aria-invalid={stopsBad || undefined} onChange={(e) => setStops(e.target.value)} />
              </FormField>
            )}
            {stopsBad && (
              <p className="problem-note" role="alert">
                <Icon name="alert" size={16} />
                {t("meeting.repeat_until_bad")}
              </p>
            )}
            <FormField id={`${base}-role`} label={t("meeting.role")} hint={t("meeting.role_hint")}>
              <Select id={`${base}-role`} value={role} onChange={(e) => setRole(e.target.value as typeof role)} aria-describedby={`${base}-role-hint`}>
                <option value="">{t("meeting.role.none")}</option>
                {(["attend", "run", "brief_only"] as const).map((r) => (
                  <option key={r} value={r}>
                    {t(`meeting.role.${r}`)}
                  </option>
                ))}
              </Select>
            </FormField>
            {filter.offered && (
              <FormField id={`${base}-side`} label={t("meeting.side")}>
                <Select id={`${base}-side`} value={sideNow} onChange={(e) => setSide(e.target.value)}>
                  {filter.options.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.name}
                    </option>
                  ))}
                </Select>
              </FormField>
            )}
          </div>
        )}
        <p className="hint" data-calendar-note="">
          {t("meeting.calendar_note")}
        </p>
        {/* The drawer's Add button is outside the form; this one lets Enter in a field add the entry. */}
        <button type="submit" hidden tabIndex={-1} aria-hidden="true" />
      </form>
    </Drawer>
  );
}

/** The calendar an entry comes from, by its color and its name. */
interface Calendar {
  color: CalendarColor | null;
  name: string;
}

/** One entry as one line: its time, its title and, at the end, what marks it out. `next` is the one that comes next: it stands on a
 * tinted band, with when it ends and where it is under it. `date` is the day it is listed on, none for a delivery with no day yet. */
function AgendaRow(props: { event: Event; date: string | null; next?: boolean; clash?: boolean; calendar: Calendar | null }) {
  const { t, tn } = useWords();
  const { event, date, next } = props;
  const row = useRef<HTMLLIElement>(null);
  const change = useChangeThis({ kind: "event", id: event.snapshot }, () => row.current?.focus());
  const act = useAct();
  // A plain entry that reads as a task is offered as a to-do, one click, with Undo.
  const offer = event.entry && event.todo_offer ? { entry: event.entry, text: event.todo_offer } : null;
  const addTodo: MenuAction[] = offer
    ? [
        {
          id: "add-todo",
          label: t("today.agenda.add_todo"),
          icon: "plus",
          run: () => void act(() => api.entryTodo(offer.entry), (made) => ({ message: t("today.agenda.todo_added", { what: offer.text }), undo: () => api.undo(made.changeset) }), undefined, { once: `entry-todo:${offer.entry}` }),
        },
      ]
    : [];
  // The way to the entry in the person's own calendar is on the next one alone; for the others it is on the page the title opens.
  const site = event.link ? domainOf(event.link) : null;
  const inCalendar: MenuAction[] = next && event.link && site ? [{ id: "in-calendar", label: t("schedule.open_calendar"), note: t("handled.message.open_mail_at", { domain: site }), href: event.link }] : [];
  const actions = event.own ? [change.entry, ...inCalendar] : [...addTodo, ...inCalendar];
  const sideOptions = useSideFilter().options;
  const sideShown = next && !!event.side && sideOptions.some((o) => o.id === event.side);
  const status = deliveryStatusWord(event, t);
  // The carrier's own page for a parcel, with its real domain; never the tracking number as text.
  const track = event.delivery?.track ?? null;
  // A meeting of a series shows how many open items wait for it, linking to the series' page; with none, nothing is said.
  const open = next && event.series && (event.open_items ?? 0) > 0 ? event.open_items! : 0;
  const until = date && event.end && !event.all_day && clockDay(event.end) === date && clockDay(event.start) === date ? t("today.agenda.until", { time: clockTime(event.end) }) : null;
  const place = event.where?.trim() || null;
  const meta = [
    ...(next ? [until, place && domainOf(place) ? <SafeLink label={t("today.agenda.place_link")} url={place} /> : place] : []),
    open > 0 && event.series ? <a href={viewHref(recordView("series", event.series))}>{tn("today.agenda.open", open)}</a> : null,
    ...(event.delivery ? [date ? deliveryRange(event, t) : t("today.agenda.delivery.no_date"), ...deliveryDetails(event)] : []),
    track ? <SafeLink label={t("today.agenda.delivery.track")} url={track} /> : null,
  ].filter(Boolean);
  const title = <a href={pageOf(event)}>{event.title}</a>;
  return (
    <li className={styles.row} ref={row} tabIndex={event.own ? -1 : undefined} data-agenda={next ? "next" : date ? "line" : "undated"}>
      {date && (
        <span className={date > clockDay(event.start) ? styles.when : `${styles.when} ${styles.start}`} title={event.all_day ? undefined : whenText(event, date, t)}>
          {startText(event, date, t)}
        </span>
      )}
      <span className={event.cancelled ? `${styles.title} ${styles.off}` : styles.title} title={event.title}>
        {next ? <>{t("today.agenda.next")} {title}</> : title}
      </span>
      <span className={styles.end}>
        {event.cancelled && <Pill tone="danger">{t(event.held ? "calledoff.on_hold" : "today.agenda.called_off")}</Pill>}
        {status && <Pill tone={event.delivery?.status === "arrived" ? "ok" : "neutral"}>{status}</Pill>}
        {props.clash && (
          <span className={styles.clash} data-clash="">
            <Icon name="alert" size={16} />
            {t("today.agenda.clash")}
          </span>
        )}
        <RowMenu label={event.title} actions={actions} />
        {props.calendar && (
          <span title={props.calendar.name} data-calendar={props.calendar.color ?? "gray"}>
            <MarkDot kind="calendar" color={props.calendar.color} />
            <span className="sr">{props.calendar.name}</span>
          </span>
        )}
      </span>
      {(meta.length > 0 || sideShown) && (
        <div className={styles.meta}>
          <DotLine parts={meta} side={sideShown ? event.side : null} />
        </div>
      )}
      {event.cancelled && event.called_off_why && (
        <div className={styles.meta} data-called-off-why="">
          {t("today.agenda.called_off_why", { why: event.called_off_why })}
        </div>
      )}
      {event.own && (
        <div className={styles.more}>
          {change.form}
          <LearnedLines records={[event.snapshot]} />
        </div>
      )}
    </li>
  );
}
