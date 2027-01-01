// A list of what a record is (design 7.12, 7.14): a muted label of one fixed width, its value, and rows 36px high, with no field
// shown twice. A `Definition` holds one `dt` and its `dd`. `inline` is the compact form for a card, "label: value" side by side,
// that wraps. Below 640px the label goes above its value.
import type { HTMLAttributes, ReactNode, Ref } from "react";
import { useWords } from "../lib/wording";
import { Button } from "./Button";
import styles from "./DefinitionList.module.css";

export function DefinitionList(props: HTMLAttributes<HTMLDListElement> & { inline?: boolean }) {
  const { inline, className, ...rest } = props;
  return <dl {...rest} data-definition-list="" className={[styles.list, inline ? styles.inline : "", className ?? ""].filter(Boolean).join(" ")} />;
}

export function Definition(props: HTMLAttributes<HTMLDivElement>) {
  const { className, ...rest } = props;
  return <div {...rest} data-definition="" className={[styles.item, className ?? ""].filter(Boolean).join(" ")} />;
}

/** A value with what follows it: its Change stands at the right edge of the row, on the value's first line whatever the value's
 * length, and a control that Change opened (a list, a form) goes under the value over the row's whole width. */
export function ValueLine(props: { children: ReactNode; after: ReactNode }) {
  return (
    <div className={styles.valueLine} data-value-line="">
      <div>{props.children}</div>
      {props.after}
    </div>
  );
}

/** The one "Change" of a detail: a quiet word at the end of its row. `label` says what it changes to a screen reader. */
export function ChangeButton(props: { label: string; onClick: () => void; disabled?: boolean; ref?: Ref<HTMLButtonElement> }) {
  const { t } = useWords();
  return (
    <Button ref={props.ref} variant="quiet" size="sm" data-change="" aria-label={props.label} disabled={props.disabled} onClick={props.onClick}>
      {t("record.change")}
    </Button>
  );
}
