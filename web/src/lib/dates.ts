// Dates and ages in the reader's locale. Wording around them comes from the sheet.
//
// A moment (an instant: when something ran, was received, was sent) is written on the person's own clock, the time zone
// they set, whatever the computer showing it is set to (`setClockZone`). A calendar day and a time of day the server wrote
// on that clock (`wallTime`) are written as they are, since they are already the person's.
const pad = (n: number) => String(n).padStart(2, "0");
let clockZone: string | undefined;

/** The time zone moments are written in: the person's own (an IANA name). Nothing, or a name the browser doesn't know,
 * leaves them on the computer's clock. */
export function setClockZone(zone: string | null | undefined): void {
  try {
    if (zone) new Intl.DateTimeFormat(undefined, { timeZone: zone });
    clockZone = zone || undefined;
  } catch {
    clockZone = undefined;
  }
}

export type TimeFormat = "auto" | "12h" | "24h";
let timeFormatSetting: TimeFormat = "auto";
let timeStepSetting = 15;
let shortWaitSetting = 5;
/** Whether the person's language writes times on a 12-hour clock; unknown until the language is set. */
let languageClock12: boolean | undefined;

/** How times of day are written (`ui.time_format`) and how far apart a time box lists them (`ui.time_step`); set from the runtime
 * configuration, like the clock's zone. A value that is none of the known ones leaves the setting as it was. */
export function setTimePrefs(prefs: { format?: string | null; step?: number | null; shortWait?: number | null; language?: string | null }): void {
  if (prefs.language !== undefined) {
    languageClock12 = undefined;
    if (prefs.language) try {
      languageClock12 = new Intl.DateTimeFormat(prefs.language, { hour: "numeric" }).resolvedOptions().hour12;
    } catch {
      languageClock12 = undefined;
    }
  }
  if (prefs.shortWait && prefs.shortWait > 0) shortWaitSetting = Math.floor(prefs.shortWait);
  if (prefs.format === "auto" || prefs.format === "12h" || prefs.format === "24h") timeFormatSetting = prefs.format;
  if (prefs.step && prefs.step > 0) timeStepSetting = Math.floor(prefs.step);
}

/** The minutes below which a wait is said in words (`ui.short_wait_minutes`). */
export const shortWaitMinutes = (): number => shortWaitSetting;

/** The minutes between the times a time box lists. */
export const timeStep = (): number => timeStepSetting;

