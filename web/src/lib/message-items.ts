// What an edited message still says (design 7.5): which of the questions and to-dos waiting for a person are in the words the
// person is about to send. Mark sent covers those and no others, so an item that arrived after the edit, one whose line the
// person deleted, or one that changed since stays to send and is named beside the box. One rule for a first message, a
// follow-up and the words the person says they sent.

/** One question or to-do of a message, as it stood: its version tells whether it changed since. */
export interface MessageItem {
  kind: "question" | "action";
  id: string;
  version: number;
  words: string;
}

/** The message the person began to edit: the words as drafted, and what they were about. */
export interface MessageBase {
  message: string;
  items: MessageItem[];
}

/** What names an item as it stands: a change makes it another. */
export const itemKey = (i: MessageItem): string => `${i.kind}:${i.id}:${i.version}`;

/** A line without its bullet or number, and with even spaces, so numbering again is no change. */
const bare = (line: string): string =>
  line
    .replace(/^\s*(?:[-*•]|\d+[.)])\s+/, "")
    .replace(/\s+/g, " ")
    .trim()
    .toLowerCase();

const linesOf = (text: string): string[] => text.split("\n").map(bare).filter(Boolean);

/** The words of an item that say what it is about: the longer ones, or all of them when it has none. */
function wordsOf(text: string): string[] {
  const all = [...new Set(text.toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(Boolean))];
  const long = all.filter((w) => w.length > 3);
  return long.length > 0 ? long : all;
}

/** How much of an item a line says, from 0 to 1. */
function share(item: string, line: string): number {
  const words = wordsOf(item);
  const said = new Set(line.split(/[^\p{L}\p{N}]+/u));
  return words.length === 0 ? 0 : words.filter((w) => said.has(w)).length / words.length;
}

/** The line of the drafted message that is this item's; none when no line says most of it. */
function lineOf(item: MessageItem, drafted: string[]): string | null {
  const whole = bare(item.words);
  const exact = drafted.find((line) => line === whole) ?? drafted.filter((line) => line.startsWith(whole)).sort((a, b) => a.length - b.length)[0];
  if (exact !== undefined) return exact;
  const best = drafted.map((line) => ({ line, said: share(item.words, line) })).sort((a, b) => b.said - a.said)[0];
  return best && best.said > 0.5 ? best.line : null;
}

/** The items waiting now that the text doesn't say as they stand: ones that arrived after the edit began, ones that changed since,
 * and ones whose line the person deleted. A line the person reworded still counts while it says most of the item. `covered` holds
 * the items (`itemKey`) the person said their own words cover. */
export function notSaid(text: string, now: MessageItem[], base: MessageBase, covered: readonly string[] = []): MessageItem[] {
  const drafted = linesOf(base.message);
  const written = linesOf(text);
  const own = written.filter((line) => !drafted.includes(line));
  const held = new Set(base.items.map(itemKey));
  return now.filter((item) => {
    if (covered.includes(itemKey(item))) return false;
    if (!held.has(itemKey(item))) return true;
    const line = lineOf(item, drafted);
    if (line === null || written.includes(line)) return false;
    return !own.some((mine) => share(item.words, mine) > 0.5);
  });
}
