// What a person had in "Hand something in" when they closed it: the words with whose they are, their own line, what they chose and
// the files they added. It is kept in this window until the sheet is opened again, handed in or discarded, the newest first. A sheet
// opened on something of its own (a paste taken from the page, a part to paste, a page's project) leaves what was kept alone.
import { typedText, wordsLeft, type Marked } from "./own-words";
import type { S } from "./api";

export interface KeptSheet {
  /** The sheet's own mark: handing it in after it was opened again is the same hand-in as before. */
  key: string;
  box: Marked;
  /** The words arrived as a paste taken from the page: they are shown as they are, never edited. */
  fixed: boolean;
  /** The person's own line, with what of it was pasted. */
  todo: Marked;
  picked: "others" | "mine" | null;
  sensitivity: "" | "internal" | "restricted";
  project: string;
  /** What the sheet said it was opened about, when a page's project opened it. */
  about: { project: string; name: string } | null;
  /** The part the paste is for, when the person came from one that couldn't be read. */
  explain: string | null;
  files: File[];
  /** What is in it was left when the rest went (`leftOver`), so the sheet says it isn't handed in. */
  left?: Left | null;
}

/** What stayed in a sheet that was handed in while the person went on with it: words or files they added, only another choice, or, where
 * the words that went were changed themselves, all of it. */
export type Left = "added" | "chose" | "changed";

let kept: KeptSheet[] = [];

export function keepSheet(sheet: KeptSheet): void {
  kept = [...kept.filter((one) => one.key !== sheet.key), sheet];
}

/** The newest kept sheet. It stays kept while it is open again, until it is handed in, cancelled or closed empty. */
export function newestSheet(): KeptSheet | null {
  return kept[kept.length - 1] ?? null;
}

export function dropSheet(key: string): void {
  kept = kept.filter((one) => one.key !== key);
}

/** What of a sheet is still the person's to hand in once `sent`, the same sheet at the press, has gone; null when that was all of it. */
export function leftOver(now: KeptSheet, sent: KeptSheet): KeptSheet | null {
  const words = wordsLeft(now.box, sent.box);
  const line = wordsLeft(now.todo, sent.todo);
  const files = now.files.filter((file) => !sent.files.includes(file));
  if (words.whole || line.whole) return { ...now, files, left: "changed" };
  const rest = { ...now, box: words.box, fixed: now.fixed && words.box.text !== "", todo: line.box, explain: null, files };
  // Their own line with nothing beside it any more is what they have to say.
  if (rest.box.text === "" && rest.todo.text !== "" && !files.length) return { ...rest, box: line.box, todo: typedText(""), picked: null, left: "added" };
  if (rest.box.text !== "" || files.length) return { ...rest, left: "added" };
  const chose = now.picked !== sent.picked || now.sensitivity !== sent.sensitivity || now.project !== sent.project;
  return chose ? { ...rest, left: "chose" } : null;
}

/** The sheets on their way to the server, by their mark, each as it was at the press. */
const onItsWay = new Map<string, KeptSheet>();

/** A sheet that is open now: it is told how a hand-in of it ended, whichever opening of it was the one pressed. */
export interface OpenSheet {
  now: () => KeptSheet;
  handed: (made: S["HandedSheet"], sent: KeptSheet, left: KeptSheet | null) => void;
  notSent: (why: string) => void;
}
const openSheets = new Map<string, OpenSheet>();

export function sheetOpened(key: string, sheet: OpenSheet): () => void {
  openSheets.set(key, sheet);
  return () => void (openSheets.get(key) === sheet && openSheets.delete(key));
}

export function sheetSent(sheet: KeptSheet): void {
  onItsWay.set(sheet.key, sheet);
}

/** What went when this sheet was pressed, while its answer is still to come. */
export function sentOf(key: string): KeptSheet | null {
  return onItsWay.get(key) ?? null;
}

/** The sheet was handed in: only what went leaves it, whether it is open, closed, or closed and opened again. Gives what stayed of a closed
 * one, for the message to say. */
export function sheetHanded(key: string, made: S["HandedSheet"]): Left | null {
  const sent = onItsWay.get(key);
  onItsWay.delete(key);
  if (!sent) return null;
  const open = openSheets.get(key);
  const put = kept.find((one) => one.key === key);
  dropSheet(key);
  if (open) {
    open.handed(made, sent, leftOver(open.now(), sent));
    return null;
  }
  const left = put ? leftOver(put, sent) : null;
  if (left && left.left !== "chose") keepSheet({ ...left, key: newKey() });
  return left?.left ?? null;
}

/** The sheet didn't go: an open one says why. Tells whether it is open, was closed with something in it, or was let go. */
export function sheetNotSent(key: string, why: string): "open" | "kept" | "gone" {
  onItsWay.delete(key);
  const open = openSheets.get(key);
  open?.notSent(why);
  return open ? "open" : kept.some((one) => one.key === key) ? "kept" : "gone";
}

/** A mark for one sheet, so pressing Hand in again after an answer that never came doesn't hand it in twice. */
export const newKey = (): string => `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;

/** Forgets every kept sheet. */
export function clearSheets(): void {
  kept = [];
  onItsWay.clear();
}
