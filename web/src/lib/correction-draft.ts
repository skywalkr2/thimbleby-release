// The note a person is writing about one item of a review (design 7.7, "Correct"): kept outside the screen that draws it, so it
// survives that screen being redrawn when work arrives, its item moving to another line, or the item leaving the list. A note is
// forgotten only when it is sent or put away on purpose.

export interface CorrectionDraft {
  /** The change and the item's number in it, which say where the note will go. */
  cs: string;
  op?: number;
  /** The words of the item as the person saw them when they began, to tell when an update changed them. */
  item: string;
  note: string;
  /** Which of the note's characters were typed and which were pasted (`own-words`); without it nobody can tell. */
  marks?: string;
  /** The person chose to keep the note after being told its item changed or went. */
  kept?: boolean;
}

const drafts = new Map<string, CorrectionDraft>();

/** What names one note: the change and the item (the whole change when there is no item number). */
export function draftKey(cs: string, op?: number): string {
  return `${cs}:${op ?? "all"}`;
}

export function getDraft(key: string): CorrectionDraft | undefined {
  return drafts.get(key);
}

export function setDraft(key: string, draft: CorrectionDraft): void {
  drafts.set(key, draft);
}

export function clearDraft(key: string): void {
  drafts.delete(key);
}

/** Every note being kept, with its key. */
export function allDrafts(): [string, CorrectionDraft][] {
  return [...drafts.entries()];
}
