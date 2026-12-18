// One sentence that says why material counts as a level of privacy, for every place that stops or warns on it: the line of a stopped
// piece of work and the form before it. The server works the reason out once; this only puts it in words.
import type { Vars } from "./wording";

export type LevelBecause = "side" | "chosen" | "record" | null | undefined;

/** The reason for a level, or "" when the server gave none (or a side's reason without the side's name). */
export function levelBecause(t: (key: string, vars?: Vars) => string, level: string, because: LevelBecause, sideName?: string | null): string {
  if (!because) return "";
  const word = t(`changes.level.${level}`);
  if (because === "side") return sideName ? t("level.because.side", { level: word, side: sideName }) : "";
  return t(`level.because.${because}`, { level: word });
}
