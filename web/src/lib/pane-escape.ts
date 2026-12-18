// Escape closes a pane that sits beside the screen, from the screen too (the cursor on a heading or a link of the screen behind). It
// goes after everything that has a use for the key: an open menu, drawer, tooltip or results list, a control that took the key, and
// a field outside the pane (Escape in a field belongs to the field). Escape inside the pane is the pane's own.
import { useEffect, useRef } from "react";

// What holds something open that Escape closes: a dialog, a menu, a results list or a tip that is showing, and a control that holds a
// popup open. A disclosure (a fold or a "show more" toggle) is not one: it has no use for the key.
const OPEN_LAYERS =
  '[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"], [role="tooltip"], [role="combobox"][aria-expanded="true"], [aria-haspopup]:not([aria-haspopup="false"])[aria-expanded="true"]';
const FIELDS = 'input, textarea, select, [contenteditable=""], [contenteditable="true"]';

/** True when an Escape pressed at `target` is the screen's to give to the pane (nothing nearer has a use for it). */
export function paneTakesEscape(event: KeyboardEvent, pane: Element | null): boolean {
  if (event.key !== "Escape" || event.defaultPrevented || event.isComposing) return false;
  const target = event.target instanceof Element ? event.target : null;
  if (target && (pane?.contains(target) || target.closest(FIELDS) || target.closest("form"))) return false;
  // A tip is kept on the page for a cut title and shown only while it is hovered or focused, so a layer counts only while it shows.
  return !Array.from(document.querySelectorAll(OPEN_LAYERS)).some((layer) => !layer.closest("[hidden]") && window.getComputedStyle(layer).display !== "none");
}

/** While `active`, Escape from outside the pane runs `close`. The cursor stays where it is: nothing is moved to another control. */
export function usePaneEscape(active: boolean, paneSelector: string, close: () => void): void {
  const closeRef = useRef(close);
  closeRef.current = close;
  useEffect(() => {
    if (!active) return;
    const onKey = (event: KeyboardEvent) => {
      if (!paneTakesEscape(event, document.querySelector(paneSelector))) return;
      event.preventDefault();
      closeRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [active, paneSelector]);
}
