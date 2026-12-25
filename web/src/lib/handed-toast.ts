// Whether what the person just handed in will wait for their Start, a restart or an AI account: Today already has the line asking
// for it. The toast then says so, with a way to Today or to adding the account, rather than saying the assistant is on it.
import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { api } from "./api";
import type { ToastInput } from "./toasts";
import { revealOrKeep } from "./reveal";
import { settingsView, toHash } from "./views";
import { readinessOf } from "./ai-ready";
import { useWords } from "./wording";

// The tier a hand-in is read on.
const EVERYDAY_TIER = "routine";
const WAITING_FOR_START = new Set(["first_go", "catch_up_go"]);

/** What the work just handed in waits for: the person's Start, a restart (work is held until then), an AI account for everyday
 * work (Today's line asks to add one), or nothing. */
export type Waits = false | "start" | "restart" | "account";

/** Reads Today's queue afresh and says what a line on Today asks of the person before the assistant works: Start, a restart, or neither. */
export function useWaitsForStart(): () => Promise<Waits> {
  const client = useQueryClient();
  return useCallback(async () => {
    try {
      const lines = await client.fetchQuery({ queryKey: ["today", "queue", "all"], queryFn: () => api.todayQueue(), staleTime: 0 });
      if (lines.some((line) => line.kind === "restart")) return "restart";
      if (lines.some((line) => line.kind === "no_account" && (line.names ?? []).includes(EVERYDAY_TIER))) return "account";
      const start = lines.some((line) => WAITING_FOR_START.has(line.kind));
      // With no AI account of the person's own (a practice assistant counts as none), Today's line asks for one, not for Start.
      if (start) {
        const status = await client.fetchQuery({ queryKey: ["status"], queryFn: () => api.status() }).catch(() => null);
        if (readinessOf(status?.ai) === "none") return "account";
      }
      return start ? "start" : false;
    } catch {
      return false;
    }
  }, [client]);
}

/** The toast for something handed in: that the assistant is on it, that it waits for Start on Today (with a link there), or that it
 * waits for an AI account (with the button that adds one). `account`: the words for that last case, when they aren't a hand-in's. */
export function useHandedToast(): (waits: Waits, done: string, waiting: string, seeResult?: string, request?: string, account?: string) => Omit<ToastInput, "undo"> {
  const { t } = useWords();
  // `seeResult`: the label of a way to the page where the work's result will appear, offered while the assistant is working on it;
  // with `request` the way opens that work's own row there once it has one (the list opens at its top until then).
  return (waits, done, waiting, seeResult, request, account) =>
    waits === "account"
      ? { message: account ?? t("toast.handed_in_account"), action: { label: t("queue.act.add_account"), run: () => void (window.location.hash = toHash(settingsView("ai"))) } }
      : waits
      ? { message: waits === "restart" ? t("toast.handed_in_restart") : waiting, action: { label: t("toast.go_today"), run: () => void (window.location.hash = toHash("today")) } }
      : seeResult
        ? {
            message: done,
            action: {
              label: seeResult,
              run: () => {
                if (!request || !revealOrKeep("request", request)) window.location.hash = toHash("work/changed");
              },
            },
          }
        : { message: done };
}
