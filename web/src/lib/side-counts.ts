// How many wait under each choice of the side filter on the screen showing (design 6.32, 7.1). The one "Filter by side" control
// is in the header, apart from the screens; a screen that counts what waits under a choice hands its counts here while it is
// drawn, and the control reads them beside each choice. A screen that counts nothing hands nothing, and the choices then show no
// number. The counts are the screen's own (what its list or tab holds), never a second count made here.
import { useEffect, useSyncExternalStore } from "react";
import { UNASSIGNED, useSideFilter, type SideChoice } from "./sides";

type Counts = Readonly<Record<string, number>>;

const NONE: Counts = Object.freeze({});
let shown: Counts = NONE;
// Which drawing of a screen the counts are from, so a screen that goes away clears only its own.
let owner: object | null = null;
const listeners = new Set<() => void>();

function publish(next: Counts, from: object | null): void {
  shown = next;
  owner = from;
  for (const listener of listeners) listener();
}

/** Every choice the filter holds now: All, each side, each view and "not assigned" when it is offered. */
function choicesOf(filter: ReturnType<typeof useSideFilter>): SideChoice[] {
  return ["all", ...filter.options.map((o) => o.id), ...filter.views.map((v) => v.id), ...(filter.unassigned ? [UNASSIGNED] : [])];
}

/** A screen hands how many wait under each choice (`count`), or nothing (`null`). Only the counts that change are passed on, so
 * the header is drawn again only when a number does. */
export function useSideCounts(count: ((choice: SideChoice) => number) | null): void {
  const filter = useSideFilter();
  const counts: Record<string, number> | null = count && filter.offered ? Object.fromEntries(choicesOf(filter).map((c) => [c, count(c)])) : null;
  const key = counts ? JSON.stringify(counts) : "";
  useEffect(() => {
    const me = {};
    publish(key ? (JSON.parse(key) as Counts) : NONE, me);
    return () => {
      if (owner === me) publish(NONE, null);
    };
  }, [key]);
}

/** How many wait under a choice on the screen showing, or 0 when the screen counts nothing. */
export function useShownSideCounts(): (choice: SideChoice) => number {
  const counts = useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => shown,
  );
  return (choice) => counts[choice] ?? 0;
}
