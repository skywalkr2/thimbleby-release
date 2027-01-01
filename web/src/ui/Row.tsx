// A list row (design 7.14): a leading slot, then the title with one meta line, then the actions at the right edge.
// The leading slot is always there and always 24px wide (`lead`: a round check box, an icon, a side or calendar dot, or nothing),
// so every title in a list starts on one edge whatever its row holds. A mark the group heading does not already say (`pill`)
// stands after the title's words, never before them, so it can't move them. A row's actions are never solid: the one
// primary draws as an outline. On a phone the actions go under the words and the menu ("..."), when there is one, sits at the
// row's top right. The row the cursor is on has a soft fill and a bar at its left edge. `clamp` keeps a title to
// two lines for a compact list; `oneLine` keeps the meta to one line, cut with an ellipsis. `data-row` puts it in the keyboard
// loop. Rows are separated by hairlines, never cards.
// A row that opens its own page puts `data-row-link` on its title's link: the link is stretched over the whole row, so a click anywhere on
// the row opens it and the keyboard reaches one link; the row's own buttons and menu stay above it and keep their action.
// A row that opens something under it is an ExpandableRow: its title is a button (`expand`) that says whether the body is open
// (`aria-expanded`) and what it controls, and it covers the whole text of the row, so the meta opens it too; the body is the
// row's `children`, in a RowBody. `meta` is one line, `metaLines` several, each drawn as a
// line of its own. `titleId` names the title text for the row's `aria-labelledby`.
import { Children, useContext, useId, useRef, type HTMLAttributes, type ReactNode, type Ref } from "react";
import { FullTextTip, useIsCut } from "./ClampedText";
import clamped from "./ClampedText.module.css";
import { useFailureOf } from "../lib/toasts";
import { FailedSaveLine } from "./NotSaved";
import { FilledPrimary, InRowActions, PlainRows, QuietActions } from "./rowContext";
import styles from "./Row.module.css";

/** What makes a row's title and meta one button that opens the row's body. */
export interface RowExpand {
  expanded: boolean;
  onToggle: () => void;
  /** The id of the body this button opens, when the body has one. */
  controls?: string;
  /** Pressing it would change nothing (the row is already the chosen one): it neither looks nor feels clickable. */
  inert?: boolean;
}

interface RowBase extends Omit<HTMLAttributes<HTMLElement>, "title" | "role"> {
  /** What fills the 24px leading slot: a round check box, an icon, a side or calendar dot. The slot is there without it. */
  lead?: ReactNode;
  /** A mark that says something the group heading does not; it stands after the title's words. */
  pill?: ReactNode;
  title: ReactNode;
  /** The id of the title's own text, for the row's `aria-labelledby`. */
  titleId?: string;
  /** The meta line. */
  meta?: ReactNode;
  /** Several meta lines, each drawn as a line of its own (one that is empty is left out). */
  metaLines?: ReactNode[];
  /** Makes the title and the meta one button that opens the row's body. */
  expand?: RowExpand;
  /** Keep the meta to one line, cut with an ellipsis. */
  oneLine?: boolean;
  /** Keep the title to two lines, cut with an ellipsis, for a list that must stay compact (Today's queue). The value is the title's full words, kept in its `title` attribute. */
  clamp?: string;
  /** With `clamp`, the title keeps to two lines on a phone too (a list of short rows; the whole title is on the row's own page). */
  phoneClamp?: boolean;
  primary?: ReactNode;
  /** Keep this row's own button inside a list of plain lines: work waits behind it, so it is not left unsaid. */
  keepActions?: boolean;
  menu?: ReactNode;
  /** More actions after the primary and the menu, for a row whose buttons are several. */
  actions?: ReactNode;
  /** The row is a stop of the keyboard loop (the default); a heading row that only opens its list is not (`loop={false}`). */
  loop?: boolean;
  /** The row needs the person: a 3px edge on its leading side and a soft tint, in the warning or the danger color. The state's own
   * words (a `StateMark` in the meta) say what it is, so the edge and the tint are never the only sign. */
  state?: "warn" | "danger";
  /** The key a failed save of this row's act was filed under (`ActWrites.fail.id`): the row names the failed save under itself, with Try again, and is never drawn as done. */
  failedId?: string;
  /** The row has the cursor, or is open in the pane. */
  selected?: boolean;
  /** Content under the row, across its full width (an expanded row's items). */
  children?: ReactNode;
  /** The row's element, whichever tag it is drawn as. */
  ref?: Ref<HTMLElement>;
}

/** A list item inside a list (the default), a plain block, or a labelled section. A list item has no role of its own: with one, a
 * screen reader no longer counts it as an item of its list. A row that is a group too is a block inside a list item. */
export type RowProps = RowBase & ({ as?: "li"; role?: never } | { as: "div" | "section"; role?: HTMLAttributes<HTMLElement>["role"] });

