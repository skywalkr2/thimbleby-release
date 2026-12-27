// Every time the screens draw with `wallWhen` reads on the person's own clock, whatever zone the server kept it in (design 7.12).
// Each field drawn with it is named here with where it comes from and what kind of time it is, so a new one is looked at before it
// is drawn, and each kind is shown as a person in New York would say it on a computer in another zone.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { setClockZone, wallWhen } from "./dates";

type Kind =
  /** A moment, sent with an offset. */
  | "moment"
  /** A time the person chose, kept as they wrote it. */
  | "written";

/** What each call is given: the field of the answer it reads, and its kind. */
const DRAWN: Record<string, [field: string, kind: Kind]> = {
  "entry.read_at": ["AiCostAccount.read_at", "moment"],
  "reading.limit_until": ["ReadingView.limit_until", "moment"],
  "account.paused_until": ["AiAccountView.paused_until", "moment"],
  lastRead: ["SourceReadingView.last_read_at", "moment"],
  "p.until": ["CheckProblem.until, AssistantPaused.until", "moment"],
  "p.last_read": ["CheckProblem.last_read", "moment"],
  "c.at": ["LastCheckView.at", "moment"],
  "p.last_read_at": ["AcquisitionSource.last_read_at", "moment"],
  "s.last_read_at": ["ReadingStandingView.last_read_at", "moment"],
  "group.until": ["HeldSide.until", "moment"],
  "held.data.until": ["HeldWork.until", "moment"],
  until: ["HeldWork.until", "moment"],
  "a.last_run_at": ["AssistantStatus.last_run_at", "moment"],
  "a.loop_stuck_since": ["AssistantStatus.loop_stuck_since", "moment"],
  "a.loop_restarted_at": ["AssistantStatus.loop_restarted_at", "moment"],
  "a.oldest_queued_since": ["AssistantStatus.oldest_queued_since", "moment"],
  "first.until": ["AssistantPaused.until", "moment"],
  "props.line.waiting_since": ["QueueLineView.waiting_since", "moment"],
  "line.waiting_since": ["QueueLineView.waiting_since", "moment"],
  since: ["QueueLineView.waiting_since", "moment"],
  "line.until": ["QueueLineView.until", "moment"],
  '(dayHit ? sp.day_resets_at : sp.month_resets_at) ?? ""': ["SpendStatus.day_resets_at, SpendStatus.month_resets_at", "moment"],
  "held.value": ["HeldAsk.value of a reminder", "written"],
  "held.from_value": ["HeldAsk.from_value of a reminder", "written"],
};

const sources = import.meta.glob(["../**/*.ts", "../**/*.tsx", "!../**/*.test.ts", "!../**/*.test.tsx", "!../api/schema.d.ts", "!./dates.ts"], {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

/** What each call of `wallWhen` in a source is given, brackets matched. */
function given(text: string): string[] {
  return [...text.matchAll(/\bwallWhen\(/g)].map((found) => {
    const from = found.index + found[0].length;
    let depth = 1;
    let at = from;
    for (; depth > 0; at += 1) depth += text[at] === "(" ? 1 : text[at] === ")" ? -1 : 0;
    return text.slice(from, at - 1);
  });
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-26T03:00:00Z")); // Friday evening, 10 PM, in New York
  setClockZone("America/New_York");
});
afterEach(() => {
  setClockZone(undefined);
  vi.useRealTimers();
});

it("every time drawn as the server wrote it is a field that is named here, and nothing named here is left over", () => {
  const drawn = new Set(Object.values(sources).flatMap(given));
  expect([...drawn].sort()).toEqual(Object.keys(DRAWN).sort());
});

it.each(Object.entries(DRAWN).map(([, [field, kind]]) => [field, kind] as const))("%s reads on the person's own clock", (_field, kind) => {
  if (kind === "written") {
    expect(wallWhen("2026-12-25T21:37:00")).toMatch(/^0?9:37 PM$/);
    return;
  }
  // The same moment kept in universal time and in the person's own zone.
  expect(wallWhen("2026-12-26T02:37:00Z")).toMatch(/^0?9:37 PM$/);
  expect(wallWhen("2026-12-25T21:37:00-05:00")).toMatch(/^0?9:37 PM$/);
  expect(wallWhen("2026-12-25T02:37:00.123456+00:00")).toMatch(/^Thu, Dec 24, 0?9:37 PM$/);
});
