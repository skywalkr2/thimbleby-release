// The one place text a person reads is made readable. Three kinds of text are treated apart (design 7.0):
// - what the app or the assistant wrote: a date or a moment written as numbers is a day (and a time on the person's own clock), a
//   record id is the record's name, and a text that is only data (a list or a map instead of a sentence) is never shown as it is;
// - what a person or a message wrote: shown as written;
// - the exact words quoted from a message: shown as written, so they can be checked against it.
// A to-do's title is of the first kind for its dates (title-dates.ts). The wording sheet's own `{name}` values pass through here too
// (`format` in wording.tsx), all but the ones that hold somebody's own words. Display only: the stored text is never changed, and an
// edit box keeps the words as they were written.
import { day, wallTime, whenText } from "./dates";

/** A date, or a date with a time of day, written as year-month-day: "2026-11-02", "2026-10-28T15:07:36Z", "2026-10-29 10:00". It
 * stands alone: one inside a file's name, an order number or an address ("scan-2026-11-02.pdf", "NL-2026-03-04") is part of a name. */
const ISO = /(?<![\p{L}\p{N}_/\\-]|[\p{L}\p{N}][.:#])(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?(?![\p{L}\p{N}_/\\-]|\.[\p{L}\p{N}])/gu;

/** Every date and moment in a text written as words: "Mon, Nov 2", "Wed, Oct 28, 8:07 AM". A time with a zone is moved to the
 * person's own clock; one without is already on it. A date that isn't a real day is left as written. */
export function plainDates(text: string): string {
  if (!/\d{4}-\d{2}-\d{2}/.test(text)) return text;
  return text.replace(ISO, (found, y: string, m: string, d: string, hh?: string, mm?: string, zone?: string) => {
    const real = new Date(Number(y), Number(m) - 1, Number(d));
    if (real.getMonth() !== Number(m) - 1 || real.getDate() !== Number(d)) return found;
    const date = `${y}-${m}-${d}`;
    if (hh === undefined) return day(date);
    if (zone) return whenText(found.replace(" ", "T")) || day(date);
    return `${day(date)}, ${wallTime(`${date}T${hh}:${mm}`)}`;
  });
}

/** Whether a text is only data: a JSON list or map (whole, or cut short), with nothing a person wrote in front of it. */
export function isData(text: string): boolean {
  const trimmed = text.trim();
  if (!/^[[{]/.test(trimmed)) return false;
  try {
    const parsed: unknown = JSON.parse(trimmed);
    return typeof parsed === "object" && parsed !== null;
  } catch {
    // A map or list cut short, or flattened by the screen's own rendering, is data as well: it opens on a quoted key.
    return /^[[{]\s*[[{]?\s*"[\w ]+"\s*:/.test(trimmed);
  }
}

/** A text for the screen: its dates as words. Text that is only data is nothing (`""`): the caller says what it would
 * have said instead. */
export function plain(text: string | null | undefined): string {
  if (!text) return "";
  return isData(text) ? "" : plainDates(text);
}

/** The letters the app's own record ids start with (a to-do, a person, a project and the like). Any other capitals with a hyphen and
 * a number (an invoice, a gate, "COVID-19") are somebody's own words. */
export const RECORD_PREFIXES = "PRJ|PER|ORG|TEAM|ACT|SRC|REQ|CS|FACT|RULE|EVT|FILE|NOTE|LES|RUN|SER|LIST|ROUTE|GLOSS|STYLE|WEEK|TXT|Q";
const ID_IN_TEXT = new RegExp(`(?<![\\w-])(?:${RECORD_PREFIXES})-[1-9][0-9]*(?![\\w-])`, "g");

/** The words of a text that are shaped as one of the app's own record ids, each once: what a screen looks up before it names them. */
export function idsIn(text: string): string[] {
  return [...new Set(text.match(ID_IN_TEXT) ?? [])];
}

/** A line that is a piece of a data dump: a bracket or brace, a quoted key, or the dump's own "(none)". */
const DUMP_LINE = /^\s*(?:[}\]],?\s*$|[[{]\s*$|[[{]\s*["{[]|"[^"]*"\s*:|\(none\)\s*$)/;

/** A text the assistant wrote, as words: the id of a record that is found is its name (`name` finds it from the id) and an id of none
 * is left as written; a line of a data dump is left out; dates are words. Never for what a person or a message wrote. The stored
 * text is never changed. */
export function plainText(text: string | null | undefined, name: (id: string) => string | undefined): string {
  if (!text) return "";
  const lines = text.split("\n").filter((line) => !DUMP_LINE.test(line));
  const joined = lines.join("\n").trim();
  if (!joined || isData(joined)) return "";
  return plainDates(joined.replace(ID_IN_TEXT, (found) => name(found) ?? found));
}
