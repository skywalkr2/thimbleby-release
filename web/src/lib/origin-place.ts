// Where the person was when they opened something from a list (a record, a source, a count's target): the screen, the side filter,
// the row they used, how far down the page they were and the control they pressed. Coming back (Back, Close, the browser's Back)
// puts all four back: the same side, the row selected, the same scroll, the cursor on the control they used. A row that is no
// longer in the list falls back to the top of the list with the cursor on the heading, and the person is told. Held in memory
// only: a convenience of one visit, never a record. It takes over from the older Today-only place.
//
// How it works: every activation (a click, or Enter) notes the place as it is just then. When the view changes, the note made for
// the view just left is kept as that view's place. When the person arrives at a view that has one, from the view it led to, and
// did not arrive through the navigation menu, the place is restored once its row is on the page.
import { matches as asked } from "./media";
import { heldNow, holdAgain } from "./address";
import { PANE_QUERY } from "./widths";
import { useEffect, useRef } from "react";
import { rowAwaited } from "./reveal";
import { stored as storedSide, setSideChoice } from "./sides";

/** The control the person pressed, in terms that find it again when the page has been drawn anew. */
export interface Opener {
  tag: string;
  href?: string;
  label?: string;
}

export interface Place {
  /** The view it was taken in. */
  view: string;
  /** The view the activation led to. */
  to: string;
  side: string;
  /** The key of the row used (`data-row-key`), when the control was in a row. */
  row?: string;
  scroll: number;
  opener?: Opener;
  /** What the screen held in its address: its tab, its filters, the page of its list. */
  held?: string;
}

interface Note extends Omit<Place, "to"> {
  at: number;
  /** Pressed in the navigation menu: the person asked for a screen afresh, so nothing is restored on arriving there. */
  fresh: boolean;
  /** Pressed on a page's way back: what follows is a return, not a page opened from this one. */
  back: boolean;
  /** The page's own title, for a way back to a page with no name in the menu (a record's). */
  title?: string;
}

/** A page another was opened from. */
export interface Opened {
  view: string;
  title?: string;
  /** What it held in its address when the other was opened from it. */
  held?: string;
}

/** How long an activation is taken to be what changed the view. */
const FRESH_MS = 4000;
/** How long a place waits for its row to be on the page. */
const WAIT_MS = 5000;

let note: Note | null = null;
const kept = new Map<string, Place>();
let restoring: Place | null = null;
/** The pages opened one from another since the menu was last used, the nearest last. */
let trail: Opened[] = [];
const TRAIL_MAX = 30;
let current: () => string = () => "";
let tracking = false;

const controlOf = (el: Element | null): HTMLElement | null => el?.closest<HTMLElement>("a[href], button, [role=button], [role=menuitem], summary") ?? null;

const describe = (control: HTMLElement): Opener => ({
  tag: control.tagName.toLowerCase(),
  href: control instanceof HTMLAnchorElement ? (control.getAttribute("href") ?? undefined) : undefined,
  label: control.getAttribute("aria-label") || control.textContent?.trim() || undefined,
});

const matches = (el: HTMLElement, opener: Opener): boolean =>
  el.tagName.toLowerCase() === opener.tag &&
  (opener.href === undefined || el.getAttribute("href") === opener.href) &&
  (opener.label === undefined || (el.getAttribute("aria-label") || el.textContent?.trim()) === opener.label);

function noteActivation(target: EventTarget | null): void {
  if (!(target instanceof Element)) return;
  const control = controlOf(target);
  const row = (control ?? target).closest<HTMLElement>("[data-row-key]");
  note = {
    view: current(),
    side: storedSide(),
    row: row?.dataset.rowKey ?? document.querySelector<HTMLElement>("[data-row][data-selected]")?.dataset.rowKey,
    scroll: window.scrollY,
    held: heldNow() || undefined,
    opener: control ? describe(control) : undefined,
    at: Date.now(),
    fresh: !!(control ?? target).closest("nav, [data-nav-menu]"),
    back: !!control?.closest("[data-back-link]"),
    title: document.querySelector("main h1")?.textContent?.trim() || undefined,
  };
}

/** Starts noting the place at each activation, while `view` says which screen is showing. Called once by the app. */
export function trackPlace(view: () => string): () => void {
  current = view;
  if (tracking) return () => {};
  tracking = true;
  const onClick = (event: MouseEvent) => noteActivation(event.target);
  const onKey = (event: KeyboardEvent) => {
    if (event.key === "Enter") noteActivation(event.target);
  };
  document.addEventListener("click", onClick, true);
  document.addEventListener("keydown", onKey, true);
  return () => {
    document.removeEventListener("click", onClick, true);
    document.removeEventListener("keydown", onKey, true);
    tracking = false;
  };
}

/** The screen a view is a part of: the tabs of one screen, and the sections of Settings, are one place to come back to. */
const screenOf = (view: string): string => (/^work\/(changed|since|handled)$/.test(view) ? "work/changed" : /^settings(\/|$)/.test(view) ? "settings" : /^guide(\/|$)/.test(view) ? "guide" : view);

/** Follows one change of view: from the menu nothing is behind the page; a return (the page's way back, or the browser's) goes back along the
 * trail; anything else was opened from the page just left. Returns the page gone back to. */
