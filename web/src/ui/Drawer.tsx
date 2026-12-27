// A drawer from the right, 480px wide and the full height of the window (design 7.12, 7.13): for forms and hand-in, so the list stays visible. It has a sticky footer for
// its actions, closes with Esc, and when it holds unsaved text (`dirty`) the X, Esc, a click outside or the browser's Back asks first,
// under the X, instead of losing it; the same once more, with the question up, closes it as Discard does. Focus returns to what opened
// it when it closes.
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Dialog, Heading } from "react-aria-components";
import { useBackCloses } from "../lib/back-closes";
import { useCursorRef } from "../lib/cursor";
import { useWords } from "../lib/wording";
import { restoreFocus } from "../components/ModalPanel";
import { Button } from "./Button";
import { Icon } from "./Icon";
import { IconButton } from "./IconButton";
import { Overlay } from "./Overlay";
import { PartBoundary } from "./PartBoundary";
import { PaneTitle } from "./PaneTitle";
import styles from "./Drawer.module.css";

/** Two presses this close together (in milliseconds) are one double click: it asks, and never discards. */
const ONE_PRESS_MS = 400;

export function Drawer(props: {
  open: boolean;
  title: string;
  /** Makes the title a link, to the thing the drawer is about. */
  titleHref?: string;
  /** The id of the title, when what is inside names itself by it. */
  titleId?: string;
  onClose: () => void;
  /** Unsaved text: closing then asks "keep editing or discard". */
  dirty?: boolean;
  /** The actions, pinned to the bottom. */
  footer?: ReactNode;
  /** About 640px instead of 480px. */
  wide?: boolean;
  /** The page behind is not dimmed, so what lies under the drawer's edge can still be read while the form is filled in. */
  clear?: boolean;
  children: ReactNode;
}) {
  const { t } = useWords();
  const [guarding, setGuarding] = useState(false);
  // Each drawer has its own heading id, so one opened over another is named by its own title.
  const ownId = useId();
  const titleId = props.titleId ?? ownId;
  // The cursor starts in the drawer's first field, or on its heading when it has none (design 7.0).
  const cursor = useCursorRef(titleId);
  // Remember what opened the drawer and give it focus back once the drawer has gone. If the opener was re-rendered in the
  // meantime (a new element), the control with the same name takes focus instead.
  // It is read while rendering, before any field inside takes focus.
  const openerRef = useRef<HTMLElement | null>(null);
  if (props.open && !openerRef.current && typeof document !== "undefined" && document.activeElement instanceof HTMLElement) {
    openerRef.current = document.activeElement;
  }
  useEffect(() => {
    if (!props.open) return;
    const opener = openerRef.current;
    const name = opener?.getAttribute("aria-label") || opener?.textContent?.trim() || "";
    return () => {
      openerRef.current = null;
      if (!opener || opener === document.body) return;
      restoreFocus(() => {
        if (opener.isConnected) return opener;
        const same = Array.from(document.querySelectorAll<HTMLElement>("button, a, [role=button]")).filter(
          (el) => name && (el.getAttribute("aria-label") || el.textContent?.trim()) === name,
        );
        return same[0] ?? null;
      });
    };
  }, [props.open]);
  const close = () => {
    setGuarding(false);
    props.onClose();
  };
  // The last place in the drawer's body the cursor was (a click on the X moves it there first): "Keep editing" puts it back.
  const before = useRef<HTMLElement | null>(null);
  const asked = useRef(0);
  /** Whether it closed: with unsaved text the first press asks, and the next one closes. */
  const attempt = (): boolean => {
    const now = Date.now();
    if (props.dirty && (!guarding || now - asked.current < ONE_PRESS_MS)) {
      asked.current = now;
      setGuarding(true);
      return false;
    }
    close();
    return true;
  };
  // The question takes the cursor on "Keep editing" as it appears, so a key press answers it.
  const keep = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (guarding) keep.current?.focus();
  }, [guarding]);
  const wasGuarding = useRef(false);
  useEffect(() => {
    const ended = wasGuarding.current && !guarding;
    wasGuarding.current = guarding;
    if (ended && before.current?.isConnected) before.current.focus();
  }, [guarding]);
  // The browser's Back is Close: with unsaved text it asks first, as Esc does, and the entry it took off is put back until it closes.
  const attemptRef = useRef(attempt);
  attemptRef.current = attempt;
  useBackCloses(props.open, () => attemptRef.current());
  return (
    <Overlay
      kind="drawer"
      open={props.open}
      onOpenChange={(open) => {
        if (!open) attempt();
      }}
      dismissable
      wide={props.wide}
      clear={props.clear}
    >
        <Dialog ref={cursor} className={styles.dialog} aria-labelledby={titleId}>
          <div className={styles.head}>
            <Heading slot="title" id={titleId} className={styles.title}>
              <PaneTitle title={props.title} href={props.titleHref} />
            </Heading>
            <IconButton icon="close" label={t("action.close")} onPress={attempt} />
          </div>
          {/* The question is asked where the person asked to close: under the X, with the cursor on "Keep editing". */}
          {guarding && (
            <div className={styles.guarding} data-drawer-guard="">
              <p className={styles.guard} role="alert">
                <Icon name="alert" size={16} />
                <span>
                  {t("drawer.discard_ask")} <span className={styles.again}>{t("drawer.discard_again")}</span>
                </span>
              </p>
              <Button ref={keep} onClick={() => setGuarding(false)}>
                {t("drawer.keep_editing")}
              </Button>
              <Button variant="danger" onClick={close}>
                {t("drawer.discard")}
              </Button>
            </div>
          )}
          <div
            className={styles.body}
            onFocus={(event) => {
              if (event.target instanceof HTMLElement) before.current = event.target;
            }}
          >
            <PartBoundary>{props.children}</PartBoundary>
          </div>
          {props.footer && <div className={styles.footer}>{props.footer}</div>}
        </Dialog>
    </Overlay>
  );
}
