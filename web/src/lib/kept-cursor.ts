// The cursor when the row that has it leaves the page (design 7.0, WCAG 2.4.3). A row that is ticked, taken back, sent or answered is
// drawn as something else or goes; the browser then puts the cursor on nothing, and the next Tab starts at the top of the page. A list
// that uses `useKeptCursor` moves it to what took the row's place: the same row as it is drawn now (its Undo, when it has one), else the
// next row, else the one before it, else the screen's heading. A row an Undo brings back takes the cursor when nothing else has it.
//
// A row says which thing it is with `data-cursor-row`; the control in it that takes the cursor, in place of the row itself, is marked
// `data-cursor-start`. The cursor is only ever put somewhere while it is on nothing, so it is never taken from where the person put it.
import { useEffect, useRef, type RefObject } from "react";
import { restoreFocus } from "../components/ModalPanel";
import { onUndoStarted } from "./queue-hold";

const ROW = "[data-cursor-row]";
const PANE = "[data-detail-pane], [data-modal-open]";
/** How long after an Undo began a row that comes back is taken to be what it brought back. */
const UNDO_MS = 10_000;

/** Whether the cursor is on nothing: the page itself, or its main part. */
function cursorIsFree(): boolean {
  const at = document.activeElement;
  return !at || at === document.body || at.tagName === "MAIN";
}

interface Place {
  key: string | null;
  /** The keys of the rows beside it, in the order on the page. */
  keys: string[];
}

/** Where the cursor is: in which row of the pane, when it is in one, and in which row of the list (the chosen one, from the pane). */
interface Held {
  el: HTMLElement;
  pane: Place | null;
  list: Place;
}

const keyOf = (el: Element | null | undefined): string | null => el?.getAttribute("data-cursor-row") ?? null;
const inPane = (el: Element) => !!el.closest(PANE);

function rowsOf(root: ParentNode): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(ROW)).filter((el) => !el.closest("[hidden]"));
}

/** The rows of the list itself, and those of the pane or drawer that shows one of them. */
function allRows(region: HTMLElement): { list: HTMLElement[]; pane: HTMLElement[] } {
  const inside = rowsOf(region);
  const drawer = Array.from(document.querySelectorAll<HTMLElement>("[data-modal-open]")).filter((el) => !region.contains(el)).flatMap(rowsOf);
  return { list: inside.filter((el) => !inPane(el)), pane: [...inside.filter(inPane), ...drawer] };
}

/** The key now shown that stands for a place: its own, else the next one after it, else the nearest before it. */
function successor(place: Place, rows: HTMLElement[]): HTMLElement | undefined {
  if (place.key === null) return undefined;
  const at = place.keys.indexOf(place.key);
  const order = [place.key, ...place.keys.slice(at + 1), ...place.keys.slice(0, Math.max(0, at)).reverse()];
  for (const key of order) {
    const row = rows.find((el) => keyOf(el) === key);
    if (row) return row;
  }
  return undefined;
}

function take(row: HTMLElement): void {
  const target = row.querySelector<HTMLElement>("[data-cursor-start]") ?? row;
  target.focus({ preventScroll: true });
  target.scrollIntoView?.({ block: "nearest" });
}

/** Keeps the cursor in the list inside `region` when the row that has it goes (see the top of this file). `heading` is what takes it when
 * no row is left. */
export function useKeptCursor(region: RefObject<HTMLElement | null>, heading: () => HTMLElement | null | undefined): void {
  const last = useRef(heading);
  last.current = heading;
  useEffect(() => {
    const root = region.current;
    if (!root || typeof MutationObserver === "undefined") return;
    let held: Held | null = null;
    let known = new Set<string>();
    let undoUntil = 0;

    const hold = (el: HTMLElement): Held => {
      const { list, pane } = allRows(root);
      const paned = inPane(el);
      // A control under a heading (a person's message shown in place, with no list) belongs to the row that comes before it.
      const row = el.closest(ROW) ?? (paned ? null : list.filter((r) => r.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING).pop());
      const chosen = list.find((r) => r.getAttribute("aria-current") === "true");
      const place = (rows: HTMLElement[], key: string | null): Place => ({ key, keys: rows.map((r) => keyOf(r) ?? "") });
      return { el, pane: paned ? place(pane, keyOf(row)) : null, list: place(list, paned ? keyOf(chosen) : keyOf(row)) };
    };
    const remember = () => {
      const { list, pane } = allRows(root);
      known = new Set([...list, ...pane].map((el) => keyOf(el) ?? ""));
    };
    const onFocus = (event: FocusEvent) => {
      const el = event.target;
      if (!(el instanceof HTMLElement)) return;
      if (root.contains(el)) held = hold(el);
      // A drawer or a dialog opened from the list: the list's place is kept for when it closes.
      else if (el.closest("[data-modal-open]") && held) held = { ...hold(el), list: held.list };
      else held = null;
    };
    // The person leaving a control for nothing (a click on the page's empty space) is their own move: nothing brings the cursor back.
    const onBlur = () =>
      queueMicrotask(() => {
        if (held?.el.isConnected && document.activeElement !== held.el && cursorIsFree()) held = null;
      });
    const settle = () => {
      if (held?.el.isConnected) {
        // Where the cursor is stays the same; the rows around it may have changed.
        if (document.activeElement === held.el) held = root.contains(held.el) ? hold(held.el) : { ...hold(held.el), list: held.list };
      } else if (held) {
        const gone = held;
        held = null;
        const beside = gone.pane && successor(gone.pane, allRows(root).pane);
        if (beside && cursorIsFree() && !beside.closest("[inert], [aria-hidden=true]")) {
          take(beside);
        } else if (gone.el.closest("[data-modal-open]") || document.querySelector("[data-modal-open]")) {
          // The page behind a closing drawer can't take the cursor yet, and the drawer first tries to give it back to what opened it.
          window.requestAnimationFrame(() => {
            if (cursorIsFree()) restoreFocus(() => successor(gone.list, allRows(root).list) ?? last.current());
          });
        } else if (cursorIsFree()) {
          const row = successor(gone.list, allRows(root).list);
          if (row) take(row);
          else last.current()?.focus();
        }
      } else if (Date.now() < undoUntil && cursorIsFree()) {
        const { list, pane } = allRows(root);
        const back = [...list, ...pane].find((el) => !known.has(keyOf(el) ?? ""));
        if (back) {
          undoUntil = 0;
          take(back);
        }
      }
      remember();
    };
    remember();
    const observer = new MutationObserver(settle);
    observer.observe(document.body, { childList: true, subtree: true });
    document.addEventListener("focusin", onFocus);
    document.addEventListener("focusout", onBlur);
    const stop = onUndoStarted(() => {
      undoUntil = Date.now() + UNDO_MS;
    });
    return () => {
      observer.disconnect();
      document.removeEventListener("focusin", onFocus);
      document.removeEventListener("focusout", onBlur);
      stop();
    };
  }, [region]);
}