/** The meta lines of a row: none, one, or one for each line that has something in it. */
function linesOf(meta: ReactNode, more: ReactNode[] | undefined): ReactNode[] {
  return [meta, ...(more ?? [])].filter((m) => m !== undefined && m !== null && m !== false && m !== "");
}

export function Row(props: RowProps) {
  const { lead, pill, title, titleId, meta, metaLines, expand, oneLine, clamp, phoneClamp, primary: ownPrimary, keepActions, menu: ownMenu, actions: ownActions, state, selected, failedId, loop = true, children, as = "li", className, ref, ...rest } = props;
  const Tag = as as "div";
  const keepsFilled = useContext(FilledPrimary);
  const plain = useContext(PlainRows) && !keepActions;
  // A plain line keeps its one action, drawn quiet, and has no menu and no further actions.
  const primary = ownPrimary;
  const menu = plain ? undefined : ownMenu;
  const actions = plain ? undefined : ownActions;
  const failed = useFailureOf(failedId) !== undefined;
  // The cursor's row: given by `selected`, or by `aria-current` as a list's row attributes set it.
  const isSelected = selected ?? rest["aria-current"] === "true";
  const lines = linesOf(meta, metaLines);
  // A title kept to two lines that really is cut says its whole words on hover and while the row has the cursor.
  const titleRef = useRef<HTMLDivElement>(null);
  const tipId = useId();
  const cut = useIsCut(titleRef, clamp);
  const titleContent = (
    <>
      {expand ? (
        <button
          type="button"
          className={styles.expander}
          data-expander=""
          aria-expanded={expand.expanded}
          aria-controls={expand.controls}
          data-inert={expand.inert ? "" : undefined}
          onClick={expand.onToggle}
        >
          {titleId ? <span id={titleId}>{title}</span> : title}
        </button>
      ) : titleId ? (
        <span id={titleId}>{title}</span>
      ) : (
        title
      )}
      {pill && <span className={styles.mark}>{pill}</span>}
    </>
  );
  const metaClass = oneLine ? `${styles.meta} ${styles.oneLine}` : styles.meta;
  return (
    <Tag
      tabIndex={loop ? -1 : undefined}
      {...(rest as HTMLAttributes<HTMLDivElement>)}
      ref={ref as Ref<HTMLDivElement>}
      data-row={loop ? "" : undefined}
      data-selected={isSelected ? "" : undefined}
      data-row-menu={menu ? "" : undefined}
      data-row-failed={failed ? "" : undefined}
      data-state={state ?? (rest as Record<string, unknown>)["data-state"] as string | undefined}
      aria-current={isSelected ? "true" : undefined}
      className={[styles.row, menu ? styles.hasMenu : "", isSelected ? styles.selected : "", state ? styles[state] : "", className ?? ""].filter(Boolean).join(" ")}
    >
      <div className={styles.lead} data-row-lead="">
        {lead}
      </div>
      <div className={expand ? `${styles.main} ${styles.expandable}` : styles.main}>
        {clamp ? (
          <div className={clamped.wrap} data-clamped={cut ? "" : undefined} data-row-title="">
            <div ref={titleRef} className={`${styles.title} ${styles.clamp}`} data-phone-clamp={phoneClamp ? "" : undefined} aria-describedby={cut ? tipId : undefined}>
              {titleContent}
            </div>
            {cut && <FullTextTip id={tipId} text={clamp} />}
          </div>
        ) : (
          <div className={styles.title} data-row-title="">
            {titleContent}
          </div>
        )}
        {lines.map((line, i) => (
          <p key={i} className={metaClass} title={oneLine && typeof line === "string" ? line : undefined}>
            {line}
          </p>
        ))}
      </div>
      {(primary || menu || actions) && (
        <div className={styles.actions}>
          <InRowActions.Provider value={!keepsFilled}>
            <QuietActions.Provider value={plain}>
            {(primary || actions) && (
              <div className={styles.buttons}>
                {primary}
                {actions}
              </div>
            )}
            {menu && <div className={styles.menu}>{menu}</div>}
            </QuietActions.Provider>
          </InRowActions.Provider>
        </div>
      )}
      {(Children.toArray(children).length > 0 || failedId) && (
        <div className={styles.extra} data-row-extra="">
          {failedId && <FailedSaveLine failedId={failedId} />}
          {children}
        </div>
      )}
    </Tag>
  );
}

/** A row that opens something under it: a Row with `expand` required. */
export function ExpandableRow(props: RowProps & { expand: RowExpand }) {
  return <Row {...props} />;
}

/** A line of a row list that holds content of its own (a disclosure, one button): the row's padding and hairline, no title. */
export function RowItem(props: HTMLAttributes<HTMLLIElement> & { ref?: Ref<HTMLLIElement> }) {
  const { className, ...rest } = props;
  return <li {...rest} className={[styles.item, className ?? ""].filter(Boolean).join(" ")} />;
}
