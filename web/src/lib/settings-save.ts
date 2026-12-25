// What follows any saved settings (the Settings screen and the guided setup steps): the question about restarting when a change needs one, a refresh of
// what the saved files change, and a toast that reads back what changed with Undo.
import { useAct } from "./act";
import { useSettingWordsFromCache } from "./setting-words";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { api, ApiError, type S } from "./api";
import { useRestart } from "./restart";
import { leaksInternals } from "./raw-data";
import { applyAppearanceChanges } from "./theme";
import { formatValue, labelForKey, undoBody, undoLists } from "./settings";
import { useToasts } from "./toasts";
import { useWords } from "./wording";
import { lastWriteMark, refreshSince, writeMark } from "./write";

const SHOWN = 3;

/** Where the newest settings fingerprint this screen knows is kept: the one a save answered with, so the next save, and an
 * Undo of an earlier one, never go out with an old one. A reload of the settings replaces it. */
const FINGERPRINT = ["settings-fingerprint"] as const;

export const rememberFingerprint = (client: QueryClient, fingerprint: string) => client.setQueryData(FINGERPRINT, fingerprint);

/** The fingerprint to save against: the newest one a save answered with, else the one the settings loaded with. */
export const knownFingerprint = (client: QueryClient, loaded?: string): string | undefined =>
  client.getQueryData<string>(FINGERPRINT) ?? loaded;

export function useAfterSave() {
  const client = useQueryClient();
  const { push } = useToasts();
  const { t, tn, has } = useWords();
  const restart = useRestart();
  const words = useSettingWordsFromCache();
  return useCallback(
    (saved: S["SettingsSaved"], opts: { message?: string; quiet?: boolean; adding?: string } = {}): Promise<void> => {
      rememberFingerprint(client, saved.fingerprint);
      // An add-on change the person just made is used by the app swapping itself in place: nothing to ask.
      if (saved.applying) restart.begin(opts.adding ?? t("restart.adding_generic"));
      else if (saved.needs_restart) restart.offer();
      // A theme or spacing saved here shows at once on this device, as the menu under the initials does.
      applyAppearanceChanges(saved.changes);
      const refreshed = refreshSince(client, lastWriteMark());
      // Removing a source or an account also removes the passwords and keys kept for it, once no Undo needs them.
      const going = saved.kept_secrets_going ?? 0;
      const minutes = saved.kept_secrets_undo_minutes ?? 0;
      const secrets = going === 0 ? "" : minutes > 0 ? tn("kept_secrets.going", going, { minutes }) : tn("kept_secrets.gone", going);
      // A warning about what was just saved (the assistant named like someone in People) is said with the confirmation.
      const warned = (saved.warnings ?? []).join(" ");
      const said = (message: string) => [message, secrets, warned].filter(Boolean).join(" ");
      // A setup step shows what it saved in its own controls: it asks for no message for each tick.
      if (opts.quiet) return refreshed;
      if (!saved.changes.length) {
        push({ message: said(opts.message ?? t("settings.nothing_changed")) });
        return refreshed;
      }
      const known = client.getQueryData<S["SettingsView"]>(["settings"])?.items ?? [];
      const label = (key: string) => labelForKey(key, known, t, has);
      // A value that is an id of the app's own (a setting that holds a person or a project) is never shown as one: the line
      // says the setting changed.
      const line = (c: S["SettingChangeView"]) => {
        // A value is said as the setting's own screen says it: a city, a language, a person, an amount of money.
        const item = known.find((i) => i.key === c.key);
        const value = item ? words.value(item, c.after) : formatValue(c.after, t);
        if (leaksInternals(value)) return t("settings.saved_changed", { label: label(c.key) });
        if (c.is_default) return t("settings.saved_default", { label: label(c.key), value });
        // What it was is said too, so the line reads as a change and not only as a state.
        const before = item && c.before !== undefined && c.before !== null && c.before !== "" ? words.value(item, c.before) : "";
        if (before && before !== value && !leaksInternals(before)) return t("settings.saved_from", { label: label(c.key), before, value });
        return t("settings.saved_line", { label: label(c.key), value });
      };
      const lines = saved.changes.slice(0, SHOWN).map(line);
      if (saved.changes.length > SHOWN) lines.push(t("settings.saved_more", { n: saved.changes.length - SHOWN }));
      push({
        message: said(opts.message ?? t("settings.saved", { changes: lines.join("; ") })),
        undo: async (confirmed) => {
          // Saves made since then moved the fingerprint on; a change made elsewhere still gets the refusal.
          const mark = writeMark();
          const undone = await putBack(client, saved);
          rememberFingerprint(client, undone.fingerprint);
          if (undone.needs_restart) restart.offer();
          applyAppearanceChanges(undone.changes);
          // Said once the server has undone it; the screens then read again, and the toast never waits for their reads.
          confirmed();
          await refreshSince(client, mark);
          return { undo: "done" };
        },
      });
      return refreshed;
    },
    [client, push, t, tn, has, restart, words],
  );
}

