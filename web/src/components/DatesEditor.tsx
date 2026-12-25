// A person's named dates on the personal side (design 6.34, 7.9): each is a Birthday, an Anniversary or another name, a month, a day
// and a year that may be left out, all picked from lists. One component and one set of helpers serve every place that edits them (a
// side's People section, a person's own page and the add and edit person panel), so the lines, their words and the check that a line
// is whole are the same everywhere. The component holds nothing: the caller keeps the lines and saves them.
import { day as dayText } from "../lib/dates";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { FieldGroup } from "../ui/FormField";
import { Select } from "../ui/Select";
import styles from "./SidePeople.module.css";

/** One named date as the form holds it: the name is Birthday, Anniversary or Another (with its own words), the rest are list picks. */
export type DateLine = { kind: "birthday" | "anniversary" | "other"; custom: string; month: string; day: string; year: string; next?: string };
/** One named date as the server holds it. */
export type HeldDate = { name: string; month: number; day: number; year?: number | null; next_on?: string | null };
type Words = (key: string, vars?: Record<string, string | number>) => string;

const MONTHS = Array.from({ length: 12 }, (_, i) => i + 1);
const FIRST_YEAR = 1900;
/** The most days a month has, counting 29 February (a yearly date may fall on it). */
const daysIn = (month: number) => (month === 2 ? 29 : [4, 6, 9, 11].includes(month) ? 30 : 31);
export const blankDate = (): DateLine => ({ kind: "birthday", custom: "", month: "", day: "", year: "" });
const untouched = (d: DateLine) => !d.month && !d.day && !d.year && !d.custom.trim();

/** The lines for the dates a person holds. */
export function dateLines(held: readonly HeldDate[], t: Words): DateLine[] {
  return held.map((d): DateLine => {
    const kind = d.name === t("side.dates.birthday") ? "birthday" : d.name === t("side.dates.anniversary") ? "anniversary" : "other";
    return { kind, custom: kind === "other" ? d.name : "", month: String(d.month), day: String(d.day), year: d.year ? String(d.year) : "", ...(d.next_on ? { next: d.next_on } : {}) };
  });
}

/** The dates to send for the lines, and the index (among the lines) of the first one left half done, or -1. A line with nothing in it
 * is left out; one with a month or a day or a year but not a name, month and day is half done. */
export function readDates(lines: readonly DateLine[], t: Words): { next: HeldDate[]; bad: number } {
  const named = (d: DateLine) => (d.kind === "birthday" ? t("side.dates.birthday") : d.kind === "anniversary" ? t("side.dates.anniversary") : d.custom.trim());
  const used = lines.filter((d) => !untouched(d));
  const bad = used.findIndex((d) => !named(d) || !d.month || !d.day);
  return {
    next: used.map((d) => ({ name: named(d), month: Number(d.month), day: Number(d.day), year: d.year ? Number(d.year) : null })),
    bad: bad >= 0 ? lines.indexOf(used[bad]) : -1,
  };
}

/** The dates as held, in the shape `readDates` gives, so the two compare. */
export const heldDates = (held: readonly HeldDate[]): HeldDate[] => held.map((d) => ({ name: d.name, month: d.month, day: d.day, year: d.year ?? null }));

export function DatesEditor(props: {
  /** The prefix of the ids; line n's name list is `${idPrefix}-date-${n}`. */
  idPrefix: string;
  dates: DateLine[];
  onChange: (next: DateLine[]) => void;
  /** The line left half done, if any, marked and explained. */
  problem: number | null;
}) {
  const { t } = useWords();
  const { dates, idPrefix: ids, problem } = props;
  const thisYear = new Date().getFullYear();
  // A change to the month or the day takes the "next on" day away: it was worked out for the day that was saved.
  const setDate = (i: number, over: Partial<DateLine>) =>
    props.onChange(dates.map((d, at) => (at === i ? { ...d, ...over, ...("month" in over || "day" in over ? { next: undefined } : {}) } : d)));
  // While a new date is being filled in, there is no second "Add a date" beside it.
  const adding = dates.length > 0 && untouched(dates[dates.length - 1]);
  return (
    <FieldGroup label={t("side.dates.title")} data-dates-editor="">
      {dates.map((d, i) => {
        const n = i + 1;
        const month = Number(d.month);
        const held = d.year ? Number(d.year) : null;
        const years = Array.from({ length: thisYear - FIRST_YEAR + 1 }, (_, k) => thisYear - k);
        if (held && !years.includes(held)) years.push(held);
        const name = d.kind === "birthday" ? t("side.dates.birthday") : d.kind === "anniversary" ? t("side.dates.anniversary") : d.custom.trim();
        return (
          <div key={i} className={styles.dateRow}>
            <div className={styles.dateLine} aria-invalid={problem === i || undefined}>
              <span className={styles.dateKind}>
                <Select id={`${ids}-date-${i}`} aria-label={t("side.dates.name", { number: n })} value={d.kind} onChange={(e) => setDate(i, { kind: e.target.value as DateLine["kind"] })}>
                  <option value="birthday">{t("side.dates.birthday")}</option>
                  <option value="anniversary">{t("side.dates.anniversary")}</option>
                  <option value="other">{t("side.dates.other")}</option>
                </Select>
              </span>
              {d.kind === "other" && (
                <input className={styles.dateName} type="text" value={d.custom} maxLength={80} autoComplete="off" aria-label={t("side.dates.name_other", { number: n })} onChange={(e) => setDate(i, { custom: e.target.value })} />
              )}
              <span className={styles.dateMonth}>
                <Select aria-label={t("side.dates.month", { number: n })} value={d.month} onChange={(e) => setDate(i, { month: e.target.value, day: e.target.value && Number(d.day) > daysIn(Number(e.target.value)) ? "" : d.day })}>
                  <option value="">{t("side.dates.month_placeholder")}</option>
                  {MONTHS.map((m) => (
                    <option key={m} value={String(m)}>
                      {t(`side.dates.month.${m}`)}
                    </option>
                  ))}
                </Select>
              </span>
              <span className={styles.dateDay}>
                <Select aria-label={t("side.dates.day", { number: n })} value={d.day} onChange={(e) => setDate(i, { day: e.target.value })}>
                  <option value="">{t("side.dates.day_placeholder")}</option>
                  {Array.from({ length: month ? daysIn(month) : 31 }, (_, k) => k + 1).map((k) => (
                    <option key={k} value={String(k)}>
                      {k}
                    </option>
                  ))}
                </Select>
              </span>
              <span className={styles.dateYear}>
                <Select aria-label={t("side.dates.year", { number: n })} value={d.year} onChange={(e) => setDate(i, { year: e.target.value })}>
                  <option value="">{t("side.dates.year_none")}</option>
                  {years.map((y) => (
                    <option key={y} value={String(y)}>
                      {y}
                    </option>
                  ))}
                </Select>
              </span>
              <Button size="sm" aria-label={t("side.dates.remove")} onClick={() => props.onChange(dates.filter((_, at) => at !== i))}>
                {t("side.people.remove_short")}
              </Button>
            </div>
            {d.next && name && <p className="hint">{t("side.dates.next", { name, when: dayText(d.next) })}</p>}
            {problem === i && (
              <p className="hint" role="alert">
                {t("side.dates.incomplete", { number: n })}
              </p>
            )}
          </div>
        );
      })}
      {!adding && (
        <div>
          <Button size="sm" onClick={() => props.onChange([...dates, blankDate()])}>
            {t("side.dates.add")}
          </Button>
        </div>
      )}
    </FieldGroup>
  );
}
