// Pointing at a row on another part of the same screen: a Today line asks for the assistant's answer to be looked at,
// or a hand-in's own row in What changed (by request), or a question to be answered, or a person's group in Follow-ups, or a line of Today's queue (by its key), or a new source's intake (the list narrows to what it found), or an account's choice of how far back to read (by the account), or a source's way to look further back (by the source), and the list that holds it opens that row. The list says it handled the request; when
// none does (its row isn't on this screen), the caller does something else. A list that holds the row but hides it behind the side
// filter says which side holds it, and the person is offered that one side (never All); a target that can't be opened says why,
// naming nothing from it. Both are notes the app shows (`onRevealNote`).
import { createContext, useContext, useEffect, useRef, type RefObject } from "react";

export type Revealable = "changeset" | "request" | "question" | "person" | "nudge" | "intake" | "line" | "act" | "handled_tab" | "older_mail" | "look_back";
const EVENT = "reveal-row";

/** What a list answers when it has the row but cannot show it as things stand: `hidden` (the side filter hides it; `side` is the
 * side that holds it, `name` its name when known) or `closed` (it can't be opened, and why). */
export type RevealResult = boolean | { hidden: string; name?: string } | { closed: "forgotten" | "removed" | "missing" };

export interface RevealNote {
  type: Revealable;
  id: string;
  hidden?: { side: string; name?: string };
  closed?: "forgotten" | "removed" | "missing";
}
const notes = new Set<(note: RevealNote) => void>();

/** The app listens for what a reveal could not do, to offer the one side or say why a target stays closed. */
export function onRevealNote(listener: (note: RevealNote) => void): () => void {
  notes.add(listener);
  return () => notes.delete(listener);
}

/** Runs a list's answer: true when the row was opened; a note for the other answers (the request still counts as answered, so the
 * caller does not also send the person to another screen). */
function answer(type: Revealable, id: string, result: RevealResult): boolean {
  if (result === true) return true;
  if (result === false) return false;
  const note: RevealNote = "hidden" in result ? { type, id, hidden: { side: result.hidden, name: result.name } } : { type, id, closed: result.closed };
  for (const listener of notes) listener(note);
  return true;
}

/** Ask whichever list holds this item to open it. True when one did. */
export function reveal(type: Revealable, id: string): boolean {
  const event = new CustomEvent(EVENT, { detail: { type, id }, cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
}

let waiting: { type: Revealable; id: string; at: number } | null = null;

/** How long a request kept for a screen that was still loading waits for its list to hold the row. */
const KEPT_FOR_MS = 5000;
/** A hand-in's own row appears only once the assistant has its result, which can take far longer than a list takes to load. */
const KEPT_FOR_BY_TYPE: Partial<Record<Revealable, number>> = { request: 120_000, older_mail: 20_000, look_back: 20_000 };

/** Like `reveal`, for a caller that can take the person to the screen that holds the item: when no list on this screen
 * does, the request is kept for the list that mounts next, which opens the row. True when one did at once. */
export function revealOrKeep(type: Revealable, id: string): boolean {
  if (reveal(type, id)) return true;
  waiting = { type, id, at: Date.now() };
  return false;
}

/** Whether a row was just asked for on the screen about to open. That row takes the cursor there, so the place the person left on that
 * screen earlier is not put back. */
export const rowAwaited = (): boolean => !!waiting && Date.now() - waiting.at < KEPT_FOR_MS;

/** Answer requests for one kind of item: `handle` opens the row and returns true, or returns false when it has no such row. */
export function useReveal(type: Revealable, handle: (id: string) => RevealResult): void {
  const latest = useRef(handle);
  latest.current = handle;
  // A request kept for this screen that its list could not answer yet (the rows were still loading) is tried again as the
  // screen changes, for a short time.
  const retry = useRef<{ id: string; until: number } | null>(null);
  useEffect(() => {
    const kept = retry.current;
    if (kept && (Date.now() > kept.until || answer(type, kept.id, latest.current(kept.id)))) retry.current = null;
  });
  useEffect(() => {
    const onReveal = (event: Event) => {
      const detail = (event as CustomEvent<{ type: Revealable; id: string }>).detail;
      if (detail?.type === type && !event.defaultPrevented && answer(type, detail.id, latest.current(detail.id))) event.preventDefault();
    };
    window.addEventListener(EVENT, onReveal);
    if (waiting?.type === type) {
      const kept = waiting;
      waiting = null;
      if (!answer(type, kept.id, latest.current(kept.id))) retry.current = { id: kept.id, until: Date.now() + (KEPT_FOR_BY_TYPE[type] ?? KEPT_FOR_MS) };
    }
    return () => window.removeEventListener(EVENT, onReveal);
  }, [type]);
}

function showRowControl(row: HTMLElement, control: HTMLElement): void {
  row.scrollIntoView?.({ block: "nearest" });
  control.focus();
}

/** Bring a row into view and give it focus. */
export function showRow(row: HTMLElement | null, focusInside = false): void {
  if (!row) return;
  row.scrollIntoView?.({ block: "nearest" });
  // The cursor goes to the row's first field; a row with none gives it to its first button.
  const inner = focusInside ? (row.querySelector<HTMLElement>("textarea, input, [data-ui=select]") ?? row.querySelector<HTMLElement>("button")) : null;
  (inner ?? row).focus();
}

/** The line another part of the screen sent the person to, while it is still the one shown, and whether its row has taken the cursor
 * yet. The row takes the cursor the first time it is drawn, and again each time it is drawn afresh (as a fold opens) when the cursor
 * has been left on nothing. */
export interface ShownLineState {
  key: string | null;
  taken: { current: string | null };
}
export const ShownLine = createContext<ShownLineState>({ key: null, taken: { current: null } });

// The control (its `data-key`) of the shown row that takes the cursor the first time instead of the row itself: the one the person was
// on before the line was asked for, when they come back to it.
let preferredControl: string | null = null;
export function preferControl(control: string | null): void {
  preferredControl = control;
}

/** A queue row's part of it: when this row is the shown line it takes the cursor, and after that only from nothing: never from a
 * field or a control the person moved to. */
export function useShownLineCursor(key: string, ref: RefObject<HTMLElement | null>): void {
  const shown = useContext(ShownLine);
  useEffect(() => {
    const row = ref.current;
    if (shown.key !== key || !row) return;
    if (shown.taken.current !== key) {
      shown.taken.current = key;
      const control = preferredControl;
      preferredControl = null;
      const inner = control ? row.querySelector<HTMLElement>(`[data-key="${CSS.escape(control)}"]`) : null;
      // A cursor already inside the row (put there by the caller) stays where it is.
      if (!row.contains(document.activeElement)) {
        if (inner) showRowControl(row, inner);
        else showRow(row);
      }
      return;
    }
    const at = document.activeElement;
    if (!at || at === document.body || at.tagName === "MAIN") showRow(row);
  }, [shown, key, ref]);
}
