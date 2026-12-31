// "Back up now", wherever it stands (the status menu, Backups in Settings, Today's line): one backup at a time, and every one
// of its buttons shows that it runs, also when its panel was closed and opened again meanwhile.
import { useSyncExternalStore } from "react";
import { api } from "./api";

/** How long a button shows the press at the least, so that a quick backup is seen to have run. */
const SHOWN_MS = 700;

let out: Promise<unknown> | null = null;
const listeners = new Set<() => void>();
const tell = () => {
  for (const listener of listeners) listener();
};

/** Runs a backup. While one is running, a further press joins it instead of starting another. */
export function runBackup(): ReturnType<typeof api.backup> {
  if (out === null) {
    const shown = new Promise((resolve) => setTimeout(resolve, SHOWN_MS));
    const run = api.backup();
    out = run;
    tell();
    void Promise.allSettled([run, shown]).then(() => {
      if (out !== run) return;
      out = null;
      tell();
    });
  }
  return out as ReturnType<typeof api.backup>;
}

/** Forgets a running backup, so that one test's backup is never seen by the next. */
export function forgetBackup(): void {
  out = null;
  tell();
}

/** Whether a backup asked for on this screen is running. */
export function useBackingUp(): boolean {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => out !== null,
  );
}
