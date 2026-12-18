// The page's own loading, said once in the header's status (design 7.12): "opening" while the screen's first reads are out, and
// "refreshing" when a refresh of the screen's own reads runs long. Neither waits for the status read, and neither moves anything:
// the header says it in the status chip's word, and the placeholder rows stay.
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

/** How long the first reads of a screen must take before the header says it is opening: a quicker opening says nothing. */
export const OPENING_NOTICE_MS = 500;
/** How long a refresh of the screen's own reads must take before the header says it is refreshing. The person's own Refresh says it at once. */
export const REFRESH_NOTICE_MS = 3000;

/** The reads the header and the shell make themselves; they are not the screen's own and never count as its opening or refresh. */
const SHELL: ReadonlySet<string> = new Set(["status", "me", "watch", "runtime-config", "setup", "ai-accounts", "ai-endpoints"]);

export type PageStatus = { phase: "opening" | "refreshing" | null; today: boolean };

/** What the screen's own reads are doing, with the delays above. `screen` is the view showing: a new one opens afresh. */
export function usePageStatus(screen: string): PageStatus {
  const client = useQueryClient();
  const [phase, setPhase] = useState<PageStatus["phase"]>(null);
  useEffect(() => {
    setPhase(null);
    const cache = client.getQueryCache();
    // An opening ends once; reads the screen starts later (a card that opens, a list that grows) are not its opening.
    let opened = false;
    let openingTimer: ReturnType<typeof setTimeout> | undefined;
    let refreshTimer: ReturnType<typeof setTimeout> | undefined;
    const look = () => {
      const own = cache.findAll({ type: "active" }).filter((query) => !SHELL.has(String(query.queryKey[0])));
      const opening = !opened && own.some((query) => query.state.status === "pending" && query.state.fetchStatus === "fetching");
      const refreshing = own.some((query) => query.state.status !== "pending" && query.state.fetchStatus === "fetching");
      if (!opening) opened = true;
      if (opening && openingTimer === undefined) openingTimer = setTimeout(() => setPhase((cur) => cur ?? "opening"), OPENING_NOTICE_MS);
      if (!opening && openingTimer !== undefined) {
        clearTimeout(openingTimer);
        openingTimer = undefined;
        setPhase((cur) => (cur === "opening" ? null : cur));
      }
      if (refreshing && !opening && refreshTimer === undefined) refreshTimer = setTimeout(() => setPhase((cur) => cur ?? "refreshing"), REFRESH_NOTICE_MS);
      if ((!refreshing || opening) && refreshTimer !== undefined) {
        clearTimeout(refreshTimer);
        refreshTimer = undefined;
        setPhase((cur) => (cur === "refreshing" ? null : cur));
      }
    };
    look();
    const unsubscribe = cache.subscribe(look);
    return () => {
      unsubscribe();
      clearTimeout(openingTimer);
      clearTimeout(refreshTimer);
    };
  }, [client, screen]);
  return { phase, today: screen === "today" };
}
