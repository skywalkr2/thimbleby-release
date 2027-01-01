// What the Schedule's Showing control holds (design 7.7): each calendar the person reads, by name, with a tick box in its color, when there
// is more than one; and each kind of thing in view that is in no calendar (saved days, target days, finished to-dos, other people's). A row
// shows or hides its entries in every view. Hidden is said in words as well as by the mark, so nothing is told by color alone. The choice is
// remembered on this browser, as the view is.
import { useState } from "react";
import { useWords } from "../lib/wording";
import { Icon } from "../ui/Icon";
import type { Calendars, Entry } from "./ScheduleEntry";
import styles from "./Schedule.module.css";

type T = ReturnType<typeof useWords>["t"];
/** One thing Showing can hide: a calendar, or a kind of thing that is in none. */
export type Choice = NonNullable<Calendars["list"]>[number];

const KEY = "cockpit:schedule:hidden-calendars";

function stored(): Set<string> {
  try {
    const found: unknown = JSON.parse(window.localStorage.getItem(KEY) ?? "[]");
    return new Set(Array.isArray(found) ? found.filter((x): x is string => typeof x === "string") : []);
  } catch {
    return new Set();
  }
}

/** What Showing can hide besides a calendar, each with the id it is remembered by. */
const KINDS = ["saved", "target", "done", "others"] as const;
export const kindChoice = (kind: (typeof KINDS)[number]): string => `kind:${kind}`;

/** The choices in Showing an entry that is in no calendar falls under: saved days, target days, finished to-dos and other people's. */
export function kindsOf(entry: Entry): string[] {
  if (entry.kind === "fact") return [kindChoice("saved")];
  if (entry.kind === "target") return [kindChoice("target")];
  if (entry.kind !== "due") return [];
  return [...(entry.state === "done" ? [kindChoice("done")] : []), ...((entry.whose ?? []).length > 0 ? [kindChoice("others")] : [])];
}

/** The choices of kinds the entries in view give, in one order; a kind with nothing in view is not offered. */
export function kindChoices(entries: readonly Entry[], t: T): Choice[] {
  const held = new Set(entries.flatMap(kindsOf));
  return KINDS.map(kindChoice).filter((id) => held.has(id)).map((id) => ({ id, name: t(`schedule.showing.${id}`), color: null }));
}

/** The calendars and kinds the person hid on this screen, remembered on this browser. */
export function useHiddenCalendars(): [Set<string>, (id: string) => void] {
  const [hidden, setHidden] = useState<Set<string>>(stored);
  const toggle = (id: string) =>
    setHidden((was) => {
      const next = new Set(was);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      try {
        window.localStorage.setItem(KEY, JSON.stringify([...next]));
      } catch {
        // Storage can be blocked; the choice then lasts until the page is closed.
      }
      return next;
    });
  return [hidden, toggle];
}

/** One calendar's row: a tick box in its color and its name, which shows or hides its entries. */
export function Toggle(props: { calendar: Choice; off: boolean; onToggle: (id: string) => void }) {
  const { t } = useWords();
  const { calendar, off } = props;
  return (
    <button type="button" className={styles.legendButton} aria-pressed={!off} data-calendar={calendar.id} onClick={() => props.onToggle(calendar.id)} title={calendar.name}>
      <span className={styles.tick} data-color={calendar.color ?? undefined} data-hidden={off ? "" : undefined} aria-hidden="true">
        {!off && <Icon name="check" size={12} />}
      </span>
      <span className={styles.legendName}>{calendar.name}</span>
      {off && <span className={styles.legendHidden}>{t("schedule.legend.hidden")}</span>}
    </button>
  );
}

/** What can be shown or hidden: the calendars when there is more than one, and each kind in view; nothing when neither. */
export function choicesOf(calendars: Calendars, kinds: readonly Choice[]): { calendars: Choice[]; kinds: Choice[]; all: Choice[] } {
  const list = calendars.list ?? [];
  const named = list.length > 1 ? list : [];
  return { calendars: named, kinds: [...kinds], all: [...named, ...kinds] };
}

/** The lists of Showing, each under its own caption: the calendars, then what is in no calendar. The menu and the phone's Filter sheet
 * hold the same. */
export function ScheduleLegend(props: { calendars: Calendars; kinds: readonly Choice[]; hidden: Set<string>; onToggle: (id: string) => void }) {
  const { t } = useWords();
  const choices = choicesOf(props.calendars, props.kinds);
  const list = (id: string, caption: string, held: Choice[]) =>
    held.length > 0 && (
      <section aria-labelledby={id}>
        <p className={styles.sheetCaption} id={id}>
          {caption}
        </p>
        <ul className={styles.legendRows} aria-labelledby={id} data-schedule-legend="">
          {held.map((choice) => (
            <li key={choice.id}>
              <Toggle calendar={choice} off={props.hidden.has(choice.id)} onToggle={props.onToggle} />
            </li>
          ))}
        </ul>
      </section>
    );
  return (
    <div className={styles.showingBody}>
      {list("schedule-showing-calendars", t("schedule.legend.label"), choices.calendars)}
      {list("schedule-showing-kinds", t("schedule.showing.kinds"), choices.kinds)}
    </div>
  );
}