function follow(from: string, to: string, by: Note | null): Opened | null {
  if (screenOf(from) === screenOf(to)) return null;
  if (by?.fresh) {
    trail = [];
    return null;
  }
  const at = by && !by.back ? -1 : trail.map((o) => screenOf(o.view)).lastIndexOf(screenOf(to));
  const back = trail[at] ?? null;
  if (back) trail = trail.slice(0, at);
  else if (!by?.back) trail = [...trail, { view: from, title: by?.title, held: by?.held }].slice(-TRAIL_MAX);
  return back;
}

/** The page the one showing was opened from; null when it was opened from the menu or directly. */
export const openedFrom = (): Opened | null => trail[trail.length - 1] ?? null;

/** The nearest page behind the one showing that passes the test. */
export const behind = (test: (view: string) => boolean): Opened | null => trail.filter((o) => test(o.view)).at(-1) ?? null;

/** The view changed from `from` to `to`: keeps the place of the view just left when an activation led out of it, and sets up the
 * place of the view arrived at when it was left for the one it has come from. Call once per change, before the screen is drawn. */
export function moved(from: string, to: string): void {
  if (from === to) return;
  const fresh = note && note.view === from && Date.now() - note.at < FRESH_MS ? note : null;
  const back = follow(from, to, fresh);
  if (fresh && !fresh.fresh) kept.set(from, { view: fresh.view, side: fresh.side, row: fresh.row, scroll: fresh.scroll, opener: fresh.opener, held: fresh.held, to });
  const place = kept.get(to);
  const arrivedFresh = !!note && Date.now() - note.at < FRESH_MS && note.fresh;
  const returning = !!place && place.to === from && !arrivedFresh;
  // Sent to one row of the screen, the person is not coming back to where they were: the row has the cursor.
  restoring = returning && !rowAwaited() ? place : null;
  if (returning) kept.delete(to);
  // The page's own way back names only the screen: it opens at the tab, the filters and the page it was left at.
  if (!rowAwaited()) holdAgain(restoring?.held ?? (back?.view === to ? back.held : undefined));
  // An activation explains one change of view only.
  note = null;
  // Whatever place was kept for a view not arrived at again soon would restore much later: a place only stands for one return.
  for (const [view, held] of kept) if (view !== from && held.to !== from && view !== to) kept.delete(view);
}

/** The row key a screen should select as it opens, when the person is coming back to it; null otherwise. */
export function restoredRow(): string | null {
  return restoring?.row ?? null;
}

/** Whether the screen is still being put back as it was: the side it was left on comes back a moment after it opens, and is not a new
 * choice of the person's. */
export const beingRestored = (): boolean => restoring !== null;

/** For a screen with a list: selects the restored row once it is among `keys`. Where the detail would open as a drawer over the
 * list (ui/ListDetail) nothing is selected: a drawer the person never opened would take the cursor from the row they used. */
export function useRestoredRow(keys: readonly string[], select: (key: string) => void): void {
  const done = useRef<Place | null>(null);
  useEffect(() => {
    const place = restoring;
    if (!place?.row || done.current === place || !keys.includes(place.row)) return;
    done.current = place;
    if (typeof window.matchMedia === "function" && !asked(PANE_QUERY)) return;
    select(place.row);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [keys.join("|")]);
}

/** Puts the page as the restored place had it: the side, the scroll, the cursor on the control used. The page may still be filling
 * in, so it looks again each frame. When the row never shows, `gone` says so and the cursor goes to the heading (`heading`), as it
 * does when the control cannot be found. Returns a way to stop, or null (doing nothing) when there is no place to restore. */
export function settle(heading: () => void, gone: () => void): (() => void) | null {
  const place = restoring;
  if (!place) return null;
  if (place.side && place.side !== storedSide()) setSideChoice(place.side);
  const until = Date.now() + WAIT_MS;
  let frame = 0;
  let stopped = false;
  const finish = () => {
    if (restoring === place) restoring = null;
  };
  const step = () => {
    if (stopped) return;
    const row = place.row ? document.querySelector<HTMLElement>(`[data-row-key="${place.row.replace(/["\\]/g, "\\$&")}"]`) : null;
    const ready = place.row ? !!row : document.documentElement.scrollHeight - window.innerHeight >= place.scroll - 2;
    if (ready) {
      window.scrollTo?.(0, place.scroll);
      const inside: ParentNode = row ?? document;
      const control = place.opener ? Array.from(inside.querySelectorAll<HTMLElement>(place.opener.tag)).find((el) => matches(el, place.opener!)) : undefined;
      const target = control ?? row;
      if (target) target.focus({ preventScroll: true });
      else heading();
      finish();
      // The page may still settle (a list below this one filling in); the scroll is put back for a few frames more.
      let more = 3;
      const again = () => {
        if (stopped || more-- <= 0) return;
        window.scrollTo?.(0, place.scroll);
        frame = window.requestAnimationFrame(again);
      };
      frame = window.requestAnimationFrame(again);
      return;
    }
    if (Date.now() > until) {
      finish();
      window.scrollTo?.(0, 0);
      if (place.row) gone();
      heading();
      return;
    }
    frame = window.requestAnimationFrame(step);
  };
  frame = window.requestAnimationFrame(step);
  return () => {
    stopped = true;
    window.cancelAnimationFrame(frame);
  };
}

/** Forgets every place (the tests start clean). */
export function forgetPlaces(): void {
  note = null;
  kept.clear();
  trail = [];
  restoring = null;
}
