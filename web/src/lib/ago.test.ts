import { daysSince } from "./ago";
import { setClockZone } from "./dates";
import { agoWords } from "./knowledge";

afterEach(() => setClockZone(undefined));

const words = { t: (key: string, vars: Record<string, string | number> = {}) => (vars.n === undefined ? key : `${key}:${vars.n}`) } as Parameters<typeof agoWords>[2];
/** Early on a Wednesday evening in one zone, already Thursday in the other. */
const NOW = new Date("2026-10-29T01:30:00Z");

test("days are counted on the person's clock, whatever the computer's is (S-2436)", () => {
  setClockZone("America/Los_Angeles");
  expect(daysSince("2026-10-28T08:00:00Z", NOW)).toBe(0);
  expect(daysSince("2026-10-28T06:30:00Z", NOW)).toBe(1);
  setClockZone("Asia/Tokyo");
  expect(daysSince("2026-10-28T16:00:00Z", NOW)).toBe(0);
  expect(daysSince("2026-10-28T14:00:00Z", NOW)).toBe(1);
});

test("last night is yesterday this morning on Knowledge too, never today because it is under 24 hours ago (S-2436)", () => {
  setClockZone("Europe/London");
  const morning = new Date("2026-12-10T08:00:00Z");
  expect(agoWords("2026-12-09T22:30:00Z", morning, words)).toBe("knowledge.ago.yesterday");
  expect(agoWords("2026-12-10T00:30:00Z", morning, words)).toBe("knowledge.ago.today");
  expect(agoWords("2026-12-08T09:00:00Z", morning, words)).toBe("knowledge.ago.days:2");
});

test("a change of the clocks never moves the count, a date alone is its own day, and a time to come or one that can't be read is safe", () => {
  setClockZone("America/New_York");
  expect(daysSince("2026-10-31T12:00:00Z", new Date("2026-11-02T04:30:00Z"))).toBe(1);
  expect(daysSince("2026-10-31", new Date("2026-11-02T14:00:00Z"))).toBe(2);
  expect(daysSince("2026-11-05T12:00:00Z", new Date("2026-11-02T14:00:00Z"))).toBe(0);
  expect(daysSince("never", NOW)).toBeNull();
  expect(daysSince(null, NOW)).toBeNull();
});
