// What waits for the person on each screen that lists it (design 7.1, 7.8): one answer from the server, read by the side
// menu for each entry's count and by each screen's side tabs for how many wait in a side. A thing on no side counts under
// every side, as it shows under every choice of the filter.
import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { api, type S } from "./api";
import { viewOf, type SideChoice } from "./sides";

export type WaitingScreen = keyof S["WaitingCounts"];

/** The counts for every screen; none until the server has answered, so nothing is shown rather than a wrong number. */
export function useWaiting(): S["WaitingCounts"] | null {
  const waiting = useQuery({ queryKey: ["waiting"], queryFn: api.waiting });
  return waiting.data ?? null;
}

/** How many wait on a screen under a side choice: all of them under All, else that side's and those on no side; under a
 * view, those in it, those on no project in its side and those on no side. */
export function waitingUnder(count: S["WaitingCount"] | null | undefined, choice: SideChoice): number {
  if (!count) return 0;
  if (choice === "all") return count.total;
  const view = viewOf(choice);
  if (view !== null) return (count.views ?? []).find((v) => v.view === view)?.count ?? 0;
  return (count.sides ?? []).find((s) => s.side === choice)?.count ?? 0;
}

/** Where Handled for you opens when followed from its count: the list holding the first of what is counted under a side choice
 * (Set aside, then Read), or none when nothing is counted, and the screen opens on Work taken care of. */
export function waitingTabUnder(count: S["WaitingCount"] | null | undefined, choice: SideChoice): "set_aside" | "read" | null {
  if (!count || waitingUnder(count, choice) === 0) return null;
  const view = viewOf(choice);
  const found = choice === "all" ? count.tab : view !== null ? (count.views ?? []).find((v) => v.view === view)?.tab : (count.sides ?? []).find((s) => s.side === choice)?.tab;
  return found === "set_aside" || found === "read" ? found : null;
}

/** How many of the counted rows each Handled list holds under a side choice (the numbers add up to the count); a list with
 * none is left out. */
export function waitingTabsUnder(count: S["WaitingCount"] | null | undefined, choice: SideChoice): Partial<Record<"set_aside" | "read", number>> {
  if (!count || waitingUnder(count, choice) === 0) return {};
  const view = viewOf(choice);
  const found = choice === "all" ? count.tabs : view !== null ? (count.views ?? []).find((v) => v.view === view)?.tabs : (count.sides ?? []).find((s) => s.side === choice)?.tabs;
  return { ...(found?.set_aside ? { set_aside: found.set_aside } : {}), ...(found?.read ? { read: found.read } : {}) };
}

/** The count to show on a side tab: a number, or none when nothing waits. */
export function useTabCounts(screen: WaitingScreen): (choice: SideChoice) => number {
  const waiting = useWaiting();
  return (choice) => waitingUnder(waiting?.[screen], choice);
}

/** A screen whose count is "new since the person last looked" is marked looked at when the person leaves it (or closes the
 * page), so what it holds is still counted as new while they are there, and starts again from when they left. */
export function useLookedAt(screen: S["LookedAt"]["screen"], on = true): void {
  useEffect(() => {
    if (!on) return;
    const mark = () => void api.looked(screen).catch(() => undefined);
    window.addEventListener("pagehide", mark);
    return () => {
      window.removeEventListener("pagehide", mark);
      mark();
    };
  }, [screen, on]);
}
