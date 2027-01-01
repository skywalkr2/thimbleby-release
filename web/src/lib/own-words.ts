// Whose words are in a box that takes typing and pasting: every character is remembered as typed or brought in from somewhere else
// (pasted, dropped), so words the person typed are theirs, words they brought in are not, and a box holding both is known to be mixed.
// Nothing here reads the words themselves.
import { useCallback, useRef, useState } from "react";

const TYPED = "t";
const BROUGHT = "b";

/** A box's text, and for each character whether it was typed or brought in. */
export interface Marked {
  text: string;
  marks: string;
}

/** What the box can say of its author: the person's own, someone else's, or both kinds of words in it. */
export type Author = "empty" | "mine" | "others" | "mixed";

/** Changes the browser names as typing, dictation or a correction; a deletion brings nothing in. Anything it doesn't name so (a paste, a
 * drop, an undo that puts a paste back) counts as brought in once it is more than one character, so outside words never pass as typed. */
const TYPING = /^(insertText|insertComposition|insertFromComposition|insertLineBreak|insertParagraph|insertReplacementText|insertDictation|insertFromDictation|delete)/;

/** How many characters two texts begin with alike, and how many of the rest they end with alike. */
function alike(before: string, next: string): { start: number; end: number } {
  const shorter = Math.min(before.length, next.length);
  let start = 0;
  while (start < shorter && before[start] === next[start]) start += 1;
  let end = 0;
  while (end < shorter - start && before[before.length - 1 - end] === next[next.length - 1 - end]) end += 1;
  return { start, end };
}

/** The box after a change of `kind` (the browser's own name for it): what was kept keeps its marks, what is new gets one of its own. */
export function changed(before: Marked, next: string, kind?: string): Marked {
  const { start, end } = alike(before.text, next);
  const added = next.length - start - end;
  const mark = (kind ? TYPING.test(kind) : added <= 1) ? TYPED : BROUGHT;
  return { text: next, marks: before.marks.slice(0, start) + mark.repeat(added) + before.marks.slice(before.text.length - end) };
}

/** The most pasted words of one line that go with what the person typed around them: a name, a number, a link, an address. */
export const FEW_PASTED_WORDS = 6;

/** How many words a text has: a number is one word however it is spaced ("+44 20 7946 0958"), and so is a run of marks. */
const wordsOf = (text: string): number => text.split(/\s+/).filter(Boolean).filter((word, i, all) => /\p{L}/u.test(word) || i === 0 || /\p{L}/u.test(all[i - 1])).length;

const wordsIn = (box: Marked, mark: string): number => wordsOf(Array.from(box.text, (char, i) => (box.marks[i] === mark ? char : " ")).join(""));

/** The fewest words that can say something on their own ("Osric approves invoices"); fewer are a name, a number or a link. */
const SAYS_SOMETHING = 3;

/** Whether words brought in after what introduces them ("Ship it to:") are an address or a short list and say nothing themselves: two parts or
 * more between commas, each no longer than a street's name. */
const onlyLists = (words: string): boolean => {
  const parts = words.trim().replace(/[.!?…]+$/, "").split(",").map((p) => p.split(/\s+/).filter((w) => /\p{L}/u.test(w)).length);
  return parts.length > 1 && !/[.!?…;:]/.test(words.trim().slice(0, -1)) && parts.every((n) => n < SAYS_SOMETHING);
};

/** Whether words brought into a line are a sentence of their own there, however few: they end as one, or they begin one that they fill
 * or that is longer than a name. Such words say something themselves, so the typed ones around them never make them the person's. */
