// Editing a few settings from a screen that is not Settings (the catalog fields on Add-ons, the message style on
// Follow-ups, the glossary on Knowledge): each is saved as it is changed, against the settings as they are now, with the
// same read-back and Undo as on Settings. A list is changed, never sent whole from what was drawn: what to add or take out is worked
// out in the saving queue from the settings just read. A single value goes with the value it was drawn from: one changed
// elsewhere meanwhile is refused in plain words. What is typed while a save runs stays.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { api, ApiError } from "./api";
import { problemText } from "./problem";
import { fromDraft, mergeLists, toDraft, type Draft, type Item } from "./settings";
import { inOrder, saveOnFresh, useAfterSave, valueIn, type Changes } from "./settings-save";
import { useWords } from "./wording";

/** The value was changed elsewhere since the control was drawn. */
class Clash extends Error {}

const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

export function useSettingEdits() {
  const { t } = useWords();
  const client = useQueryClient();
  const afterSave = useAfterSave();
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  /** What each control being edited holds; the ref is the newest, for a save that answers while the person types on. */
  const [edits, setEdits] = useState<Record<string, Draft>>({});
  const drafts = useRef(new Map<string, Draft>());
  const [problems, setProblems] = useState<Record<string, string>>({});
  /** For each setting being edited, the value its control was drawn from when the edit began. */
  const began = useRef(new Map<string, unknown>());
  /** For each setting with a save on its way, the value the last one asks for. */
  const going = useRef(new Map<string, { wanted: unknown }>());
  const items = settings.data?.items ?? [];
  const item = (key: string): Item | undefined => items.find((i) => i.key === key);
  const draftOf = (it: Item): Draft => (it.key in edits ? edits[it.key] : toDraft(it));
  /** The value a control's next save is made from: the one an earlier save still on its way asked for, else the one it was drawn from. */
  const drawnFrom = (key: string, drawn: unknown): unknown => (going.current.has(key) ? going.current.get(key)!.wanted : began.current.has(key) ? began.current.get(key) : drawn);
  const edit = (key: string, draft: Draft) => {
    if (!began.current.has(key)) began.current.set(key, item(key)?.value);
    drafts.current.set(key, draft);
    setEdits(Object.fromEntries(drafts.current));
    setProblems((all) => (all[key] ? { ...all, [key]: "" } : all));
  };
  /** Lets go of what a control holds, unless it is no longer what was sent: that was typed since, and stays. */
  const forget = (key: string, sent?: Draft) => {
    if (sent !== undefined && drafts.current.get(key) !== sent) return;
    drafts.current.delete(key);
    began.current.delete(key);
    setEdits(Object.fromEntries(drafts.current));
  };
  /** Saves what `how` works out from the settings just read, in turn, and reads it back; the problem, if any, is told on `key`. */
  const run = async (key: string, how: Parameters<typeof saveOnFresh>[1], message?: string, saved?: () => void) => {
    setProblems((all) => ({ ...all, [key]: "" }));
    try {
      // One at a time: a change made while an earlier one is being saved is worked out after it, from what it left.
      await inOrder(async () => {
        const done = await saveOnFresh(client, how);
        saved?.();
        await afterSave(done, message ? { message } : {});
      });
      return true;
    } catch (err) {
      const moved = err instanceof Clash || (err instanceof ApiError && err.status === 409);
      if (moved) void client.invalidateQueries({ queryKey: ["settings"] });
      setProblems((all) => ({ ...all, [key]: moved ? t("settings.changed_since_opened") : err instanceof ApiError && err.detail ? err.detail : problemText(err, t) }));
      return false;
    }
  };
  /** Changes a list (or a map) by what to add or take out: `how` gives the new one from the one that is there when the save's turn comes. */
  const change = (key: string, how: (now: unknown) => unknown, message?: string) => run(key, (now) => ({ changes: { [key]: how(valueIn(now, key)) } }), message);
  /** Saves what a control gives: `wanted` is the value asked for, `sent` what the control held (none for a button or a reset), and `how` is
   * told what the setting holds now. What it gives back is the value a control still being typed in goes on from. */
  const put = async (key: string, wanted: unknown, sent: Draft | undefined, how: (now: unknown) => Changes, goesOn: (saved: boolean, now: unknown) => unknown, message?: string) => {
    const mine = { wanted };
    going.current.set(key, mine);
    let found: unknown;
    let read = false;
    const saved = await run(
      key,
      (now) => {
        found = valueIn(now, key);
        read = true;
        return how(found);
      },
      message,
      () => {
        if (sent !== undefined) forget(key, sent);
      },
    );
    if (going.current.get(key) === mine) going.current.delete(key);
    if (drafts.current.has(key) && (read || saved)) began.current.set(key, goesOn(saved, found));
    return saved;
  };
  /** A single value goes with the one it was drawn from, `from`: another value there by now, not the one asked for, is a clash. */
  const single = (key: string, body: Changes, wanted: unknown, from: unknown, sent?: Draft, message?: string) =>
    put(
      key,
      wanted,
      sent,
      (now) => {
        if (!same(now, from) && !same(now, wanted)) throw new Clash();
        return body;
      },
      (saved, now) => (saved ? wanted : now),
      message,
    );
  /** Saves one value a button gives, not a control the person typed in. */
  const save = (key: string, value: unknown, message?: string) => single(key, { changes: { [key]: value } }, value, drawnFrom(key, item(key)?.value), undefined, message);
  /** Saves what a control holds, unless it is what is saved already or can't be read yet. */
  const commit = async (it: Item, draft: Draft) => {
    const parsed = fromDraft(it, draft);
    if (!parsed.ok) return;
    const from = drawnFrom(it.key, it.value);
    const was = fromDraft(it, toDraft({ ...it, value: from as Item["value"] }));
    if (was.ok && same(was.value, parsed.value)) return forget(it.key);
    if (it.type === "list" && was.ok) {
      // The lines the person added and took out, on whatever the list holds by then.
      const [old, mine] = [was.value as string[], parsed.value as string[]];
      const merged = (now: unknown) => mergeLists(old, mine, Array.isArray(now) ? now.map(String) : []);
      await put(it.key, mine, draft, (now) => ({ changes: { [it.key]: merged(now) } }), (saved) => (saved ? mine : old));
      return;
    }
    await single(it.key, { changes: { [it.key]: parsed.value } }, parsed.value, from, draft);
  };
  const reset = (it: Item) => {
    const from = drawnFrom(it.key, it.value);
    forget(it.key);
    return single(it.key, { reset: [it.key] }, it.default, from);
  };
  return { ready: settings.isSuccess, item, items, draftOf, edit, commit, reset, save, change, problems };
}
