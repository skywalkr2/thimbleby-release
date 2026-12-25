// Taking the cursor to the first field of a Today line's detail (design 7.7): once, because the person pressed for it (Pick who, Look
// closer, Enter on the row), and never because the line is merely shown, is drawn again, or because something new arrived. Each press
// has a number, and a number is used once, so the detail being drawn again elsewhere (beside the list, under the line) takes nothing.
import { useEffect, type RefObject } from "react";

let presses = 0;
let used = 0;

/** A new press of the person's own, to open a line with. */
export const newPress = (): number => ++presses;

/** Whether the cursor may be moved for the line: nothing has it, or it is still in the list's rows or in the line's pane. Someone who has gone
 * on to another field since the press keeps it. */
export function stillWithTheLine(): boolean {
  const active = document.activeElement;
  return !active || active === document.body || active.closest("[data-queue-inspector], [data-line-key]") !== null;
}

/** Puts the cursor in the first `field` inside `box` for this press, once `ready` (what the detail reads has answered). */
export function useAskedFocus(box: RefObject<HTMLElement | null>, field: string, asked: number | undefined, ready: boolean): void {
  useEffect(() => {
    if (!asked || !ready || asked <= used) return;
    const look = window.setTimeout(() => {
      used = asked;
      if (stillWithTheLine()) box.current?.querySelector<HTMLElement>(field)?.focus();
    }, 0);
    return () => window.clearTimeout(look);
  }, [asked, ready, box, field]);
}
