// A to-do's title as the screen shows it: a date written out in the title as year-month-day is not shown raw. When the row's
// own meta line already says the due day, the title drops the phrase; otherwise the date reads as a day ("by Mon, Nov 2").
// This is a display rule only: the stored text is never changed.
import { clockDay, day } from "./dates";
import { isData, plainDates } from "./read";
import sheet from "../wording/en.json";

/** A date at the very end of a title, with the word that led to it: what the row's own meta line may already say. */
const ENDS_ON = /(?:^|\s)(?:(?:by|on|before|until)\s+)?(\d{4}-\d{2}-\d{2})([\s.!?]*)$/i;

/** The text of a title for the screen. `due` is the due day the row's meta line already shows, when it shows one. */
export function plainTitle(text: string, due?: string | null): string {
  // A title that is only data (a list or a map written where words belong) is no title: nothing is shown in its place.
  if (isData(text)) return "";
  const last = due ? ENDS_ON.exec(text) : null;
  if (last && clockDay(due!) === last[1]) {
    const kept = text.slice(0, last.index).trimEnd();
    if (kept) return plainDates(`${kept}${last[2].trim()}`);
  }
  return plainDates(text);
}

const NAMES = ["en", undefined].flatMap((locale) =>
  (["long", "short"] as const).map((style) => ({
    month: (m: number) => new Intl.DateTimeFormat(locale, { timeZone: "UTC", month: style }).format(new Date(Date.UTC(2024, m - 1, 1))),
    weekday: (at: Date) => new Intl.DateTimeFormat(locale, { timeZone: "UTC", weekday: style }).format(at),
  })),
);
const plain = (word: string) => word.replace(/\.$/, "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Every way a text writes one day: "2027-01-02", "01/02/2027" (whichever of the two comes first), "Sat, Jan 2, 2027", and, unless its
 * year has to be there, "2 January". */
function dayForms(iso: string, withYear = false): string {
  const [y, m, d] = clockDay(iso).split("-").map(Number);
  const at = new Date(Date.UTC(y, m - 1, d));
  const months = [...new Set(NAMES.map((n) => plain(n.month(m))))].join("|");
  const weekdays = [...new Set(NAMES.map((n) => plain(n.weekday(at))))].join("|");
  const [month, date] = [`0?${m}`, `0?${d}`];
  const year = `(?:${y}|${String(y).slice(2)})`;
  const numbers = [`${month}([/.-])${date}`, `${date}([/.-])${month}`].map((s, i) => `${s}\\${i + 1}${year}`);
  const named = [`(?:${months})\\.?\\s+${date}(?:st|nd|rd|th)?`, `${date}(?:st|nd|rd|th)?\\s+(?:${months})\\.?`].map((s) => `(?:(?:${weekdays})\\.?,?\\s+)?${s}(?:,?\\s+${y})${withYear ? "" : "?"}`);
  return [...numbers, `${y}-0?${m}-0?${d}`, ...named].join("|");
}

/** Whether a text says a day itself, in any of the ways a day is written. One whose year the screen would say (`written`, how the
 * screen writes the day: a day of another year, as `day` does) is only said by words that give the year. */
export function saysDay(text: string, iso: string | null | undefined, written: (iso: string) => string = day): boolean {
  return !!iso && new RegExp(`(?<![\\p{L}\\p{N}])(?:${dayForms(iso, written(iso).includes(clockDay(iso).slice(0, 4)))})(?![\\p{L}\\p{N}])`, "iu").test(text);
}

/** A text without a day at its very end, for a row that says the day in a place of its own ("Payment date 01/02/2027" is "Payment
 * date"). A day the words before it lean on ("open until Jan 2") stays, and so does a text that is nothing but the day. */
export function withoutDay(text: string, iso: string | null | undefined): string {
  if (!iso) return text;
  const found = new RegExp(`(?:\\s+(?:by|on|for))?[\\s:,–—-]+(?:${dayForms(iso)})[\\s.!?]*$`, "iu").exec(text);
  const kept = found ? text.slice(0, found.index).trimEnd() : "";
  return kept && !/\b(?:until|till|to|before|after|from|since|and|or|is|was)$/i.test(kept) ? kept : text;
}

/** The short forms a full stop follows without ending a sentence ("Dr.", "St.", "No."), from the wording sheet. */
const SHORT_FORMS = new Set(sheet["title.short_forms"].split("|").map((w) => w.toLowerCase()));

/** The first sentence of a text: up to the first stop that ends one. A stop after a short form ("Dr.") or a single letter ("P.O.")
 * doesn't. The whole text when nothing ends before it does. */
function firstSentence(text: string): string {
  for (const stop of text.matchAll(/[.!?](?=\s+[\p{Lu}“"'(])/gu)) {
    const before = /([\p{L}.]+)$/u.exec(text.slice(0, stop.index))?.[1] ?? "";
    const word = before.slice(before.lastIndexOf(".") + 1);
    if (stop[0] === "." && (/^\p{L}$/u.test(word) || SHORT_FORMS.has(word.toLowerCase()) || SHORT_FORMS.has(before.toLowerCase()))) continue;
    return text.slice(0, stop.index + 1);
  }
  return text;
}

// How many words a title holds before it is cut (`ui.title_words`); set from the runtime configuration when the app starts.
let baseWords = 12;

export function setTitleWords(words: number | null | undefined): void {
  if (words && words > 0) baseWords = Math.floor(words);
}

/** Punctuation that was doubled where words were joined: a full stop before a comma, or two stops in a row. */
function tidy(text: string): string {
  return text
    .replace(/([.!?])\s*([,;:])/g, "$2")
    .replace(/\.{2,}(?!\.)/g, (found) => (found.length === 2 ? "." : found))
    .replace(/([,;:])\1+/g, "$1")
    .replace(/\s{2,}/g, " ")
    .trim();
}

/** A title for a row (design 7.7, "Titles are short"): a to-do's words as `plainTitle` writes them, then the first sentence
 * when it fits and says enough, else the first words cut at a word, never in the middle of one. An ellipsis says that words were
 * left out. A date the row's own meta already says (`due`) is left out of the words, so a day is said once. The stored text is
 * never changed. `lines` is how many lines the row gives the title: it holds that many times `ui.title_words` words. */
export function shortTitle(text: string, due?: string | null, lines = 1): string {
  const titleWords = baseWords * lines;
  let whole = tidy(plainTitle(text, due));
  const count = (s: string) => s.split(/\s+/).filter(Boolean).length;
  // A run of letters with no space in it (an address, a pasted code) counts for its length, not as one word.
  const maxChars = titleWords * 12;
  if (whole.length > maxChars && count(whole) <= titleWords) {
    return `${whole.slice(0, maxChars).replace(/\s+\S*$/, (tail) => (tail.length < 20 ? "" : tail)).replace(/[\s.,;:!?-]+$/, "")}…`;
  }
  if (count(whole) <= titleWords) return whole;
  whole = whole.length > maxChars * 3 ? whole.slice(0, maxChars * 3) : whole;
  // The first sentence, when it fits and says enough on its own to know the item by: at least half the words a title holds.
  const first = firstSentence(whole);
  if (first !== whole && count(first) <= titleWords && count(first) >= titleWords / 2) return `${first.replace(/[\s.,;:!?-]+$/, "")}…`;
  let cut = whole.split(/\s+/).slice(0, titleWords).join(" ");
  if (cut.length > maxChars) cut = cut.slice(0, maxChars);
  return `${cut.replace(/[\s.,;:!?-]+$/, "")}…`;
}

/** The words the person answers on a row (a decision, a question, the item they are asked to drop, close, move or give an owner): whole and wrapped up to a character bound (20
 * characters for each of `ui.title_words`, 240 by default; how many lines that takes depends on the window's width), else cut as a
 * short title, so a pasted wall of text never takes the screen. The whole title is on the line's opened view. */
export function answerTitle(text: string, due?: string | null): string {
  const whole = fullTitle(text, due);
  return whole.length <= baseWords * 20 ? whole : shortTitle(text, due);
}

/** The words of a sentence that is read as one: its first whole sentence, wrapped and never stopped halfway. Only a sentence too
 * long for the screen to hold (as long as three of a row's titles) is cut, at a word. */
export function sentenceWords(text: string, due?: string | null): string {
  const first = firstSentence(fullTitle(text, due));
  return first.length <= baseWords * 36 ? first : shortTitle(first, due, 3);
}

/** Whether two texts say the same in much the same words: most words of the shorter one stand in the other, and `b` adds no number
 * (a day, an amount) that `a` leaves out. */
export function sameWords(a: string, b: string): boolean {
  const words = (text: string) => new Set(text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []);
  if ([...words(b)].some((w) => /\p{N}/u.test(w) && !words(a).has(w))) return false;
  const [short, long] = [words(a), words(b)].sort((x, y) => x.size - y.size);
  return short.size === 0 || [...short].filter((w) => long.has(w)).length >= short.size * 0.7;
}

/** A title for a row that is cut by its own box and not by counting words (the reviewer's rule: two lines, then an ellipsis, the
 * whole text on hover and focus). Its words are as `plainTitle` writes them, with doubled punctuation tidied; nothing is dropped. */
export function fullTitle(text: string, due?: string | null): string {
  return tidy(plainTitle(text, due));
}

/** A short title that isn't stopped halfway: when `shortTitle` had to cut the words, the title keeps whole what comes before the
 * last break the text itself makes. Before a dash or a bar stands a name, and it reads as one ("Shipped: Wizards of The Coast -
 * Magic: …" is "Shipped: Wizards of The Coast"); after a comma the sentence went on, so an ellipsis says so. A comma inside a date
 * ("Mon, Nov 2") is no break. With no break to stop at, the cut stays. `lines` is as for `shortTitle`. */
export function wholeShortTitle(text: string, due?: string | null, lines = 1): string {
  const short = shortTitle(text, due, lines);
  if (!short.endsWith("…")) return short;
  const kept = short.slice(0, -1).trimEnd();
  // A whole sentence is no cut to move back from.
  if (firstSentence(fullTitle(text, due)).replace(/[\s.,;:!?-]+$/, "") === kept) return short;
  // The cut fell on a break of the text's own: what is before it is whole already.
  const whole = fullTitle(text, due);
  if (whole.startsWith(kept) && /^\s[-–—|]\s/.test(whole.slice(kept.length))) return kept;
  const breaks = [...kept.matchAll(/\s[-–—|]\s|,\s(?!\p{Lu}\p{L}+ \d|\d)/gu)];
  const last = breaks[breaks.length - 1];
  if (!last || last.index === undefined || last.index < 10) return short;
  return `${kept.slice(0, last.index).replace(/[\s.,;:!?-]+$/, "")}${last[0].startsWith(",") ? "…" : ""}`;
}
