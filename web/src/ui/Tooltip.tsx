// A tooltip that repeats what is already reachable another way (design 7.6): the label of an icon-only control.
// The pointer can move from the control onto the tooltip and the tooltip stays (WCAG 2.2, 1.4.13): when the pointer leaves the
// control the tooltip lingers a moment, long enough to cross the gap, and stays while the pointer is on it. Escape closes it
// without moving the pointer or the cursor.
import { useEffect, useMemo, useRef, useState, type ContextType, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { Tooltip as AriaTooltip, TooltipTrigger, TooltipTriggerStateContext } from "react-aria-components";
import styles from "./Tooltip.module.css";

/** How long a tooltip stays after the pointer leaves its control: the time to cross to the tooltip. */
export const LINGER_MS = 300;

/** What the person did last: moved the pointer, or something else (a key, a press, a wheel). Only the pointer leaving lets a
 * tooltip linger; a tooltip closed by a key, a press or the cursor moving away closes at once. */
let lastInput: "pointer" | "other" = "other";
let listening = false;
function listen() {
  if (listening || typeof window === "undefined") return;
  listening = true;
  const pointer = () => (lastInput = "pointer");
  const other = () => (lastInput = "other");
  for (const type of ["pointermove", "pointerover", "pointerout"]) window.addEventListener(type, pointer, { capture: true, passive: true });
  for (const type of ["pointerdown", "keydown", "wheel"]) window.addEventListener(type, other, { capture: true, passive: true });
}

/** The tooltip still showing after its control let it go: one opening anywhere takes its place, so two never show together. */
let lingeringEnd: (() => void) | null = null;

type TipState = NonNullable<ContextType<typeof TooltipTriggerStateContext>>;

/** `trigger="focus"` opens it for keyboard focus only: a control whose wrapper carries the browser's own title for the pointer
 * would otherwise show two on hover. `off` keeps it from opening while its control already shows the whole words. */
export function Tooltip(props: { text: string; placement?: "top" | "bottom" | "left" | "right"; trigger?: "focus"; off?: boolean; children: ReactNode }) {
  useEffect(listen, []);
  // The open state is held here so that closing is applied before the next key or click. An open tooltip listens for Escape on the
  // whole page and takes it (closing itself); the pointer leaving is noticed by a plain page listener, whose update is otherwise
  // drawn a moment later, and an Escape in that moment would be taken by a tooltip that is already on its way out, so the pane or
  // dialog the person is in would not close.
  const [open, setOpen] = useState(false);
  // After the control lets it go, the tooltip lingers while the pointer crosses to it, and stays while the pointer is on it.
  const [lingering, setLingering] = useState(false);
  const [onTip, setOnTip] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  const endRef = useRef<() => void>(() => undefined);
  const end = () => {
    window.clearTimeout(timer.current);
    timer.current = undefined;
    if (lingeringEnd === endRef.current) lingeringEnd = null;
    flushSync(() => {
      setLingering(false);
      setOnTip(false);
    });
  };
  endRef.current = end;
  const linger = () => {
    if (lingeringEnd && lingeringEnd !== endRef.current) lingeringEnd();
    window.clearTimeout(timer.current);
    lingeringEnd = endRef.current;
    setLingering(true);
    timer.current = window.setTimeout(() => {
      timer.current = undefined;
      setLingering(false);
      if (lingeringEnd === endRef.current) lingeringEnd = null;
    }, LINGER_MS);
  };
  // A tooltip that opened on keyboard focus is closed by the scroll that brings its control into view (the page moves as focus lands).
  // That scroll is the focus arriving, not the person leaving, so when a scroll closed it and the focus is still on the same control,
  // it opens again. The scroll is noted by a listener added at open time, which runs before the one that closes the tooltip.
  const opened = useRef<{ at: Element | null; scrolled: boolean; stop: () => void } | null>(null);
  const forget = () => {
    opened.current?.stop();
    opened.current = null;
  };
  useEffect(
    () => () => {
      forget();
      window.clearTimeout(timer.current);
      if (lingeringEnd === endRef.current) lingeringEnd = null;
    },
    [],
  );
  const onOpenChange = (next: boolean, mayLinger = true) => {
    if (next) {
      forget();
      // Another tooltip still lingering goes as this one opens, and this one's own lingering is over.
      if (lingeringEnd && lingeringEnd !== endRef.current) lingeringEnd();
      window.clearTimeout(timer.current);
      timer.current = undefined;
      const at = document.activeElement;
      const note = { at: at?.matches(":focus-visible") ? at : null, scrolled: false, stop: () => window.removeEventListener("scroll", onScroll, true) };
      const onScroll = () => (note.scrolled = true);
      window.addEventListener("scroll", onScroll, true);
      opened.current = note;
      setOpen(true);
      return;
    }
    const was = opened.current;
    forget();
    flushSync(() => {
      setOpen(false);
      if (mayLinger && lastInput === "pointer") linger();
      else {
        setLingering(false);
        setOnTip(false);
      }
    });
    if (was?.at && was.scrolled && document.activeElement === was.at) requestAnimationFrame(() => document.activeElement === was.at && onOpenChange(true));
  };
  const shown = open || lingering || onTip;
  // Escape closes a tooltip its control has let go as well. The key goes on to whatever else it closes (a pane, a dialog): the
  // tooltip is no longer what the person is on.
  useEffect(() => {
    if (open || !(lingering || onTip)) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") endRef.current();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [open, lingering, onTip]);
  // The tooltip's own state: showing while its control holds it open, while it lingers, or while the pointer is on it. The pointer
  // arriving on it keeps it; leaving lets it linger again; a close that must be at once (the page scrolling under it) closes it all.
  const tipState = useMemo<TipState>(
    () => ({
      isOpen: shown,
      shouldSkipAnimation: false,
      open: () => {
        window.clearTimeout(timer.current);
        timer.current = undefined;
        setOnTip(true);
      },
      close: (immediate?: boolean) => {
        if (immediate) {
          endRef.current();
          if (open) onOpenChange(false, false);
          return;
        }
        setOnTip(false);
        if (!open) linger();
      },
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [shown, open],
  );
  return (
    <TooltipTrigger trigger={props.trigger} isDisabled={props.off} delay={400} closeDelay={0} isOpen={open} onOpenChange={(next) => onOpenChange(next)}>
      {props.children}
      <TooltipTriggerStateContext.Provider value={tipState}>
        <AriaTooltip className={styles.tip} placement={props.placement ?? "bottom"} offset={6}>
          {props.text}
        </AriaTooltip>
      </TooltipTriggerStateContext.Provider>
    </TooltipTrigger>
  );
}
