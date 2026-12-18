// What the list of sources says about the whole: whether any is reading, and when the latest read happened.
import type { S } from "./api";
import { withoutAddress } from "./calendar";

type Source = S["WatchSourceView"];

/** Whether a source is set up and reading: at least one is on. */
export const anyReading = (sources: Source[]): boolean => sources.some((s) => s.enabled);

/** The start of the most recent read that actually read a source, across sources (an ISO time), or null when none has
 * been read yet. A try that found no network or failed is not a read. */
export function latestRead(sources: Source[]): string | null {
  let best: { iso: string; at: number } | null = null;
  for (const source of sources) {
    const iso = source.read_at;
    if (!iso) continue;
    const at = new Date(iso.replace(" ", "T")).getTime();
    if (!Number.isNaN(at) && (best === null || at > best.at)) best = { iso, at };
  }
  return best?.iso ?? null;
}

type T = (key: string, vars?: Record<string, string | number>) => string;
type Has = (key: string) => boolean;

/** The sources of one kind of content that are on and whose latest try didn't read them (it failed, found no
 * network, or was told to wait), so a card built from them never reads as empty when it is really unread. */
export const failedReads = (sources: Source[], kind: "mail" | "calendar"): Source[] =>
  sources.filter((s) => s.enabled && (s.reads ?? []).includes(kind) && (s.last?.outcome === "failed" || s.last?.outcome === "offline" || s.last?.outcome === "throttled"));

/** Why a failed read failed and what to do, in words, or null when it didn't fail. When the connector named its advice
 * by wording key the sentence is what the connector said went wrong followed by that key's words from the sheet; else
 * the engine's own sentence for the kind of failure. */
export function failureText(source: Source, t: T, has: Has): string | null {
  const last = source.last;
  if (last?.outcome !== "failed") return null;
  const key = last.error_advice;
  // A service's own reply is never the sentence: it is behind "Show details" (`failureDetail`). Only words the app or a connector it
  // ships wrote may be said as the sentence.
  if (key && last.error && last.error_own && has(key)) return `${/[.!?]$/.test(last.error) ? last.error : `${last.error}.`} ${t(key)}`;
  return source.problem || (last.error_own ? last.error : null) || null;
}

/** A service's own reply to a failed read, for "Show details": what the sentence must not carry. Null when there is none, or when
 * the sentence already says it. */
export function failureDetail(source: Source): string | null {
  const last = source.last;
  if (last?.outcome !== "failed" || last.error_own) return null;
  return last.error?.trim() || null;
}

/** Why a source wasn't read and what to do, in words: the engine's own sentence for a failure, or that there was no
 * network. */
export function readProblem(source: Source, t: T, has: Has): string {
  if (source.last?.outcome === "offline") return t("sources.read_offline", { label: source.label });
  if (source.last?.outcome === "throttled") return t("sources.read_throttled", { label: source.label });
  return failureText(source, t, has) || t("sources.read_failed", { label: source.label });
}

/** What a card in the rail says of a source that wasn't read: one short sentence naming it. The whole reason and what to do about
 * it are on Connections, one button away. */
export function railProblem(source: Source, t: T): string {
  // The source is named without its address (that is on Connections).
  const label = withoutAddress(source.label, source.account) || t("account_today.fallback");
  if (source.last?.outcome === "offline") return t("sources.read_offline", { label });
  if (source.last?.outcome === "throttled") return t("sources.read_throttled", { label });
  return t("sources.rail_failed", { label });
}
