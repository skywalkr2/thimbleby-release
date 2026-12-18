// Taking the person to the exact thing a link names: the link says what to aim at, the screen that holds it takes the cursor
// there once it has drawn it. The request is kept briefly, so a screen that is still loading its rows still receives it, and it
// is dropped once it is taken or has gone stale, so it never pulls the cursor somewhere later.
import { useEffect } from "react";

const FRESH_MS = 8000;
let pending: { selector: string; at: number } | null = null;

/** A selector for an element by its id, which may hold dots (a setting's key). */
export const byId = (id: string): string => `[id="${id.replace(/"/g, '\\"')}"]`;

function fresh(): boolean {
  if (pending && Date.now() - pending.at > FRESH_MS) pending = null;
  return pending !== null;
}

/** Whether a link has asked for a place that has not been reached yet. */
export const aimPending = (): boolean => fresh();

/** Moves the cursor to the element a link asked for, if it is on the screen now. True when it was reached. */
export function tryAim(): boolean {
  if (!fresh() || !pending) return false;
  const el = document.querySelector<HTMLElement>(pending.selector);
  if (!el) return false;
  pending = null;
  if (!el.matches("a[href], button, input, select, textarea, [tabindex]")) el.setAttribute("tabindex", "-1");
  el.scrollIntoView?.({ block: "center" });
  el.focus({ preventScroll: true });
  return true;
}

/** Asks for the cursor to go to an element: now if it is on the screen, otherwise when the screen that holds it draws it. */
export function aimAt(selector: string): void {
  pending = { selector, at: Date.now() };
  tryAim();
}

/** A screen that holds places a link can name calls this; `ready` is false while its rows are still loading. */
export function useAim(ready = true): void {
  useEffect(() => {
    if (ready) tryAim();
  });
}