function ownSentence(line: Marked): boolean {
  for (const run of line.marks.matchAll(new RegExp(`${BROUGHT}+`, "g"))) {
    const words = line.text.slice(run.index, run.index + run[0].length);
    const many = words.split(/\s+/).filter((word) => /\p{L}/u.test(word)).length;
    if (many < SAYS_SOMETHING) continue;
    if (/\p{L}.*[:–—-]\s*$/u.test(line.text.slice(0, run.index)) && onlyLists(words)) continue;
    // Quote marks and brackets the person typed around the words don't make them part of the sentence they typed.
    const begins = /(^|[.!?…:;–—-]["'”’)]*)\s*["'“‘«([]*\s*$/.test(line.text.slice(0, run.index));
    const ends = /[.!?…]["'”’)]*\s*$/.test(words);
    const stops = /^\s*["'”’»)\]]*\s*($|[.!?…])/.test(line.text.slice(run.index + run[0].length));
    if (ends || (begins && (stops || many > SAYS_SOMETHING))) return true;
  }
  return false;
}

/** The box with a few pasted words inside a sentence the person typed counted as part of that sentence. Only words pasted into one
 * line, no more than the limit, fewer than the words typed around them and no sentence of their own: a pasted line on its own, and any
 * line of a longer paste, stay what they are. */
function settled(box: Marked): Marked {
  let marks = "";
  let start = 0;
  for (const line of box.text.split("\n")) {
    const end = start + line.length;
    const own = box.marks.slice(start, end);
    const part = { text: line, marks: own };
    const pasted = wordsIn(part, BROUGHT);
    const ofLonger = box.marks[start - 1] === BROUGHT || box.marks[end] === BROUGHT;
    const few = !ofLonger && pasted <= FEW_PASTED_WORDS && pasted < wordsIn(part, TYPED) && !ownSentence(part);
    marks += (few ? TYPED.repeat(line.length) : own) + (box.marks[end] ?? "");
    start = end + 1;
  }
  return { text: box.text, marks };
}

const count = (box: Marked, mark: string): number => Array.from(box.marks).filter((m, i) => m === mark && box.text[i].trim() !== "").length;

/** Whether anything in a box was brought in, however little, whoever its words count as. */
export const holdsPasted = (box: Marked): boolean => count(box, BROUGHT) > 0;

export function authorOf(of: Marked): Author {
  const box = settled(of);
  const typed = count(box, TYPED);
  const brought = count(box, BROUGHT);
  if (typed === 0 && brought === 0) return "empty";
  if (brought === 0) return "mine";
  return typed === 0 ? "others" : "mixed";
}

/** The two parts of a box that holds both kinds of words: the whole lines the person typed, and everything else. A line that holds more
 * than a few pasted words (`settled`) goes with what was brought in, so outside words never pass as typed. An empty line stays with the
 * line above it. */
export function apart(of: Marked): { typed: string; brought: string; mixed?: true } {
  const box = settled(of);
  // A few pasted words that go with the person's own still say so, however few: what reaches further than the work asks first.
  let mixed = false;
  const sides: Record<"typed" | "brought", string[]> = { typed: [], brought: [] };
  let side: keyof typeof sides | null = null;
  let start = 0;
  for (const line of box.text.split("\n")) {
    const words = { text: line, marks: box.marks.slice(start, start + line.length) };
    start += line.length + 1;
    if (line.trim() !== "") side = count(words, BROUGHT) === 0 ? "typed" : "brought";
    if (side === "typed" && holdsPasted({ text: line, marks: of.marks.slice(start - line.length - 1, start - 1) })) mixed = true;
    if (side) sides[side].push(line);
  }
  return { typed: sides.typed.join("\n").trim(), brought: sides.brought.join("\n").trim(), ...(mixed ? { mixed: true } : {}) };
}

/** What a note box sends: the words the person typed, and what they pasted, which goes beside them as outside content. `mixed` says a few
 * pasted words stand among the typed ones. */
export interface Said {
  typed: string;
  pasted: string;
  mixed?: boolean;
}

export function saidIn(box: Marked): Said {
  const { typed, brought, mixed } = apart(box);
  return { typed, pasted: brought, ...(mixed ? { mixed } : {}) };
}

/** What was pasted, as a request carries it: nothing at all when nothing was. */
export const pastedIn = (said: Said): { pasted?: string; brought?: true } => ({
  ...(said.pasted ? { pasted: said.pasted } : {}),
  ...(said.mixed ? { brought: true } : {}),
});

/** The same for a note sent with an act, and for an answer: none when there is nothing to send. */
export const noteBody = (said?: Said): { note: string; pasted?: string; brought?: true } | undefined =>
  said && (said.typed || said.pasted) ? { note: said.typed, ...pastedIn(said) } : undefined;
export const answerBody = (said?: Said): { text: string; pasted?: string; brought?: true } => ({ text: said?.typed ?? "", ...(said ? pastedIn(said) : {}) });

/** Words that open a box as the person's own, and words that open it with no telling whose they are, which count as brought in. */
export const typedText = (text: string): Marked => ({ text, marks: TYPED.repeat(text.length) });
export const broughtText = (text: string): Marked => ({ text, marks: BROUGHT.repeat(text.length) });

/** What a box holds beyond `sent`, once that has gone: the words put in at one place, from the start of a word that was being typed. `whole`
 * when the words that went were changed themselves ("1500" made "15.00", "50" made "50%", a word replaced), so no part alone says what the
 * person means now: then it is all of the box. Space between words and a full stop at the end change nothing. */
export function wordsLeft(now: Marked, sent: Marked): { box: Marked; whole: boolean } {
  const none = { box: { text: "", marks: "" }, whole: false };
  const spaced = (box: Marked) => box.text.trim().replace(/\s+/g, " ");
  if (spaced(now) === spaced(sent)) return none;
  const { start, end } = alike(sent.text, now.text);
  if (sent.text.trim() !== "" && start + end < sent.text.length) return { box: now, whole: true };
  let from = start;
  let to = now.text.length - end;
  const added = now.text.slice(from, to);
  const solid = (at: number) => at >= 0 && at < now.text.length && /\S/.test(now.text[at]);
  const before = solid(from - 1);
  const after = solid(to);
  if (/^\s*\.\s*$/.test(added) && now.text.slice(to).trim() === "") return none;
  if (sent.text.trim() !== "") {
    const touched = (before && solid(from) ? (/\S+$/.exec(now.text.slice(0, from))?.[0] ?? "") : "") + (after && solid(to - 1) ? (/^\S+/.exec(now.text.slice(to))?.[0] ?? "") : "");
    if ((before && after) || /\d/.test(touched) || !/[\p{L}\p{N}]/u.test(added)) return { box: now, whole: true };
  }
  if (solid(from)) while (solid(from - 1)) from -= 1;
  if (solid(to - 1)) while (solid(to)) to += 1;
  while (from < to && !solid(from)) from += 1;
  while (to > from && !solid(to - 1)) to -= 1;
  return { box: part(now, from, to), whole: false };
}

/** One change of a box, kept so the box before it can be told again: where it was, how much it put there and what it took away. */
interface Step {
  start: number;
  added: number;
  removed: Marked;
}

/** A box with what it takes to give the person's own words back to them: every change made to it since it opened, and what was last cut
 * from it (each text the cut can have been: "the cat the dog" less one "the" doesn't say which one went). */
export interface Kept {
  box: Marked;
  steps: Step[];
  cut: Marked[];
}

export const opened = (box: Marked): Kept => ({ box, steps: [], cut: [] });

/** The fewest characters a paste must hold to be told as a copy of what stands in the box: fewer could stand there by chance. */
const LEAST_COPIED = 4;
/** The most places a cut and a paste are compared at; a text that repeats itself more than that counts as brought in. */
const MOST_PLACES = 500;

const part = (box: Marked, from: number, to?: number): Marked => ({ text: box.text.slice(from, to), marks: box.marks.slice(from, to) });
const joined = (...parts: Marked[]): Marked => ({ text: parts.map((p) => p.text).join(""), marks: parts.map((p) => p.marks).join("") });

/** Several tellings of one text as one: a character is typed only when every one of them says so. */
const agreed = (all: Marked[]): Marked | null =>
  all.length === 0 ? null : all.reduce((a, b) => (a.marks === b.marks ? a : { text: a.text, marks: Array.from(a.marks, (m, i) => (m === TYPED && b.marks[i] === TYPED ? TYPED : BROUGHT)).join("") }));

/** The earlier states of the box that read exactly `text`, as one; none when it never read so. */
function heldBefore(kept: Kept, text: string): Marked | null {
  const found: Marked[] = [];
  let at = kept.box;
  for (let i = kept.steps.length - 1; i >= 0; i -= 1) {
    const { start, added, removed } = kept.steps[i];
    at = joined(part(at, 0, start), removed, part(at, start + added));
    if (at.text === text) found.push(at);
  }
  return agreed(found);
}

/** Every text a cut from `before` that left `next` can have taken, with its marks. */
function cutFrom(before: Marked, next: string): Marked[] {
  const size = before.text.length - next.length;
  if (size <= 0) return [];
  const { start, end } = alike(before.text, next);
  if (start + end < next.length) return [];
  let from = start;
  while (from > 0 && before.text[from - 1] === before.text[from - 1 + size]) from -= 1;
  return start - from >= MOST_PLACES ? [] : Array.from({ length: start - from + 1 }, (_, i) => part(before, from + i, from + i + size));
}

/** The box after words that stand in it already were pasted into it again: a copy of what the person typed there is as much theirs. Only a
 * whole word or more counts, and only when every place that reads so was typed; none for any other paste. */
function copiedWithin({ box, cut }: Kept, next: string): Marked | null {
  const { start, end } = alike(box.text, next);
  const put = next.slice(start, next.length - end);
  const words = put.trim();
  if (words.length < LEAST_COPIED) return null;
  let places = 0;
  for (let at = box.text.indexOf(words); at >= 0; at = box.text.indexOf(words, at + 1)) {
    places += 1;
    if (places > MOST_PLACES || box.marks.slice(at, at + words.length).includes(BROUGHT)) return null;
  }
  // What was just taken out of it counts as standing in it, whatever the browser did to the space around it.
  const taken = cut.length > 0 && cut.every((c) => c.text.trim() === words && !c.marks.includes(BROUGHT));
  if (places === 0 && !taken) return null;
  return joined(part(box, 0, start), typedText(put), part(box, box.text.length - end));
}

/** The box after what was cut from it was pasted back unchanged, in the place of a selection or not; none when `next` is no such paste. */
function pastedBack(kept: Kept, next: string): Marked | null {
  const { box, cut } = kept;
  if (cut.length === 0) return null;
  const size = cut[0].text.length;
  const over = box.text.length + size - next.length;
  if (over < 0) return null;
  let first = 0;
  while (first < box.text.length && box.text[first] === next[first]) first += 1;
  let last = 0;
  while (last < box.text.length && box.text[box.text.length - 1 - last] === next[next.length - 1 - last]) last += 1;
  const from = Math.max(0, next.length - size - last);
  const to = Math.min(first, box.text.length - over);
  if ((to - from + 1) * cut.length > MOST_PLACES) return null;
  const found: Marked[] = [];
  for (let at = from; at <= to; at += 1) {
    const words = next.slice(at, at + size);
    for (const c of cut) if (c.text === words) found.push(joined(part(box, 0, at), c, part(box, at + over)));
  }
  return agreed(found);
}

/** What takes words out of a box to put them somewhere, and what puts words in from somewhere: by the keys or menu, or by dragging. */
const TAKEN_OUT = new Set(["deleteByCut", "deleteByDrag"]);
const PUT_IN = new Set(["insertFromPaste", "insertFromDrop"]);

/** The box after a change, with what it held before in mind. An undo or a redo that returns it to an earlier state brings back that
 * state's marks, and words cut or copied from it and pasted back unchanged, or dragged to another place in it, keep theirs. Anything else is as `changed` says, so whatever else is
 * brought in counts as brought in, a paste put back by an undo among it; where it can't be told, it is brought in. */
export function after(kept: Kept, next: string, kind?: string): Kept {
  const before = kept.box;
  const known = kind === "historyUndo" || kind === "historyRedo" ? heldBefore(kept, next) : PUT_IN.has(kind ?? "") ? (pastedBack(kept, next) ?? copiedWithin(kept, next)) : null;
  const box = known ?? changed(before, next, kind);
  const { start, end } = known ? { start: 0, end: 0 } : alike(before.text, next);
  const step = { start, added: next.length - start - end, removed: part(before, start, before.text.length - end) };
  return { box, steps: [...kept.steps, step], cut: TAKEN_OUT.has(kind ?? "") ? cutFrom(before, next) : kept.cut };
}

export interface OwnWords {
  box: Marked;
  /** Takes a change of the text in, and gives the box as it is after it. */
  change: (next: string, kind?: string) => Marked;
  clear: () => void;
  /** Makes the box this, as if it had opened with it. */
  put: (box: Marked) => void;
}

/** A box's text with its author kept as it changes. `start` is what it opened with: a plain text is a paste it opened on. Emptied by
 * `clear`, it remembers nothing of what it held. */
export function useOwnWords(start: string | Marked = ""): OwnWords {
  const [box, setBox] = useState<Marked>(typeof start === "string" ? broughtText(start) : start);
  const kept = useRef<Kept | null>(null);
  const change = useCallback((next: string, kind?: string) => {
    kept.current = after(kept.current ?? opened(typeof start === "string" ? broughtText(start) : start), next, kind);
    setBox(kept.current.box);
    return kept.current.box;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const put = useCallback((next: Marked) => {
    kept.current = opened(next);
    setBox(next);
  }, []);
  const clear = useCallback(() => put({ text: "", marks: "" }), [put]);
  return { box, change, clear, put };
}
