// Saving a small form of the person's own: it rests on the version it was opened on, stays open with what was typed when the save is
// refused and says why, and stays open on what was typed while a save was out. It closes only when everything in it was saved.
import { useRef, useState } from "react";
import { useAct } from "./act";
import { staleWords, useOpenedVersion } from "./opened-version";
import { problemText } from "./problem";
import { reconcile } from "./refreshed";
import type { ToastInput } from "./toasts";
import { useWords } from "./wording";
import type { Undone } from "./undo-outcome";

type Said = Omit<ToastInput, "undo"> & { undo?: () => Promise<Undone> };

export function useFormSave<V extends Record<string, unknown>>(form: {
  /** The record the form changes: its kind, its id, and its version as the screen shows it now. */
  kind: string;
  id: string;
  version: number;
  /** Each value of the form as the record holds it now, and as the form holds it. */
  live: V;
  typed: V;
  /** What the record says now for the fields the person left alone, after a change made meanwhile. */
  take: (now: Partial<V>) => void;
  close: () => void;
}): {
  /** What the form rests on: a field that differs from this is one the person changed. */
  base: V;
  saving: boolean;
  /** Why the last save didn't happen, for an alert in the form. */
  problem: string | null;
  /** For a form whose hook outlives it: it was opened now, on what the screen shows. */
  open: () => void;
  save: <T>(run: (version: number) => Promise<T>, said: (result: T) => Said) => Promise<void>;
} {
  const act = useAct();
  const { t } = useWords();
  const opened = useOpenedVersion(form.version, form.kind);
  const [rests, setRests] = useState({ version: form.version, on: form.live });
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const typedNow = useRef(form.typed);
  typedNow.current = form.typed;
  if (rests.version !== opened.version) {
    // The form moved on to a later version: what the person left alone shows what is saved there, so the next save never puts it back.
    const { next, refreshed } = reconcile(rests.on, form.typed, form.live);
    setRests({ version: opened.version, on: form.live });
    if (refreshed.length) form.take(Object.fromEntries(refreshed.map((key) => [key, next[key]])) as Partial<V>);
  }
  return {
    base: rests.on,
    saving,
    problem,
    open: () => {
      opened.open();
      setProblem(null);
      setRests({ version: form.version, on: form.live });
    },
    save: async (run, said) => {
      if (saving) return;
      const sent = form.typed;
      const what = JSON.stringify(sent);
      setSaving(true);
      setProblem(null);
      const done = await act(
        () => run(opened.version),
        said,
        (err) => setProblem(opened.refused(err) ? t(staleWords(err, "entry.edit.stale")) : problemText(err, t)),
        { key: form.id, once: `form:${form.kind}:${form.id}:${opened.version}:${what}` },
      );
      if (done === undefined) await opened.caughtUp();
      setSaving(false);
      if (done === undefined) return;
      if (JSON.stringify(typedNow.current) === what) return form.close();
      // What was typed while the save was out is not in it: the form stays open on it, resting on what was saved.
      setRests((now) => ({ ...now, on: sent }));
      opened.saved();
    },
  };
}
