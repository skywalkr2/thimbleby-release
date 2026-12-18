// The underlined tab strip with counts that sits under a screen's title (design 7.12). It switches what one list shows, so each
// tab is a toggle button that says which is on; the count is in words for a screen reader. Tabs that switch panes inside a record
// are a different thing (a tab list), and neither is the main navigation.
import styles from "./TabStrip.module.css";
import { COUNT_MAX, countText } from "../lib/counts";

export interface TabOption<T extends string> {
  value: T;
  label: string;
  count?: number | string;
  /** What the count says in words, for the screen reader ("3 waiting"). */
  countWords?: string;
  /** A note beside the label for what is new in the tab ("1 new"), read out in full by a screen reader; never colour alone. */
  note?: string;
}

export function TabStrip<T extends string>(props: { label: string; options: TabOption<T>[]; value: T; onChange: (value: T) => void; className?: string }) {
  return (
    <div role="group" aria-label={props.label} className={[styles.strip, props.className ?? ""].filter(Boolean).join(" ")}>
      {props.options.map((o) => (
        <button
          key={o.value}
          type="button"
          className={styles.tab}
          aria-pressed={props.value === o.value}
          aria-label={
            (o.count !== undefined && (o.countWords || (typeof o.count === "number" && o.count > COUNT_MAX))) || o.note
              ? [o.label, o.count !== undefined && (o.countWords || (typeof o.count === "number" && o.count > COUNT_MAX)) ? (o.countWords ?? o.count) : null, o.note].filter((x) => x !== null && x !== undefined).join(", ")
              : undefined
          }
          onClick={() => props.onChange(o.value)}
        >
          {o.label}
          {o.count !== undefined && " "}
          {o.count !== undefined && (
            <span className={styles.count} aria-hidden={o.countWords ? "true" : undefined}>
              {typeof o.count === "number" ? countText(o.count) : o.count}
            </span>
          )}
          {o.note && (
            <>
              {" "}
              <span className={styles.count} aria-hidden="true">
                {o.note}
              </span>
            </>
          )}
        </button>
      ))}
    </div>
  );
}
