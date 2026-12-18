import { checkedWhen, gapNames, quietWords, restsOn, verifiedQuiet, whyWords } from "./briefing-words";
import type { Coverage } from "./briefing-words";

// How the brief says when a source was last checked and what a quiet day rests on: one place for the card, the page and the prep.

const t = (key: string, vars: Record<string, string | number> = {}) => `${key}${Object.keys(vars).length ? `:${JSON.stringify(vars)}` : ""}`;
const tn = (key: string, n: number) => `${key}#${n}`;
const NOW = new Date("2026-10-20T16:00:00Z");

test("a check today is said by its time, yesterday's by 'yesterday at', and an older one by its day", () => {
  expect(checkedWhen("2026-10-20T15:30:00Z", t, NOW)).not.toContain("briefing.when");
  expect(checkedWhen("2026-10-19T15:30:00Z", t, NOW)).toContain("briefing.when.yesterday");
  expect(checkedWhen("2026-10-12T15:30:00Z", t, NOW)).toContain("briefing.when.day");
});

const source = (over: Partial<NonNullable<Coverage["sources"]>[number]> & { source: string; label: string; status: NonNullable<Coverage["sources"]>[number]["status"] }) => ({ unprocessed: 0, tied_older: 0, last_checked_at: null, ...over });

test("a source that is behind is a gap by name; a brief that is ready has none, and rests on the sources that are current", () => {
  const cover: Coverage = {
    state: "preparing",
    sources: [source({ source: "a", label: "Mail", status: "current", last_checked_at: "2026-10-20T15:00:00Z" }), source({ source: "b", label: "Calendar", status: "waiting" })],
    gaps: ["b"],
    unprocessed: 0,
    new_unprocessed: 0,
  };
  expect(gapNames(cover)).toEqual(["Calendar"]);
  expect(restsOn(cover)).toEqual({ names: ["Mail"], by: "2026-10-20T15:00:00Z" });
  expect(gapNames({ ...cover, state: "ready", gaps: [] })).toEqual([]);
  expect(verifiedQuiet(cover)).toBe(false);
  expect(verifiedQuiet(undefined)).toBe(false);
});

test("a quiet day says what it rests on, and with no source checked says what it rests on instead", () => {
  const ready: Coverage = { state: "ready", sources: [source({ source: "a", label: "Mail", status: "current", last_checked_at: "2026-10-20T15:00:00Z" })], gaps: [], checked_by: "2026-10-20T15:00:00Z", unprocessed: 0, new_unprocessed: 0 };
  expect(verifiedQuiet(ready)).toBe(true);
  expect(quietWords(ready, t)).toContain("brief.sentence.quiet:");
  expect(quietWords({ state: "none", sources: [], gaps: [], unprocessed: 0, new_unprocessed: 0 }, t)).toBe("brief.sentence.quiet_none");
});

test("why a source is behind comes from its check's own result: a failed check, a hold, never checked, or items still being processed", () => {
  const behind = (over: Parameters<typeof source>[0]) => whyWords(source(over), t, tn);
  expect(behind({ source: "a", label: "A", status: "waiting", why: "check_failed" })).toBe("briefing.why.check_failed");
  expect(behind({ source: "a", label: "A", status: "waiting" })).toBe("briefing.why.never");
  expect(behind({ source: "a", label: "A", status: "waiting", why: "check_offline" })).toContain("read.hold.check_offline");
  expect(behind({ source: "a", label: "A", status: "processing", unprocessed: 3 })).toBe("briefing.source.unprocessed#3");
  expect(behind({ source: "a", label: "A", status: "current" })).toBe("");
});