/** The options that make an hour and minute read on the chosen clock: the language's own, 12-hour, or 24-hour with two digits. */
function clockOptions(useLanguage = true): Intl.DateTimeFormatOptions {
  if (timeFormatSetting === "12h") return { hour: "numeric", minute: "2-digit", hour12: true };
  if (timeFormatSetting === "24h") return { hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
  // Left to the language: the person's own (en-US is 12-hour), never the computer's, with no leading zero on a 12-hour clock.
  if (useLanguage && languageClock12 === true) return { hour: "numeric", minute: "2-digit", hour12: true };
  if (useLanguage && languageClock12 === false) return { hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
  return { hour: "numeric", minute: "2-digit" };
}

const formats = new Map<string, Intl.DateTimeFormat>();
/** The formatter for these options and zone, in the locale given (the computer's when none), made once and kept: making one
 * costs far more than writing a date with it, and a list writes one for each of its rows. */
function formatter(locale: string | undefined, options: Intl.DateTimeFormatOptions, timeZone = "UTC"): Intl.DateTimeFormat {
  const key = `${locale ?? ""}|${timeZone}|${JSON.stringify(options)}`;
  let found = formats.get(key);
  if (!found) {
    found = new Intl.DateTimeFormat(locale, { ...options, timeZone });
    formats.set(key, found);
  }
  return found;
}

/** A formatter for moments, on the person's clock. With no zone set it is made each time, since the computer's own zone can
 * change while the page is open. */
const onClock = (options: Intl.DateTimeFormatOptions) => (clockZone ? formatter(undefined, options, clockZone) : new Intl.DateTimeFormat(undefined, options));

const utc = (options: Intl.DateTimeFormatOptions) => formatter(undefined, options);

/** The year the person is in, on their own clock, worked out again once a minute at most; a test may hold it still. */
let heldYear: string | null = null;
let yearSeen = { key: "", year: "" };
export function holdPresentYear(year: number | null): void {
  heldYear = year === null ? null : String(year);
}
function presentYear(): string {
  if (heldYear) return heldYear;
  const now = Date.now();
  const key = `${Math.floor(now / 60_000)}|${clockZone ?? ""}`;
  if (yearSeen.key !== key) yearSeen = { key, year: onTheClock(new Date(now)).date.slice(0, 4) };
  return yearSeen.year;
}

/** A writer of days in one form (design 7.12, "Data display"): a day in another year than the person's present one also says its
 * year, so no screen, question or message shows a day of 2029 as if it were this year's. */
function dayWriter(options: Intl.DateTimeFormatOptions): (date: string, year?: "always" | "never") => string {
  const plain = utc(options);
  const withYear = utc({ ...options, year: "numeric" });
  return (date, year) => {
    const [y, m, d] = date.split("-").map(Number);
    const said = year === "always" || (year !== "never" && date.slice(0, 4) !== presentYear());
    return (said ? withYear : plain).format(new Date(Date.UTC(y, m - 1, d)));
  };
}

const writeDay = dayWriter({ weekday: "short", month: "short", day: "numeric" });
/** Whether a moment is at or past the given hour of the person's day, on the person's clock. */
export function isAfternoon(when: Date, fromHour: number): boolean {
  return onTheClock(when).minutes >= fromHour * 60;
}

export type PartOfDay = "morning" | "afternoon" | "evening";

/** The part of the person's day a moment is in, on their clock: the evening from its time on ("17:00"), before it the afternoon from its hour. */
export function partOfDay(when: Date, afternoonFromHour: number, eveningFrom: string): PartOfDay {
  const [hour, minute] = eveningFrom.split(":").map(Number);
  if (onTheClock(when).minutes >= hour * 60 + minute) return "evening";
  return isAfternoon(when, afternoonFromHour) ? "afternoon" : "morning";
}

/** A day as its weekday, month and day, "Tue, Oct 13", with its year when it isn't this year: "Tue, Mar 4, 2031". */
export function day(iso: string | null | undefined): string {
  return iso ? writeDay(clockDay(iso)) : "";
}

/** A day with its year, whatever year it is, "Fri, Jun 1, 2029": for a question about a day that is often years away. */
export function dayWithYear(iso: string | null | undefined): string {
  return iso ? writeDay(clockDay(iso), "always") : "";
}

const writeMonthDay = dayWriter({ month: "short", day: "numeric" });

/** The day of a date, or of a time as the server wrote it on the person's own clock, as a month and a day: "Oct 14", with its
 * year when it isn't this year. */
export function monthDay(iso: string | null | undefined): string {
  return iso ? writeMonthDay(clockDay(iso)) : "";
}

/** The two ends of a range as months and days, the year said once: "Jan 4" and "Jan 8, 2027". */
export function monthDays(first: string, last: string): { start: string; end: string } {
  const sameYear = clockDay(first).slice(0, 4) === clockDay(last).slice(0, 4);
  return { start: sameYear ? writeMonthDay(clockDay(first), "never") : monthDay(first), end: monthDay(last) };
}

/** The same two ends under the names a sentence "from ... to ..." gives them. */
export function rangeOf(first: string, last: string): { from: string; to: string } {
  const { start, end } = monthDays(first, last);
  return { from: start, to: end };
}

const writeLongDay = dayWriter({ weekday: "long", month: "long", day: "numeric" });

/** The day a moment falls on, on the person's own clock, in full words, "Tuesday, October 13", for a heading. */
export function longDay(when: Date): string {
  return writeLongDay(onTheClock(when).date);
}

/** A moment as its day and time on the person's clock: "Wed, Oct 28, 7:37 AM". */
export function dayAndTime(iso: string): string {
  const when = new Date(iso);
  return `${writeDay(onTheClock(when).date)}, ${time(when)}`;
}

/** A moment's time of day on the person's clock: "7:37 AM". */
export function time(when: Date): string {
  return onClock(clockOptions()).format(when);
}

/** The numbers of a moment on the person's clock. */
function clockParts(when: Date): { year: number; month: number; day: number; hour: number; minute: number } {
  const parts = Object.fromEntries(
    onClock({ year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", hourCycle: "h23" })
      .formatToParts(when)
      .map((p) => [p.type, Number(p.value)]),
  );
  return { year: parts.year, month: parts.month, day: parts.day, hour: parts.hour % 24, minute: parts.minute };
}

/** The pieces of a moment on the person's clock: its date as yyyy-mm-dd and the minutes since midnight. */
export function onTheClock(when: Date): { date: string; minutes: number } {
  const c = clockParts(when);
  return { date: `${String(c.year).padStart(4, "0")}-${pad(c.month)}-${pad(c.day)}`, minutes: c.hour * 60 + c.minute };
}

/** A moment as the text a `datetime-local` box takes, on the person's clock. */
export function inputOn(when: Date): string {
  const c = onTheClock(when);
  return `${c.date}T${pad(Math.floor(c.minutes / 60))}:${pad(c.minutes % 60)}`;
}

/** The moment a `datetime-local` box's text is on the person's clock (the other way from `inputOn`), or none when it isn't one. */
export function momentOf(local: string): Date | null {
  const found = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(local);
  if (!found) return null;
  const [y, m, d, h, mi] = found.slice(1).map(Number);
  const wanted = Date.UTC(y, m - 1, d, h, mi);
  let guess = wanted;
  // Two passes settle it, even across a change of clocks: move by how far the clock shown is from the one wanted.
  for (let pass = 0; pass < 2; pass += 1) {
    const c = clockParts(new Date(guess));
    guess += wanted - Date.UTC(c.year, c.month - 1, c.day, c.hour, c.minute);
  }
  return new Date(guess);
}

/** The date of a moment on the person's clock, as yyyy-mm-dd: what "today" is for them. */
export function todayOn(when: Date): string {
  return onTheClock(when).date;
}

/** A time the server wrote as an ISO string, day and time in the reader's locale; empty if it can't be read. */
export function whenText(iso: string | null | undefined): string {
  if (!iso) return "";
  const parsed = new Date(iso.replace(" ", "T"));
  return Number.isNaN(parsed.getTime()) ? "" : dayAndTime(parsed.toISOString());
}

const weekdayFormat = new Intl.DateTimeFormat(undefined, { timeZone: "UTC", weekday: "short" });

/** The date on this computer's clock, as yyyy-mm-dd. */
export function localDate(when: Date): string {
  return `${when.getFullYear()}-${pad(when.getMonth() + 1)}-${pad(when.getDate())}`;
}

/** The day after the person's today, as yyyy-mm-dd: the earliest day a put-off or a hold can name. */
export function tomorrowOn(when: Date): string {
  return addDays(todayOn(when), 1);
}

/** The coming Monday after the person's today, as yyyy-mm-dd: on a Monday it is the Monday a week on, never the day itself. */
export function nextMonday(from: Date): string {
  const today = todayOn(from);
  const [y, m, d] = today.split("-").map(Number);
  const weekdayNow = new Date(Date.UTC(y, m - 1, d)).getUTCDay();
  return addDays(today, (8 - weekdayNow) % 7 || 7);
}

/** How a past day is said in "ready since Tue": the weekday for the last six days, else the month and day ("Oct 6"); empty
 * for today or a day not yet come, since a batch ready today is not a stale one. */
export function sinceDay(iso: string | null | undefined, today: Date): string {
  if (!iso) return "";
  const [y, m, d] = clockDay(iso).split("-").map(Number);
  const then = new Date(Date.UTC(y, m - 1, d));
  const [ty, tm, td] = todayOn(today).split("-").map(Number);
  const ago = Math.round((Date.UTC(ty, tm - 1, td) - then.getTime()) / 86_400_000);
  if (ago <= 0) return "";
  return ago < 7 ? weekdayFormat.format(then) : monthDay(iso);
}

/** The date n days after a yyyy-mm-dd date, as yyyy-mm-dd. */
export function addDays(iso: string, n: number): string {
  const [y, m, d] = clockDay(iso).split("-").map(Number);
  return localDate(new Date(y, m - 1, d + n));
}

/** The time of day exactly as the server wrote it (the person's own clock), in the reader's time format. */
export function wallTime(iso: string): string {
  const found = /T(\d{2}):(\d{2})/.exec(iso);
  return found ? formatter(undefined, clockOptions()).format(new Date(Date.UTC(2000, 0, 1, Number(found[1]), Number(found[2])))) : "";
}

/** Whether a date-time carries an offset ("Z" or "+02:00"), so it is an instant and not a time already on the person's clock. */
const hasOffset = (iso: string): boolean => /T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})$/i.test(iso.trim());

/** The calendar day of a date-time the server wrote, on the person's clock: an instant with an offset is moved to their zone
 * first, a date or a time with no offset is already theirs. */
export function clockDay(iso: string): string {
  const written = writtenDay(iso);
  if (!hasOffset(iso)) return written;
  const parsed = new Date(iso);
  return Number.isNaN(parsed.getTime()) ? written : onTheClock(parsed).date;
}

/** The calendar day a date or date-time is written with, exactly as written and never moved to another zone: for the fields
 * where a day and a time are edited together. */
export function writtenDay(iso: string): string {
  return /^\d{4}-\d{2}-\d{2}/.exec(iso)?.[0] ?? iso;
}

/** The time of day ("HH:MM") a date-time is written with, exactly as written, or "" for a date alone: for the fields where a day
 * and a time are edited together. */
export function writtenTime(iso: string): string {
  return /T(\d{2}:\d{2})/.exec(iso)?.[1] ?? "";
}

/** The time of day of a date-time the server wrote, on the person's clock (an instant with an offset is moved to their zone;
 * one with none is already theirs, as `wallTime` reads it). */
export function clockTime(iso: string): string {
  if (!hasOffset(iso)) return wallTime(iso);
  const parsed = new Date(iso);
  return Number.isNaN(parsed.getTime()) ? wallTime(iso) : time(parsed);
}

/** A time the server wrote, on the person's own clock (a moment with an offset is moved to their zone, a time with none is already
 * theirs): the time alone today, otherwise the day and the time. */
export function wallWhen(iso: string): string {
  const clock = clockTime(iso);
  return clockDay(iso) === todayOn(new Date()) ? clock : `${day(iso)}, ${clock}`;
}

/** Whether an account's pause has no reset to wait for (out of credit): the server writes its end far ahead. A time
 * zone can move that instant onto the previous calendar year, so the check is the instant, not the written year. */
export function noReset(iso: string | null | undefined): boolean {
  if (!iso) return false;
  const parsed = Date.parse(iso);
  if (Number.isNaN(parsed)) return iso.startsWith("9999");
  return parsed >= Date.parse("9998-12-31T00:00:00Z");
}

/** The weekday of a yyyy-mm-dd date, short, in the reader's language. */
export function weekday(iso: string): string {
  const [y, m, d] = clockDay(iso).split("-").map(Number);
  return weekdayFormat.format(new Date(Date.UTC(y, m - 1, d)));
}

const fullDayFormat = new Intl.DateTimeFormat(undefined, { timeZone: "UTC", weekday: "long", year: "numeric", month: "long", day: "numeric" });
const writeMonthDayLong = dayWriter({ month: "long", day: "numeric" });
const monthDayYearFormat = new Intl.DateTimeFormat(undefined, { timeZone: "UTC", month: "long", day: "numeric", year: "numeric" });
const monthYearFormat = new Intl.DateTimeFormat(undefined, { timeZone: "UTC", month: "long", year: "numeric" });

const dateOf = (iso: string): Date => {
  const [y, m, d] = clockDay(iso).split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
};

const weekdayLongFormat = new Intl.DateTimeFormat(undefined, { timeZone: "UTC", weekday: "long" });

/** The weekday of a yyyy-mm-dd date in full, "Wednesday". */
export function weekdayLong(iso: string): string {
  return weekdayLongFormat.format(dateOf(iso));
}

/** A day in full words, "Wednesday, October 28", for a day's heading in a list, with its year when it isn't this year. */
export function dayLong(iso: string): string {
  return writeLongDay(clockDay(iso));
}

/** A day of the coming week, "Fri, Jan 1" or, in full words, "Friday, January 1": near enough that no year is needed, whatever year it is. */
export function nearDay(iso: string, full = false): string {
  return (full ? writeLongDay : writeDay)(clockDay(iso), "never");
}

/** How many days away a day is still told apart by its weekday, month and day alone: about half a year. */
const YEAR_FROM_DAYS = 183;

/** A day as "Fri, Jan 1", with its year only when it is more than about half a year from today: closer than that no other year can be
 * meant, whichever side of New Year it falls on. */
export function soonDay(iso: string | null | undefined): string {
  if (!iso) return "";
  const at = (date: string) => new Date(`${date}T00:00:00Z`).getTime();
  const away = Math.abs(at(clockDay(iso)) - at(onTheClock(new Date()).date)) / 86_400_000;
  return away > YEAR_FROM_DAYS ? dayWithYear(iso) : nearDay(iso);
}

/** A day in full, "Tuesday, October 27, 2026", for the heading of a one-day view. */
export function fullDay(iso: string): string {
  return fullDayFormat.format(dateOf(iso));
}

/** A day as its month and day in full, "October 27", with its year when it isn't this year. */
export function monthDayLong(iso: string): string {
  return writeMonthDayLong(clockDay(iso));
}

/** A day as its month, day and year in full, "November 1, 2026", for the end of a range. */
export function monthDayYear(iso: string): string {
  return monthDayYearFormat.format(dateOf(iso));
}

/** A day as weekday, month and day in short words, "Tue, Nov 3", for a heading on a phone. */
export function shortDay(iso: string): string {
  return writeDay(clockDay(iso));
}

const weekdayDayFormat = new Intl.DateTimeFormat(undefined, { timeZone: "UTC", weekday: "short", day: "numeric" });

/** A day as its short weekday and day of the month, "Sat 14", for a column heading where six days share the width. */
export function weekdayDay(iso: string): string {
  return weekdayDayFormat.format(dateOf(iso));
}

/** The first and last day of a range in short words: "Nov 2" and "6" inside one month, "Nov 30" and "Dec 4" across two; in
 * another year the end says it, once ("Jan 4" and "Jan 8, 2027"). */
export function shortRange(first: string, last: string): { start: string; end: string } {
  const sameMonth = clockDay(first).slice(0, 7) === clockDay(last).slice(0, 7) && clockDay(last).startsWith(presentYear());
  const ends = monthDays(first, last);
  return sameMonth ? { start: ends.start, end: String(dateOf(last).getUTCDate()) } : ends;
}

/** The month of a day with its year, "October 2026", for the heading of a month. */
export function monthYear(iso: string): string {
  return monthYearFormat.format(dateOf(iso));
}

/** The day of the month, as a number, for a cell of a month. */
export function dayOfMonth(iso: string): number {
  return dateOf(iso).getUTCDate();
}

/** A day as a date box shows it, "Oct 28, 2026": the month, the day and the year, in the reader's language. */
export function fieldDay(iso: string | null | undefined, locale?: string): string {
  return iso ? formatter(locale, { month: "short", day: "numeric", year: "numeric" }).format(dateOf(iso)) : "";
}

/** Whether the person's times are written on a 12-hour clock: the setting's when it names one, else their language's. */
export function isClock12(locale?: string): boolean {
  if (timeFormatSetting !== "auto") return timeFormatSetting === "12h";
  if (!locale && languageClock12 !== undefined) return languageClock12;
  return new Intl.DateTimeFormat(locale, { hour: "numeric" }).resolvedOptions().hour12 === true;
}

/** A time of day written as HH:MM, in the reader's own clock (12-hour or 24-hour): "9:30 AM" or "09:30". */
export function timeOfDay(hhmm: string | null | undefined, locale?: string): string {
  const found = /^(\d{2}):(\d{2})/.exec(hhmm ?? "");
  return found ? formatter(locale, clockOptions(!locale)).format(new Date(Date.UTC(2000, 0, 1, Number(found[1]), Number(found[2])))) : "";
}
