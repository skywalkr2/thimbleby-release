// The panels of Today's rail (design 7.7): a heading with its count, a body sized to its content, and the two one-line
// states a panel has besides its rows, empty and failed to load. What supports the day without being needed (what came in, the
// week's goals) is `folded` to one line at every width; the others fold on the phone alone, below the queue, to a line that says
// what is in them ("Schedule · nothing today"). A press opens either in place.
import { createContext, useCallback, useContext, useId, useMemo, useState, type ReactNode } from "react";
import { useIsNarrow } from "../lib/media";
import { useWords } from "../lib/wording";
import { Panel } from "../ui/Panel";
import styles from "./RailPanel.module.css";
import { useConnection } from "../lib/connection";
import { EmptyState } from "../ui/EmptyState";
import { CardSaid } from "./cardSaid";
type Folds = { open: ReadonlySet<string>; toggle: (id: string) => void };
const FoldContext = createContext<Folds | null>(null);

/** Keeps which folded panels the person opened, for the rail as a whole. A panel is left out of the page while what it
 * asks is on its way and drawn again after, which would fold it again if it kept its own fold. */
export function RailFolds(props: { children: ReactNode }) {
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const toggle = useCallback(
    (id: string) =>
      setOpen((now) => {
        const next = new Set(now);
        if (!next.delete(id)) next.add(id);
        return next;
      }),
    [],
  );
  const folds = useMemo(() => ({ open, toggle }), [open, toggle]);
  return <FoldContext.Provider value={folds}>{props.children}</FoldContext.Provider>;
}

/** Opens a panel that is folded, for something that points the person to it (and stays open, as if they had pressed it). */
export function useOpenPanel(): (id: string) => void {
  const folds = useContext(FoldContext);
  return useCallback(
    (id: string) => {
      if (folds && !folds.open.has(id)) folds.toggle(id);
    },
    [folds],
  );
}

/** A rail panel: a visible heading with its count (said in words for a screen reader) and a body sized to its content. With `folded`
 * it is one line at every width, its name and what is in it, that opens in place; without it, only on the phone. */
export function RailPanel(props: {
  id: string;
  title: string;
  /** The panel's short name, for the one line it folds to on a phone and for its region, when its heading says more ("Today's schedule"). */
  short?: string;
  /** One line at every width, which opens in place. */
  folded?: boolean;
  count?: number | null;
  /** The count is said to a screen reader and not drawn. */
  countHidden?: boolean;
  countText?: string;
  /** What the panel says when it is folded to one line: "4 messages today", "nothing today". Empty while it loads. */
  summary?: string;
  /** What is wrong, said on a `folded` line in place of what is in it, so it is never only inside. */
  problem?: string;
  /** A control at the end of the heading row. */
  action?: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
}) {
  const narrow = useIsNarrow();
  const folds = useContext(FoldContext);
  const [own, setOwn] = useState(false);
  const open = folds ? folds.open.has(props.id) : own;
  const setOpen = () => (folds ? folds.toggle(props.id) : setOwn(!own));
  const id = useId();
  if (narrow || props.folded) {
    const said = props.problem || props.summary;
    // One line that is folded everywhere says its name and its summary side by side; a problem, and a phone's fold, follow a dot.
    const dot = props.problem || !props.folded ? "· " : "";
    return (
      <div data-col={props.id}>
        <section className={props.folded ? `${styles.fold} ${styles.one}` : styles.fold} aria-labelledby={`${id}-name`} data-folded={open ? undefined : ""} data-folds={props.folded ? "always" : "narrow"}>
          <h2 className={styles.head}>
            <button type="button" className={styles.toggle} aria-expanded={open} aria-controls={`${id}-body`} onClick={setOpen}>
              <span id={`${id}-name`} className={styles.name}>{props.short ?? props.title}</span>
              {said ? (
                <>
                  {" "}
                  <span className={styles.summary} title={props.folded ? said : undefined} data-problem={props.problem ? "" : undefined}>
                    {`${dot}${said}`}
                  </span>
                </>
              ) : null}
            </button>
          </h2>
          {open && (
            <div id={`${id}-body`}>
              {props.action && <div className={styles.action}>{props.action}</div>}
              <div className={styles.body}>{props.children}</div>
              {props.footer && <div className={styles.foot}>{props.footer}</div>}
            </div>
          )}
        </section>
      </div>
    );
  }
  return (
    <div data-col={props.id}>
      <Panel
        plain
        flush
        title={props.title}
        label={props.short}
        countHidden={props.countHidden}
        count={
          // A panel with nothing in it shows no count, rather than "0".
          !props.count ? null : (
            <>
              <span aria-hidden="true">{props.count}</span>
              <span className="sr">{props.countText}</span>
            </>
          )
        }
        actions={props.action}
      >
        <div className={styles.body}>{props.children}</div>
        {props.footer && <div className={styles.foot}>{props.footer}</div>}
      </Panel>
    </div>
  );
}

/** The words at the end of a card's lines that open the rest in place, or put them away. */
export function MoreButton(props: { open: boolean; onPress: () => void; children: ReactNode }) {
  return (
    <button type="button" className={`link-button ${styles.more}`} aria-expanded={props.open} onClick={props.onPress}>
      {props.children}
    </button>
  );
}

/** An empty panel's words. With `inline` they are one line: the words, then the button. A button with an `href` is a link to
 * another screen (`run` is for one that acts here). */
export function Empty(props: { text: string; inline?: boolean; button?: { label: string; run?: () => void; href?: string }; children?: ReactNode }) {
  return (
    <EmptyState inline={props.inline} text={props.text} action={props.button ? { label: props.button.label, onClick: props.button.run, href: props.button.href } : null}>
      <CardSaid.Provider value={props.text}>{props.children}</CardSaid.Provider>
    </EmptyState>
  );
}

/** A card that couldn't load: one line. While the app is offline the offline bar holds the one Try now, so the card draws no button
 * of its own (one cause, one retry). */
export function Failed(props: { text: string; retry: () => void }) {
  const { t } = useWords();
  const offline = useConnection().offline;
  return <EmptyState inline text={props.text} action={offline ? null : { label: t("action.try_again"), onClick: props.retry }} />;
}
