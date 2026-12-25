// Several rows of one kind kept under one row (design 7.7): the row says how many there are, and a press on it, or Enter while it has
// the cursor, opens them in place under it, each a row of its own; the same press closes them. The rows are not drawn while closed.
// It is an item of a list, and the rows under it are the items of a list inside it. The caller keeps whether it is open.
import { useId, useRef, type MouseEvent, type ReactNode } from "react";
import { useRowKeys } from "../lib/keys";
import { Button } from "./Button";
import { Row } from "./Row";
import { InRowActions } from "./rowContext";
import styles from "./RowFold.module.css";

export interface RowFoldProps {
  /** What the row is told apart by in the page (`data-row-fold`). */
  name: string;
  /** The row's words: how many there are, and of what. */
  title: string;
  /** What stands before the words (the row's type) and after them (a tag). */
  before?: ReactNode;
  after?: ReactNode;
  lead?: ReactNode;
  meta?: ReactNode;
  open: boolean;
  onToggle: () => void;
  /** The button's words while closed and while open. */
  show: string;
  hide: string;
  /** The row's button is the screen's one filled button. */
  filled?: boolean;
  /** The state the row is tinted with, as the rows around it are (`data-state`). */
  tint?: string;
  /** The rows, as list items. */
  children: ReactNode;
}

export function RowFold(props: RowFoldProps) {
  const { open, onToggle } = props;
  const id = useId();
  const ref = useRef<HTMLDivElement>(null);
  useRowKeys(ref, { toggle: onToggle, primary: onToggle });
  const onClick = (event: MouseEvent) => {
    if (!(event.target as HTMLElement).closest("button, a")) onToggle();
  };
  return (
    <li className={styles.fold}>
      <Row
        as="div"
        ref={ref}
        role="group"
        aria-label={props.title}
        data-row-fold={props.name}
        data-state={props.tint}
        lead={props.lead}
        title={
          <>
            {props.before}
            <span id={`${id}-title`}>{props.title}</span>
            {props.after}
          </>
        }
        meta={props.meta}
        primary={
          <InRowActions.Provider value={!props.filled}>
            <Button size="sm" variant="primary" data-key="primary" aria-expanded={open} aria-controls={open ? id : undefined} aria-describedby={`${id}-title`} onClick={onToggle}>
              {open ? props.hide : props.show}
            </Button>
          </InRowActions.Provider>
        }
        onClick={onClick}
      />
      {open && (
        <ul id={id} className={styles.rows} aria-labelledby={`${id}-title`}>
          {props.children}
        </ul>
      )}
    </li>
  );
}
