// What the briefing page and Today's briefing card say about the sources a brief rests on: when each was last checked, how it
// stands in words, why it waits and when it is tried again, and which of them the brief is based on. Every place that tells
// the brief's coverage says it through here, so the card, the page and the meeting prep never disagree. Holds no wording of
// its own: every sentence is a key of the wording sheet.
import type { S } from "./api";
import { clockDay, clockTime, day, todayOn } from "./dates";
import { holdWords } from "./olderRead";

type Say = (key: string, vars?: Record<string, string | number>) => string;
type SayMany = (key: string, n: number, vars?: Record<string, string | number>) => string;
export type Coverage = S["BriefCoverageView"];
export type SourceCoverage = S["BriefSourceCoverageView"];

const DAY_MS = 24 * 60 * 60 * 1000;

/** When something was last checked, as a person says it: the time alone today, "yesterday at 4:40 pm", otherwise the day and the time. */
export function checkedWhen(iso: string, t: Say, now: Date = new Date()): string {
  const on = clockDay(iso);
  if (on === todayOn(now)) return clockTime(iso);
  if (on === todayOn(new Date(now.getTime() - DAY_MS))) return t("briefing.when.yesterday", { time: clockTime(iso) });
  return t("briefing.when.day", { day: day(iso), time: clockTime(iso) });
}

/** A list of names in words: "Mail and Maple calendar". */
export const listOf = (names: string[]): string => new Intl.ListFormat(undefined, { style: "long", type: "conjunction" }).format(names);

/** How a source stands, in words, so the state is never told by color alone. */
export const statusWords = (status: SourceCoverage["status"], t: Say): string => t(`briefing.status.${status}`);

/** When a source was last successfully checked, or that it never was. */
export const lastCheckWords = (source: SourceCoverage, t: Say): string =>
  source.last_checked_at ? t("briefing.source.checked", { when: checkedWhen(source.last_checked_at, t) }) : t("briefing.source.never");

/** Why a source is behind and when it is tried again, from the check's own result (never from a message's text). Empty when
 * there is nothing to add to its status. */
export function whyWords(source: SourceCoverage, t: Say, tn: SayMany): string {
  switch (source.status) {
    case "waiting":
    case "needs_action":
      if (source.why === "check_failed") return t("briefing.why.check_failed");
      if (source.why) return holdWords(source.why, source.until, t);
      return t("briefing.why.never");
    case "failed":
      return t("briefing.why.failed");
    case "partial":
      return t("briefing.why.partial");
    case "stale":
      return t("briefing.why.stale");
    case "processing":
      return source.unprocessed > 0 ? tn("briefing.source.unprocessed", source.unprocessed) : "";
    default:
      return "";
  }
}

/** The sources that keep a brief from being ready, by name. */
export function gapSources(coverage: Coverage | undefined): SourceCoverage[] {
  if (!coverage || coverage.state !== "preparing") return [];
  const gaps = new Set(coverage.gaps ?? []);
  return (coverage.sources ?? []).filter((s) => gaps.has(s.source));
}

/** The names of the sources the brief is waiting for. */
export const gapNames = (coverage: Coverage | undefined): string[] => gapSources(coverage).map((s) => s.label);

/** The sources that are current, which is what a brief that is still preparing rests on: their names and the earliest of their checks. */
export function restsOn(coverage: Coverage | undefined): { names: string[]; by: string | null } {
  const current = (coverage?.sources ?? []).filter((s) => s.status === "current" && s.last_checked_at);
  const checks = current.map((s) => s.last_checked_at as string).sort((a, b) => new Date(a).getTime() - new Date(b).getTime());
  return { names: current.map((s) => s.label), by: checks[0] ?? null };
}

/** Whether the brief may say its day is quiet: the verified sources are all current and its sources were checked. */
export const verifiedQuiet = (coverage: Coverage | undefined): boolean => !!coverage && coverage.state === "ready" && !!coverage.checked_by;

/** The sentence for a quiet day and what it rests on. */
export function quietWords(coverage: Coverage | undefined, t: Say): string {
  if (!coverage || !coverage.checked_by || !coverage.sources?.length) return t("brief.sentence.quiet_none");
  return t("brief.sentence.quiet", { sources: listOf(coverage.sources.map((s) => s.label)), time: checkedWhen(coverage.checked_by, t) });
}
