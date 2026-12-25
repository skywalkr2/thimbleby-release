// Picking some words out of a text that is already there: which words it has, which run of them is chosen after a press,
// and the words of the run exactly as they stand in the text.

export interface Piece {
  text: string;
  start: number;
  end: number;
}

/** A run of words of one text: `at` is the text, `from` and `to` its first and last word. */
export interface Run {
  at: number;
  from: number;
  to: number;
}

// What stands around a word and is no part of it. A mark inside a word stays in it ("Blue-Kettle", "a@example.com"), and one
// between two chosen words is chosen with them.
const EDGE = /^[\s:=|,;()<>"“”‘’`*]+|[\s:=|,;()<>"“”‘’`*.]+$/g;

/** The words of a text, each with where it stands. */
export function pieces(text: string): Piece[] {
  const found: Piece[] = [];
  for (const part of text.matchAll(/[^\s:=/|,;()<>"“”`]+/g)) {
    const word = part[0].replace(EDGE, "");
    if (!word) continue;
    const start = part.index + part[0].indexOf(word);
    found.push({ text: word, start, end: start + word.length });
  }
  return found;
}

/** What is chosen after a word is pressed: the run grows to take it in, loses it when it is an end of the run, and starts again
 * from a word in the middle of the run or in another text. */
export function pressed(run: Run | null, at: number, word: number): Run | null {
  if (!run || run.at !== at) return { at, from: word, to: word };
  if (word < run.from) return { ...run, from: word };
  if (word > run.to) return { ...run, to: word };
  if (run.from === run.to) return null;
  if (word === run.from) return { ...run, from: word + 1 };
  if (word === run.to) return { ...run, to: word - 1 };
  return { at, from: word, to: word };
}

/** The chosen words as they stand in the text, with whatever is between them. */
export function runText(text: string, run: Run): string {
  const all = pieces(text);
  const first = all[run.from];
  const last = all[run.to];
  return first && last ? text.slice(first.start, last.end) : "";
}
