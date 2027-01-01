// Running an action: call the server, say what happened in a toast (with Undo when it can be undone, and with Try again,
// which runs the same call again, when it failed), then read again what changed. It goes through `useWrite`.
import { createContext, useCallback, useContext } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ApiError, MAY_STILL_FINISH } from "./api";
import { problemText } from "./problem";
import { useFailedSaves, useToasts, type ToastInput } from "./toasts";
import { familiesFor } from "./live";
import { changedSince } from "./opened-version";
import { alreadyOut, justAnswered, justDone, refreshFamilies, runWrite, type WriteOptions } from "./write";
import { useSayKept } from "./undo-kept";
import { settled, type Undone } from "./undo-outcome";
import { useWords } from "./wording";

/** What an action names about its write: the order key and the families to read again (none named reads everything). */
export type ActWrites = Pick<WriteOptions<unknown>, "key" | "touches" | "kinds" | "once" | "also"> & {
  /** With `once`: a press asked again within a double press's time after the first answered is ignored too, for an act that records
   * something each time it is done (a chase), so a double press never records it twice. */
  settle?: boolean;
  /** Where a failure is shown: the thing's key (the row's) and its name in the person's words. A failed save is then named beside that row, with Try again, instead of a toast. */
  fail?: { id: string; what: string };
  /** What to say when the call fails, in place of the general "That didn't work": it names what failed and what is still true ("Couldn't sign out of a@example.com. You are still signed in."). The server's own reason follows it.
   * Worked out from what is read after the failure, it may also be final: said alone and with no Try again, because there is nothing left to do. */
  failure?: string | (() => Promise<{ message: string; final?: boolean }>);
  /** What to say, with no Try again, when the call was refused because the thing changed since the person looked: the same call would only be refused again. */
  changed?: (err: unknown) => string | undefined;
};

/** The acts that change no record, each with the screens that show what it did. An answer to such an act carries only what another
 * writer changed at the same moment (the assistant's own work), so the screens that show this act's own result are named here and
 * read again whatever the answer names. A new act that records nothing joins this list, and `act` is given its entry. */
export const NO_RECORD_ACTS = {
  /** Signing out: the sign-in and source screens, and what Today and the status say of them. */
  signOut: { also: ["sign-ins", "watch", "status", "today"] },
  /** Signing in again, and starting to read what an account's sign-in left unread. */
  signIn: { also: ["sign-ins", "watch", "mail-services", "status", "today"] },
  /** Reading one source or all of an account's again ("Read now", a retry of a failed read). */
  readSource: { also: ["watch", "sign-ins", "mail-services", "status", "today", "waiting"] },
  /** Checking an AI account (its test, from its card, the first-run step or a Today line). */
  checkAccount: { also: ["ai-accounts", "ai-endpoints", "status", "today", "setup"] },
  /** Reading the week ahead again. */
  readWeek: { also: ["week-ahead", "brief", "today"] },
  /** The highlights of the version now running have been seen (the page of what's new): Today's line about the update goes. */
  sawWhatsNew: { also: ["whats-new", "today"] },
} as const satisfies Record<string, ActWrites>;

/** Signing out changes no record, so an answer that names kinds (another writer's, at the same moment) must not leave the
 * sign-in and source screens unread: they are read again whatever the answer names. */
export const SIGNED_OUT_READS: ActWrites = NO_RECORD_ACTS.signOut;

/** Putting a follow-up, a question or a quiet line off, or taking that back: the write names only a signal, and a signal of any
 * other kind leaves Follow-ups and the people views alone (the stream names them for a put-off, `engine/deferral.py`), so the
 * write itself reads them again, also when the stream's news is late or the stream is down. Its Undo reads the same. */
export const PUT_OFF_WRITES: ActWrites = { also: ["followups", "people"] };

/** The go for a stage's task, and a move between stages: the write names a request, and a request of any other kind leaves the stage
 * tasks waiting for a go alone (the stream names them, `engine/stages.py`), so the write itself reads them again. */
export const STAGE_WRITES = { also: ["stages"] } as const satisfies ActWrites;

/** A part of a screen whose actions are one at a time (a row on Today): inside it, an action pressed while another of the same part is
 * still out is ignored, so a second press never sends a change twice. The value names the part. */
export const ActScope = createContext<string | null>(null);

