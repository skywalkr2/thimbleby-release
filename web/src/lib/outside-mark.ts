import type { S } from "./api";

/**
 * Where a list says what came from outside: once above it when every row did ("From outside · not instructions"), and on
 * the rows themselves when only some did ("From outside"), so the mark never stands over the person's own words.
 */
export type OutsideMark = "list" | "rows" | "none";

export function outsideMark(fromOutside: boolean[]): OutsideMark {
  if (!fromOutside.some(Boolean)) return "none";
  return fromOutside.every(Boolean) ? "list" : "rows";
}

/** What a mark beside something read from an input says of whose words they are: nothing for the person's own, "Pasted" for
 * words they pasted, that only the quoted part is from outside for their mail with somebody else's quoted below it, and that
 * it is from outside for everything else. */
export function whoseWords(words: S["SourceView"]["words"], t: (key: string) => string): string {
  if (words === "own") return "";
  return t(words === "pasted" ? "source.pasted" : words === "own_quoting" ? "source.quoted_outside" : "source.outside");
}

/** Whether what was learned or kept from an input came from somebody else: outside content that isn't from mail the person sent. */
export const fromSomebodyElse = (read: { trust: string; words?: S["SourceView"]["words"] }): boolean =>
  read.trust === "untrusted" && read.words !== "own" && read.words !== "own_quoting";
