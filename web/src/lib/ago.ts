// How long ago something was, in words from the sheet: "today", "yesterday", "5 days ago", "3 weeks ago", "2 months ago".
import { clockDay, todayOn } from "./dates";
import { useWords } from "./wording";

/** How many days ago something was, counted in days of the person's own clock, never in spans of 24 hours: last night is yesterday this
 * morning. Never negative; null when the time can't be read. Every screen that says "3 days ago" counts here. */
export function daysSince(iso: string | null | undefined, now: Date = new Date()): number | null {
  if (!iso) return null;
  const written = iso.replace(" ", "T");
  if (Number.isNaN(new Date(written).getTime())) return null;
  const at = (day: string) => Date.parse(`${day}T00:00:00Z`);
  return Math.max(0, Math.round((at(todayOn(now)) - at(clockDay(written))) / 86_400_000));
}

export function useAgo() {
  const { t, tn } = useWords();
  return (iso: string | null | undefined, now: Date = new Date()): string => {
    const days = daysSince(iso, now);
    if (days === null) return "";
    if (days === 0) return t("ago.today");
    if (days === 1) return t("ago.yesterday");
    if (days < 14) return t("ago.days", { n: days });
    if (days < 60) return tn("ago.weeks", Math.floor(days / 7));
    return tn("ago.months", Math.floor(days / 30));
  };
}
