// What an Undo left behind (design 7.6): a note the change drafted or sent can outlive the Undo. The one shared Undo toast says
// where each stands (already sent, may have gone out, or not sent yet and still able to go), and for one that can still go it
// offers "Withdraw it". A detail that was changed since stays as it is, and that is said the same way.
// Withdrawn is said only when the server withdrew it; a refusal reads the note again and says what it is.
import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { ApiError, api, type S } from "./api";
import { useToasts, type ToastInput } from "./toasts";
import { runWrite } from "./write";
import { useWords } from "./wording";

type Kept = S["KeptAct"];
type StateName = Kept["state"];
const STATES: readonly StateName[] = ["sent", "unsure", "can_go"];

/** The acts an Undo's answer says it left, or none when the answer is of another kind (or from an older server). */
export function keptOf(result: unknown): Kept[] {
  const kept = (result as { kept?: unknown } | null | undefined)?.kept;
  return Array.isArray(kept) ? (kept as Kept[]).filter((k) => !!k && typeof k.act === "string" && STATES.includes(k.state)) : [];
}

/** How many details an Undo left as they are because they were changed since, and whether a sorting rule couldn't be put back. */
export function leftOf(result: unknown): { left: number; rules: boolean } {
  const { left, rules_left } = (result ?? {}) as { left?: unknown; rules_left?: unknown };
  return { left: Array.isArray(left) ? left.length : 0, rules: rules_left === true };
}

/** Says what an Undo left. Returns true when it had something to say (the shared "Undone." is then not added). */
export function useSayKept(): (result: unknown) => boolean {
  const { t, tn } = useWords();
  const { push } = useToasts();
  const client = useQueryClient();

  /** What the note is now, read again from the server, in the sheet's words. */
  const refusal = useCallback(
    async (id: string): Promise<string> => {
      try {
        const now = await api.readAct(id);
        if (now.status === "sent") return t("undo.kept.withdraw_sent");
        if (now.status === "sending" || now.status === "uncertain") return t("undo.kept.withdraw_unsure");
        if (now.status === "withdrawn" || now.status === "undone") return t("undo.kept.withdraw_already");
      } catch {
        // Not readable: said as the unsure case, the safe reading.
      }
      return t("undo.kept.withdraw_unsure");
    },
    [t],
  );

  const withdraw = useCallback(
    async (id: string) => {
      try {
        const done = await runWrite(client, () => api.withdrawAct(id), { kinds: ["act"] });
        // Withdrawn is said only when the server says it is.
        push(done.status === "withdrawn" ? { message: t("undo.kept.withdrawn") } : { message: await refusal(id), tone: "warn" });
      } catch (err) {
        if (err instanceof ApiError && err.status === 409) push({ message: await refusal(id), tone: "warn" });
        else push({ message: t("undo.kept.withdraw_failed"), tone: "warn" });
      }
    },
    [client, push, t, refusal],
  );

  return useCallback(
    (result: unknown) => {
      const kept = keptOf(result);
      const { left, rules } = leftOf(result);
      if (kept.length === 0 && left === 0 && !rules) return false;
      const parts = STATES.flatMap((state) => {
        const n = kept.filter((k) => k.state === state).length;
        return n > 0 ? [tn(`undo.kept.${state}`, n)] : [];
      });
      if (left > 0) parts.push(tn("undo.left", left));
      if (rules) parts.push(t("undo.rules_left"));
      const canGo = kept.filter((k) => k.state === "can_go");
      const buttons = canGo.map((k) => ({ label: t("undo.kept.withdraw"), run: () => withdraw(k.act) }));
      const toast: ToastInput = {
        message: [t("toast.undone"), ...parts].join(" "),
        action: buttons[0],
        more: buttons.slice(1),
        tone: rules || left > 0 || canGo.length > 0 || kept.some((k) => k.state === "unsure") ? "warn" : "done",
      };
      push(toast);
      return true;
    },
    [push, t, tn, withdraw],
  );
}