/** The saves of settings that read the fingerprint as they start, one at a time, in the order they were asked for: a save
 * asked for while another is under way waits for it and then reads the fingerprint that one answered with, so neither is
 * refused as out of date by the other and neither is dropped. A save that fails doesn't stop the ones behind it. */
let line: Promise<unknown> = Promise.resolve();
export function inOrder<T>(run: () => Promise<T>): Promise<T> {
  const next = line.then(run, run);
  line = next.catch(() => undefined);
  return next;
}

/** The settings as they are now, read fresh, so a save is made on what the server holds and a change made meanwhile is
 * noticed, not overwritten. The app asks for everything again whenever the server says something changed, and that
 * cancels a read that is under way; a save that waited on such a read was lost. So the read here is a request of its
 * own, which nothing cancels, and the screen's copy is brought up to date with its answer. */
export async function freshSettings(client: QueryClient): Promise<S["SettingsView"]> {
  const view = await api.settings();
  client.setQueryData(["settings"], view);
  return view;
}

/** What a save sends, without the fingerprint it goes out on. */
export interface Changes {
  changes?: Record<string, unknown>;
  reset?: string[];
}

/** The value a setting has in a read of the settings. */
export const valueIn = (view: S["SettingsView"], key: string): unknown => view.items.find((i) => i.key === key)?.value;

/** A save worked out from the settings just read, never from what a screen last drew: `how` gives what to send from what is there now. One
 * refused because the settings moved on in between is worked out again from what is there then (twice at most), so a change made at
 * the same moment is never lost and never written over. */
export async function saveOnFresh(client: QueryClient, how: (now: S["SettingsView"]) => Changes): Promise<S["SettingsSaved"]> {
  for (let attempt = 1; ; attempt += 1) {
    const now = await freshSettings(client);
    const { changes = {}, reset = [] } = how(now);
    try {
      return await api.saveSettings({ changes, reset, fingerprint: now.fingerprint });
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 409) || attempt >= 3) throw err;
    }
  }
}

/** Undoes a save. With nothing saved since, everything goes back as it was; a value changed elsewhere since is refused. A list something was
 * saved after, here or elsewhere, gets back only what this save added or took out, so the later change stays. */
async function putBack(client: QueryClient, saved: S["SettingsSaved"]): Promise<S["SettingsSaved"]> {
  const known = knownFingerprint(client, saved.fingerprint) ?? saved.fingerprint;
  const lists = undoLists(saved.changes, () => undefined) !== null;
  if (!lists || known === saved.fingerprint) {
    try {
      return await api.saveSettings(undoBody(saved.changes, known));
    } catch (err) {
      if (!lists || !(err instanceof ApiError && err.status === 409)) throw err;
    }
  }
  return inOrder(() => saveOnFresh(client, (now) => undoLists(saved.changes, (key) => valueIn(now, key)) ?? {}));
}

/** The fingerprint of the settings as they are now, read fresh, so a change made meanwhile is noticed, not overwritten. */
export function useFreshFingerprint() {
  const client = useQueryClient();
  return useCallback(async () => (await freshSettings(client)).fingerprint, [client]);
}

/** A write that saves settings and says what it saved: the toast is made the moment the server answers, as `useAct` does for its
 * own, and never after the screens' reads again (an action that waited for those before saying anything left the person without a
 * word for as long as every read on the screen took). `saved` picks the settings answer out of the write's result (none: nothing to
 * say), and `say` gives `afterSave`'s options for it. */
export function useActSaved() {
  const act = useAct();
  const afterSave = useAfterSave();
  return useCallback(
    async function actSaved<T>(
      run: () => Promise<T>,
      saved: (result: T) => S["SettingsSaved"] | null | undefined,
      say: (result: T) => Parameters<ReturnType<typeof useAfterSave>>[1],
    ): Promise<T | undefined> {
      let said: Promise<void> | undefined;
      const done = await act(async () => {
        const result = await run();
        const s = saved(result);
        if (s) said = afterSave(s, say(result));
        return result;
      });
      await said;
      return done;
    },
    [act, afterSave],
  );
}
