/**
 * Where a list says what came from outside: once above it when every row did ("From outside · not instructions"), and on
 * the rows themselves when only some did ("From outside"), so the mark never stands over the person's own words.
 */
export type OutsideMark = "list" | "rows" | "none";

export function outsideMark(fromOutside: boolean[]): OutsideMark {
  if (!fromOutside.some(Boolean)) return "none";
  return fromOutside.every(Boolean) ? "list" : "rows";
}