export function useAct() {
  const client = useQueryClient();
  const scope = useContext(ActScope);
  const { push } = useToasts();
  const failed = useFailedSaves();
  const { t } = useWords();
  const sayKept = useSayKept();
  return useCallback(
    async function act<T>(
      run: () => Promise<T>,
      /** What to say once it is done; nothing is said when it returns nothing (the act only asked something back). */
      after?: (result: T) => (Omit<ToastInput, "undo"> & { undo?: () => Promise<Undone> }) | undefined,
      /** A screen that shows a failed save itself (a "Not saved" row beside what was changed) takes the failure here, and no toast is made. */
      onError?: (err: unknown) => void,
      given: ActWrites = {},
    ): Promise<T | undefined> {
      const writes: ActWrites = given.once === undefined && scope !== null ? { ...given, once: `scope:${scope}` } : given;
      // A second press of the same thing while the first is out does nothing: the change is sent once.
      if (writes.once !== undefined && (alreadyOut(client, writes.once) || (writes.settle && justAnswered(client, writes.once)))) return undefined;
      try {
        const result = await runWrite(client, run, {
          key: writes.key,
          touches: writes.touches,
          also: writes.also,
          kinds: writes.kinds,
          once: writes.once,
          // What was done is said when the server answers, before the screens read again.
          answered: (result) => {
            if (!after) return;
            const toast = after(result);
            if (!toast) return;
            const undo = toast.undo;
            push({
              ...toast,
              undo: undo
                ? async (confirmed) => {
                    // Said once the server has undone it; the screens then read again, and the toast never waits for their reads.
                    // An Undo that left a note says so itself, in one toast, and is not followed by a plain "Undone."
                    return runWrite(client, () => settled(undo), {
                      ...writes,
                      once: undefined,
                      answered: (came) => {
                        if (came.undo === "done" && !sayKept(came.answer)) confirmed();
                      },
                    });
                  }
                : undefined,
            });
          },
        });
        if (writes.fail) failed.clear(writes.fail.id);
        return result;
      } catch (err) {
        // "Changed since you looked", answered to the person's own second press of the very thing that was just saved: nothing to say. A
        // second save that holds something new is told like any other refusal.
        if (err instanceof ApiError && err.needs === "look-again" && writes.once !== undefined && justDone(client, writes.once, err.sent)) return undefined;
        if (onError) {
          onError(err);
          return undefined;
        }
        // Refused because of what the person themselves saved just before: said as that, with no Try again, which would only be refused again.
        const changed = writes.changed?.(err) ?? (err instanceof ApiError && err.own ? t("in_place.changed_own") : undefined);
        if (changed) {
          push({ message: changed, tone: "warn" });
          return undefined;
        }
        // Refused because the thing changed somewhere else since it was read: the same call would only be refused again, so what it is now
        // is read again and the person chooses again on that. Nothing is held and no Try again is offered.
        if (changedSince(err)) {
          if (writes.fail) failed.clear(writes.fail.id);
          push({ message: writes.fail ? t("state.changed.nothing_saved_named", { what: writes.fail.what }) : t("state.changed.nothing_saved"), tone: "warn" });
          const named = writes.kinds?.length ? familiesFor(writes.kinds) : null;
          const families = writes.touches ?? (named ? [...new Set([...named, ...(writes.also ?? [])])] : null);
          void refreshFamilies(client, families).catch(() => undefined);
            return undefined;
          }
        // No answer in time is not a failure: it may still finish, so it isn't said to have failed and isn't offered again.
        if (err instanceof ApiError && err.needs === MAY_STILL_FINISH) {
          push({ message: problemText(err, t), tone: "warn" });
          return undefined;
        }
        const detail = err instanceof ApiError ? err.detail : "";
        const signedOut = err instanceof ApiError && err.status === 401;
        // A save that names its row is shown beside it, naming the thing and saying nothing is lost.
        if (writes.fail && !signedOut && failed.fail(writes.fail.id, { what: writes.fail.what, reason: detail, retry: () => act(run, after, undefined, writes) })) return undefined;
        const failure = signedOut ? undefined : typeof writes.failure === "function" ? await writes.failure() : writes.failure ? { message: writes.failure } : undefined;
        const final = failure !== undefined && "final" in failure && failure.final === true;
        // A failure offers to run the same call again, except a signed-out one, which no retry can fix, and one with nothing left to do.
        push({
          message: signedOut ? t("error.signed_out") : failure ? (final ? failure.message : `${failure.message} ${detail}`.trim()) : t("error.failed", { detail }),
          tone: "warn",
          action: signedOut || final ? undefined : { label: t("action.try_again"), run: () => act(run, after, undefined, writes) },
        });
        return undefined;
      }
    },
    [client, push, failed, t, scope, sayKept],
  );
}
