// What a screen holds besides its own name: the tab, the filters, the search and the page of its list. They are kept in the address,
// after a `?` in its #fragment (`#work/open?tab=done&page=2`), so a reload, a bookmark and the browser's Back all open the same rows.
// A change replaces the address in place and adds no step to the browser's history. A link to the screen itself has none of them, and
// opens it at its start; pressing one while the screen is showing leaves the screen as it is.
import { useCallback, useRef, useSyncExternalStore } from "react";

/** The screen's own part of a #fragment: what is before the `?`, without the `#`. */
export const screenPart = (hash: string): string => hash.replace(/^#/, "").split("?", 1)[0];
/** What a #fragment holds after its `?`, or nothing. */
export const heldPart = (hash: string): string => {
  const at = hash.indexOf("?");
  return at < 0 ? "" : hash.slice(at + 1);
};

let screen: string | null = null;
let held = new URLSearchParams();
const listeners = new Set<() => void>();
const tell = () => listeners.forEach((listener) => listener());

/** The values held now, for the screen the address names: another screen starts from what its own address says. */
function now(): URLSearchParams {
  const here = screenPart(window.location.hash);
  if (here !== screen) {
    screen = here;
    held = new URLSearchParams(heldPart(window.location.hash));
  }
  return held;
}

function write(): void {
  const text = held.toString();
  const hash = `#${screen ?? ""}${text ? `?${text}` : ""}`;
  if (window.location.hash === hash || (!text && !window.location.hash)) return;
  try {
    window.history.replaceState(window.history.state, "", `${window.location.pathname}${window.location.search}${hash}`);
  } catch {
    // The address can't be rewritten; the screen still holds them until it closes.
  }
}

function onHash(): void {
  const here = screenPart(window.location.hash);
  const said = heldPart(window.location.hash);
  // A plain link to the screen already showing changes nothing on it, so the address says again what the screen holds.
  if (here === screen && !said) return write();
  screen = here;
  held = new URLSearchParams(said);
  tell();
}

function subscribe(listener: () => void): () => void {
  if (listeners.size === 0) window.addEventListener("hashchange", onHash);
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0) window.removeEventListener("hashchange", onHash);
  };
}

/** What the address holds now, to go back to it later. */
export const heldNow = (): string => now().toString();

/** Opens the screen arrived at with what it held before, when its address says nothing of its own. Call it before the screen is drawn. */
export function holdAgain(text: string | undefined): void {
  if (!text || now().toString()) return;
  held = new URLSearchParams(text);
  write();
}

/** Holds several values at once; an empty one is taken out. */
export function hold(values: Record<string, string | null | undefined>): void {
  const next = new URLSearchParams(now());
  for (const [name, value] of Object.entries(values)) {
    if (value) next.set(name, value);
    else next.delete(name);
  }
  if (next.toString() === held.toString()) return;
  held = next;
  write();
  tell();
}

/** One value the address holds, and the way to change it. `start` is what the screen opens with, which the address leaves out. What a
 * screen sends after the person has gone on to another one is dropped. */
export function useHeld<V extends string = string>(name: string, start: NoInfer<V>): [V, (value: V) => void] {
  const value = (useSyncExternalStore(subscribe, () => now().get(name)) ?? start) as V;
  const at = useRef<string | null>(null);
  at.current ??= screenPart(window.location.hash);
  const set = useCallback(
    (next: V) => {
      if (screenPart(window.location.hash) === at.current) hold({ [name]: next === start ? null : next });
    },
    [name, start],
  );
  return [value, set];
}

/** Forgets what is held and takes it out of the address (the tests start clean). */
export function forgetHeld(): void {
  now();
  held = new URLSearchParams();
  write();
}
