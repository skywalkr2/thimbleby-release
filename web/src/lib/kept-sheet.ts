// What a person had in "Hand something in" when they closed it: the words with whose they are, their own line, what they chose and
// the files they added. It is kept in this window until the sheet is opened again, handed in or discarded, the newest first. A sheet
// opened on something of its own (a paste taken from the page, a part to paste, a page's project) leaves what was kept alone.
import type { Marked } from "./own-words";

export interface KeptSheet {
  /** The sheet's own mark: handing it in after it was opened again is the same hand-in as before. */
  key: string;
  box: Marked;
  /** The words arrived as a paste taken from the page: they are shown as they are, never edited. */
  fixed: boolean;
  todo: string;
  picked: "others" | "mine" | null;
  sensitivity: "" | "internal" | "restricted";
  project: string;
  /** What the sheet said it was opened about, when a page's project opened it. */
  about: { project: string; name: string } | null;
  /** The part the paste is for, when the person came from one that couldn't be read. */
  explain: string | null;
  files: File[];
}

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

/** Forgets every kept sheet. */
export function clearSheets(): void {
  kept = [];
}
