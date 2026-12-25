// Several saved messages at once (design 6.12, S1b-2): the person selects messages from a list of saved mail and drafts one change
// for all of them. Each message is its own act, drafted in one change; the panel shows each one, and the person's one yes approves
// and sends every one. A sent act is taken back on its own where its channel can; one Undo in the toast takes back all of those.
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useState } from "react";
import { api, type S } from "./api";
import { useAct } from "./act";
import { problemText } from "./problem";
import { useToasts } from "./toasts";
import type { UndoOutcome } from "./undo-outcome";
import { useWords } from "./wording";
import { runWrite } from "./write";

export type BatchAction = S["ActBatchIn"]["action"];
export type Drafted = S["ActBatchView"];
type Result = S["ActBatchResultView"];

/** How long between two looks at how far the server is, and the longest it grows to while the looks fail. */
const LOOK_MS = 1000;
const LOOK_AT_MOST_MS = 8000;

/** The messages the person has ticked in a list, by the id of the saved message. */
export function useSelection() {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const toggle = useCallback(
    (id: string) =>
      setSelected((now) => {
        const next = new Set(now);
        if (!next.delete(id)) next.add(id);
        return next;
      }),
    [],
  );
  const clear = useCallback(() => setSelected(new Set()), []);
  return { selected, toggle, clear };
}

/** Draft a change for the selection, take the drafts back, or give the one yes. Nothing goes out before `approve`. */
export function useActBatch() {
  const { t, tn } = useWords();
  const run = useAct();
  const client = useQueryClient();
  const { push } = useToasts();

  /** Draft one act for each selected message; the answer says which could not be drafted and why. */
  const draft = useCallback((body: S["ActBatchIn"]) => run(() => api.draftActBatch(body)), [run]);

  /** Take every draft back at once. */
  const cancel = useCallback(
    (drafted: Drafted) => (drafted.changeset ? run(() => api.undo(drafted.changeset ?? ""), () => ({ message: t("batch.cancelled") })) : Promise.resolve(undefined)),
    [run, t],
  );

  /** Wait until every act has had its turn, saying how many are done. The server carries them out by itself: this only watches, so a
   * look that fails is made again, and leaving the page loses nothing. */
  const follow = useCallback(async (first: Result, tell?: (done: number, total: number) => void): Promise<Result> => {
    let now = first;
    for (let wait = LOOK_MS; !now.finished; ) {
      tell?.(now.done, now.results.length);
      await new Promise((resolve) => window.setTimeout(resolve, wait));
      try {
        now = { ...(await api.actBatchProgress(first.results.map((r) => r.id))) };
        wait = LOOK_MS;
      } catch {
        wait = Math.min(wait * 2, LOOK_AT_MOST_MS);
      }
    }
    // Why one was refused before its turn is only in the first answer.
    const why = new Map(first.results.map((r) => [r.id, r.reason]));
    return { ...now, results: now.results.map((r) => ({ ...r, reason: r.reason ?? why.get(r.id) ?? null })) };
  }, []);

  /** Take several sent acts back, and say how many came back, why the rest didn't, and which nobody knows about. */
  const takeBack = useCallback(
    async (ids: string[], key: string): Promise<UndoOutcome> => {
      const first = await runWrite(client, () => api.undoActBatch(ids));
      const done = await follow(first, (n, total) => push({ key, message: t("batch.undoing", { n, total }) }));
      const open = done.results.filter((r) => r.status !== "undone");
      const unsure = open.filter((r) => r.unclear);
      const left = open.filter((r) => !r.unclear);
      const back = ids.length - open.length;
      if (!open.length) {
        push({ key, message: tn("batch.result.took_back", back) });
        return { undo: "done" };
      }
      const reason = left.find((r) => r.reason)?.reason ?? t("batch.result.no_reason");
      const unclear = unsure.length > 0 ? { n: unsure.length, reason: unsure[0].reason ?? "" } : undefined;
      const again = () => takeBack(open.map((r) => r.id), key);
      if (back > 0 || (left.length > 0 && unclear)) return { undo: "partly", back, left: left.length, reason, unclear, again, key };
      return unclear ? { undo: "refused", reason: unclear.reason, unclear: true, key } : { undo: "refused", reason, key };
    },
    [client, follow, push, t, tn],
  );

  /** The one yes: every act is approved with the fingerprint the panel showed and sent by the server one after another. `tell` is given how
   * many are done while the page waits; the toast says how it went once all are, with Undo for those that can be taken back. */
  const approve = useCallback(
    async (drafted: Drafted, tell?: (done: number, total: number) => void): Promise<Result | undefined> => {
      const first = await run(
        () => api.sendActBatch({ acts: drafted.acts.map((a) => ({ id: a.id, fingerprint: a.fingerprint, acknowledged: [] })) }),
        undefined,
        (err) => push({ message: problemText(err, t), tone: "warn" }),
      );
      if (!first) return undefined;
      const done = await follow(first, tell);
      const sent = done.results.filter((r) => r.status === "sent").length;
      const unclear = done.results.filter((r) => r.unclear && r.status !== "sent").length;
      const failed = done.results.filter((r) => r.status !== "sent" && !r.unclear);
      const undoable = done.results.filter((r) => r.undoable).map((r) => r.id);
      const key = `batch:${drafted.changeset ?? drafted.acts[0]?.id ?? ""}`;
      const said = [
        sent > 0 ? tn("batch.result.done", sent) : "",
        failed.length > 0 ? tn("batch.result.failed", failed.length, { reason: failed[0].reason ?? t("batch.result.no_reason") }) : "",
        unclear > 0 ? tn("batch.result.unclear", unclear) : "",
      ].filter(Boolean);
      push({ key, message: said.join(" "), tone: failed.length + unclear > 0 ? "warn" : undefined, undo: undoable.length > 0 ? () => takeBack(undoable, key) : undefined });
      return done;
    },
    [run, follow, push, t, tn, takeBack],
  );

  return { draft, cancel, approve };
}
