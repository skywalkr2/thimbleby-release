// The label over a group of rows (design 7.12, "Type"): 11px, uppercase, spaced, in the muted color, with the count in a pill.
// It is a heading (`h3` unless the caller says another level), so a screen reader walks the groups. The count is drawn for the
// eye and left out of the heading's name: the list itself says how many rows it holds. `tone="danger"` is for a group of
// things that are late or failing; the word says it too, so the color is never the only sign.
import type { ElementType, HTMLAttributes, ReactNode } from "react";
import { countText } from "../lib/counts";
import styles from "./GroupLabel.module.css";

export interface GroupLabelProps extends HTMLAttributes<HTMLElement> {
  children: ReactNode;
  /** How many rows the group holds, drawn in a pill after the words ("999+" above 999). Left out when it is 0 or not given. */
  count?: number;
  tone?: "plain" | "danger";
  /** Words after the label that are not part of its name, written as they are (not in capitals): "2 of 6 done". */
  meta?: ReactNode;
  /** Written as a sentence, not in capitals: for a heading that stands over a card of its own with a button beside it. */
  sentence?: boolean;
  /** The element drawn: a heading by default. */
  as?: ElementType;
}

export function GroupLabel(props: GroupLabelProps) {
  const { children, count, meta, tone = "plain", sentence, as: Tag = "h3", className, ...rest } = props;
  return (
    <Tag {...rest} data-group-label="" data-tone={tone} data-case={sentence ? "sentence" : undefined} className={[styles.label, className ?? ""].filter(Boolean).join(" ")}>
      <span className={styles.words}>{children}</span>
      {count ? (
        <span className={styles.count} aria-hidden="true" data-group-count="">
          {countText(count)}
        </span>
      ) : null}
      {meta ? (
        <span className={styles.meta} data-group-meta="">
          {meta}
        </span>
      ) : null}
    </Tag>
  );
}
