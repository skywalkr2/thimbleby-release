// A message to a person that the person has edited and not sent yet (design 7.5): kept outside the screen that draws it, so
// leaving Follow-ups and coming back finds the words as they were left, wherever the message is shown (the list's detail, one
// at a time on a phone, Today's pane). It is forgotten when the message is marked sent, when the person puts the drafted words
// back, and when nothing it was about still waits; it never returns after that.
import { useCallback, useEffect, useSyncExternalStore } from "react";
import { itemKey, type MessageBase, type MessageItem } from "./message-items";

export interface EditedMessage {
  text: string;
  /** The message as it stood when the edit began. */
  base: MessageBase;
  /** The items the person said their own words cover. */
  covered: string[];
}

const kept = new Map<string, EditedMessage>();
const watchers = new Set<() => void>();

function put(key: string, value: EditedMessage | null) {
  if (value) kept.set(key, value);
  else if (!kept.delete(key)) return;
  for (const tell of watchers) tell();
}

/** Forget every edit kept. */
export function forgetEditedMessages(): void {
  for (const key of [...kept.keys()]) put(key, null);
}

function watch(tell: () => void) {
  watchers.add(tell);
  return () => void watchers.delete(tell);
}

/** What the person changed in the message named `key`, given what the message is about now (`drafted`). */
export function useEditedMessage(key: string, drafted: MessageBase) {
  const found = useSyncExternalStore(watch, () => kept.get(key) ?? null);
  // An edit about things that no longer wait belongs to a message that is over: it never opens on the next one.
  const waiting = new Set(drafted.items.map((i) => `${i.kind}:${i.id}`));
  const over = found !== null && drafted.items.length > 0 && !found.base.items.some((i) => waiting.has(`${i.kind}:${i.id}`));
  useEffect(() => {
    if (over) put(key, null);
  }, [over, key]);
  const edited = over ? null : found;
  const write = (text: string) => put(key, { text, base: edited?.base ?? drafted, covered: edited?.covered ?? [] });
  const cover = (items: MessageItem[]) => edited && put(key, { ...edited, covered: [...edited.covered, ...items.map(itemKey)] });
  const forget = useCallback(() => put(key, null), [key]);
  return { edited, write, cover, forget };
}
