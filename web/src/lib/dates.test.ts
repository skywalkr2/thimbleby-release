import { afterEach, describe, expect, test } from "vitest";
import { longDay, clockDay, clockTime, day, dayAndTime, dayWithYear, holdPresentYear, monthDay, monthDayLong, monthDays, inputOn, isAfternoon, momentOf, nearDay, nextMonday, onTheClock, setClockZone, setTimePrefs, shortDay, shortRange, sinceDay, soonDay, time, tomorrowOn, timeOfDay, timeStep, todayOn, wallTime, whenText } from "./dates";

test("the coming Monday is never the day itself: a Monday holds for the Monday a week on", () => {
  // The 19th of October is a Monday in this year.
  expect(nextMonday(new Date(2026, 9, 19, 9))).toBe("2026-10-26");
  expect(nextMonday(new Date(2026, 9, 20))).toBe("2026-10-26");
  expect(nextMonday(new Date(2026, 9, 23, 23, 59))).toBe("2026-10-26");
  expect(nextMonday(new Date(2026, 9, 24))).toBe("2026-10-26");
  expect(nextMonday(new Date(2026, 9, 25))).toBe("2026-10-26");
  // across a month and a year
  expect(nextMonday(new Date(2026, 11, 30))).toBe("2027-01-04");
});

test("ready since is the weekday for the last six days, the month and day before that, and nothing for today", () => {
  const today = new Date(2026, 9, 22, 15); // a Thursday
  expect(sinceDay("2026-10-20", today)).toBe("Tue");
  expect(sinceDay("2026-10-21", today)).toBe("Wed");
  expect(sinceDay("2026-10-16", today)).toBe("Fri");
  expect(sinceDay("2026-10-15", today)).toBe("Oct 15");
  expect(sinceDay("2026-09-30", today)).toBe("Sep 30");
  expect(sinceDay("2026-10-22", today)).toBe("");
  expect(sinceDay("2026-10-25", today)).toBe("");
  expect(sinceDay(null, today)).toBe("");
});

// ---- the person's own clock ---------------------------------------------------------------------------------------------

const REAL_ZONE = process.env.TZ;
afterEach(() => {
  setClockZone(undefined);
  if (REAL_ZONE === undefined) delete process.env.TZ;
  else process.env.TZ = REAL_ZONE;
});

// One moment, 2:37 PM in London's autumn and 7:37 AM on the west coast of the United States.
const MOMENT = "2026-10-28T14:37:00Z";

test("with the person's zone set, every way of writing a moment gives their clock, whatever the computer's clock is", () => {
  for (const computer of ["UTC", "Asia/Tokyo", "America/New_York"]) {
    process.env.TZ = computer;
    setClockZone("America/Los_Angeles");
    expect(time(new Date(MOMENT)), computer).toBe("7:37 AM");
    expect(dayAndTime(MOMENT), computer).toBe("Wed, Oct 28, 7:37 AM");
    expect(whenText(MOMENT.replace("T", " ")), computer).toBe("Wed, Oct 28, 7:37 AM");
    expect(onTheClock(new Date(MOMENT)), computer).toEqual({ date: "2026-10-28", minutes: 7 * 60 + 37 });
    expect(inputOn(new Date(MOMENT)), computer).toBe("2026-10-28T07:37");
  }
});

test("today is the day on the person's clock: the early hours in Tokyo are still yesterday on the west coast", () => {
  process.env.TZ = "Asia/Tokyo";
  setClockZone("America/Los_Angeles");
  expect(todayOn(new Date("2026-10-29T03:00:00Z"))).toBe("2026-10-28");
  setClockZone("Asia/Tokyo");
  expect(todayOn(new Date("2026-10-29T03:00:00Z"))).toBe("2026-10-29");
});

test("a time typed into a date and time box is read on the person's clock, and goes back to the same text", () => {
  for (const computer of ["UTC", "Asia/Tokyo"]) {
    process.env.TZ = computer;
    setClockZone("America/Los_Angeles");
    expect(momentOf("2026-10-28T07:37")?.toISOString(), computer).toBe("2026-10-28T14:37:00.000Z");
    expect(inputOn(momentOf("2026-10-28T07:37")!), computer).toBe("2026-10-28T07:37");
  }
  // Across the change of clocks in the autumn, and a text that is no moment.
  setClockZone("America/Los_Angeles");
  expect(momentOf("2026-11-01T09:00")?.toISOString()).toBe("2026-11-01T17:00:00.000Z");
  expect(momentOf("not a time")).toBeNull();
});

test("with no zone set, or a name the browser doesn't know, moments stay on the computer's clock", () => {
  process.env.TZ = "UTC";
  setClockZone(undefined);
  expect(time(new Date(MOMENT))).toBe("2:37 PM");
  setClockZone("Narnia/Cair_Paravel");
  expect(time(new Date(MOMENT))).toBe("2:37 PM");
});

test("the afternoon starts at the configured hour on the person's clock", () => {
  setClockZone("UTC");
  const at = (hour: number, minute = 0) => new Date(Date.UTC(2026, 9, 20, hour, minute));
  expect(isAfternoon(at(11, 59), 12)).toBe(false);
  expect(isAfternoon(at(12), 12)).toBe(true);
  expect(isAfternoon(at(12), 14)).toBe(false);
  expect(isAfternoon(at(14), 14)).toBe(true);
  setClockZone("Asia/Tokyo");
  expect(isAfternoon(at(2, 59), 12)).toBe(false);
  expect(isAfternoon(at(3), 12)).toBe(true);
  setClockZone(undefined);
});

test("a date-time with an offset is moved to the person's clock, and one with none is already theirs", () => {
  process.env.TZ = "UTC";
  setClockZone("America/Los_Angeles");
  expect(clockTime(MOMENT)).toBe("7:37 AM");
  expect(clockTime("2026-10-28T14:37:00+00:00")).toBe("7:37 AM");
  expect(clockTime("2026-10-28T09:05:00-07:00")).toBe("9:05 AM");
  expect(clockTime("2026-10-28T14:37:00")).toBe("2:37 PM");
  expect(clockDay("2026-10-29T03:00:00Z")).toBe("2026-10-28");
  expect(clockDay("2026-10-29T03:00:00")).toBe("2026-10-29");
  expect(clockDay("2026-10-29")).toBe("2026-10-29");
});

// ---- the clock setting (ui.time_format) and the time list's step (ui.time_step) ------------------------------------------------

describe("the clock setting", () => {
  afterEach(() => {
    setTimePrefs({ format: "auto", step: 15, language: null });
    setClockZone(undefined);
  });
  const evening = new Date("2026-11-03T21:05:00Z");

  test("auto follows the language: 12-hour for US English, 24-hour for German", () => {
    setClockZone("UTC");
    setTimePrefs({ format: "auto" });
    expect(time(evening)).toMatch(/9:05\s?PM/);
    expect(timeOfDay("21:05", "de-DE")).toBe("21:05");
    expect(timeOfDay("09:30", "en-US")).toMatch(/^9:30\s?AM$/);
  });

  test("auto takes the clock from the person's language, not the computer's: US English is 12-hour with no leading zero, German 24-hour", () => {
    setClockZone("UTC");
    setTimePrefs({ format: "auto", language: "en-US" });
    expect(time(new Date("2026-11-03T09:02:00Z"))).toMatch(/^9:02\s?AM$/);
    expect(wallTime("2026-11-03T04:00:00")).toMatch(/^4:00\s?AM$/);
    setTimePrefs({ language: "de-DE" });
    expect(time(new Date("2026-11-03T09:02:00Z"))).toBe("09:02");
    setTimePrefs({ language: null });
  });

  test("12h writes every time on the 12-hour clock, whatever the language", () => {
    setClockZone("UTC");
    setTimePrefs({ format: "12h" });
    expect(time(evening)).toMatch(/9:05\s?PM/);
    expect(timeOfDay("21:05", "de-DE")).toMatch(/9:05\s?PM/i);
    expect(wallTime("2026-11-03T21:05:00")).toMatch(/9:05\s?PM/);
    expect(dayAndTime("2026-11-03T21:05:00Z")).toMatch(/9:05\s?PM$/);
  });

  test("24h writes every time on the 24-hour clock with two digits", () => {
    setClockZone("UTC");
    setTimePrefs({ format: "24h" });
    expect(time(evening)).toBe("21:05");
    expect(time(new Date("2026-11-03T07:05:00Z"))).toBe("07:05");
    expect(timeOfDay("09:30", "en-US")).toBe("09:30");
    expect(wallTime("2026-11-03T07:05:00")).toBe("07:05");
    expect(clockTime("2026-11-03T21:05:00Z")).toBe("21:05");
    expect(dayAndTime("2026-11-03T21:05:00Z")).toMatch(/, 21:05$/);
  });

  test("an unknown format leaves the setting as it was, and the step is the setting's", () => {
    setClockZone("UTC");
    setTimePrefs({ format: "24h", step: 30 });
    setTimePrefs({ format: "nonsense", step: 0 });
    expect(time(new Date("2026-11-03T07:05:00Z"))).toMatch(/07:05|7:05/);
    expect(timeOfDay("07:05", "en-US")).toBe("07:05");
    expect(timeStep()).toBe(30);
  });
});

test("a range on a phone is short: the month once inside one month, both months across two, no year", () => {
  expect(shortRange("2026-11-02", "2026-11-06")).toEqual({ start: "Nov 2", end: "6" });
  expect(shortRange("2026-11-30", "2026-12-04")).toEqual({ start: "Nov 30", end: "Dec 4" });
  expect(shortDay("2026-11-03")).toBe("Tue, Nov 3");
});

test("a due time written in UTC is the person's own day wherever the screen compares it (S-0726)", async () => {
  const { dueToday } = await import("./open-items");
  const { writtenDay } = await import("./dates");
  process.env.TZ = "UTC";
  setClockZone("America/Los_Angeles");
  const row = { state: "stale", due: "2026-10-29T03:00:00Z" } as never;
  expect(dueToday([row], "2026-10-28")).toBe(1); // Wednesday 8 PM in Los Angeles is still Wednesday
  expect(dueToday([row], "2026-10-29")).toBe(0);
  expect(writtenDay("2026-10-29T03:00:00Z")).toBe("2026-10-29"); // an editor shows the day as written beside its time
  setClockZone(undefined);
});

test("the heading's day is the person's own day: 11:30 PM in New York on Monday reads Monday, whatever the computer's zone", () => {
  const lateMonday = new Date("2026-11-24T04:30:00Z");
  setClockZone("America/New_York");
  expect(longDay(lateMonday)).toBe("Monday, November 23");
  setClockZone("Asia/Tokyo");
  expect(longDay(lateMonday)).toBe("Tuesday, November 24");
  setClockZone(undefined);
});

test("tomorrow, the coming Monday and the age of a day follow the person's own clock, not the computer's", () => {
  // 23:30 UTC on Thursday the 22nd: Friday morning in Tokyo, still Thursday evening in New York.
  const instant = new Date("2026-10-22T23:30:00Z");
  setClockZone("Asia/Tokyo");
  expect(tomorrowOn(instant)).toBe("2026-10-24");
  expect(nextMonday(instant)).toBe("2026-10-26");
  expect(sinceDay("2026-10-22", instant)).toBe("Thu");
  setClockZone("America/New_York");
  expect(tomorrowOn(instant)).toBe("2026-10-23");
  expect(sinceDay("2026-10-22", instant)).toBe("");
  // a Sunday evening in one zone is already Monday in another: the coming Monday is a week on for the second
  const sunday = new Date("2026-10-25T20:00:00Z");
  setClockZone("America/New_York");
  expect(nextMonday(sunday)).toBe("2026-10-26");
  setClockZone("Asia/Tokyo");
  expect(nextMonday(sunday)).toBe("2026-11-02");
});

test("a day in another year than the person's present one shows its year, in every form a day is written in (S-2456)", () => {
  holdPresentYear(2026);
  expect([day("2026-11-12"), monthDay("2026-11-12"), monthDayLong("2026-11-12"), longDay(new Date(2026, 10, 12)), shortDay("2026-11-12")].join()).not.toContain("2026");
  for (const year of ["2024", "2027", "2029"]) {
    for (const write of [day, monthDay, monthDayLong, shortDay]) expect(write(`${year}-01-05`), `${write.name} ${year}`).toContain(year);
    expect(longDay(new Date(Number(year), 0, 5, 12)), year).toContain(year);
    expect(dayAndTime(`${year}-01-05T12:00:00`), year).toContain(year);
  }
  expect(dayWithYear("2026-11-12")).toBe("Thu, Nov 12, 2026");
  // Two days side by side say one year once.
  expect(monthDays("2027-03-05", "2027-03-09")).toEqual({ start: "Mar 5", end: "Mar 9, 2027" });
  expect(monthDays("2026-12-30", "2027-01-02")).toEqual({ start: "Dec 30", end: "Jan 2, 2027" });
  // The year turns over with the person's own calendar.
  holdPresentYear(2027);
  expect(monthDay("2027-01-05")).toBe("Jan 5");
  expect(monthDay("2026-12-30")).toBe("Dec 30, 2026");
});

test("a long list of dates and times makes each formatter once, not one for every row", () => {
  setClockZone("America/New_York");
  dayAndTime(MOMENT);
  const Real = Intl.DateTimeFormat;
  let made = 0;
  Intl.DateTimeFormat = new Proxy(Real, { construct: (target, args) => { made += 1; return new target(...(args as [])); } });
  try {
    const rows = Array.from({ length: 200 }, (_, n) => dayAndTime(new Date(Date.UTC(2026, 9, 1, n)).toISOString()));
    expect(new Set(rows).size).toBe(200);
  } finally {
    Intl.DateTimeFormat = Real;
  }
  expect(made).toBeLessThan(5);
});

test("a change of the person's zone or their clock is written at once, though formatters are kept", () => {
  setClockZone("America/New_York");
  const there = time(new Date(MOMENT));
  setClockZone("Europe/London");
  const here = time(new Date(MOMENT));
  expect(here).not.toBe(there);
  setTimePrefs({ format: "24h" });
  expect(time(new Date(MOMENT))).toBe("14:37");
  setTimePrefs({ format: "auto" });
  expect(time(new Date(MOMENT))).toBe(here);
});

test("a day of the coming week is said without its year, on the other side of the new year too", () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 11, 30, 9) });
  try {
    expect(nearDay("2027-01-01", true)).toBe("Friday, January 1");
    expect(nearDay("2027-01-01")).toBe("Fri, Jan 1");
    expect(nearDay("2026-12-31")).toBe("Thu, Dec 31");
  } finally {
    vi.useRealTimers();
  }
});

test("a day says its year only when it is more than about half a year away, whichever side of the new year it is on", () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 11, 30, 9) });
  try {
    expect(soonDay("2027-01-01")).toBe("Fri, Jan 1");
    expect(soonDay("2027-06-30")).toBe("Wed, Jun 30");
    expect(soonDay("2027-07-30")).toBe("Fri, Jul 30, 2027");
    expect(soonDay("2026-07-10")).toBe("Fri, Jul 10");
    expect(soonDay("2026-05-10")).toBe("Sun, May 10, 2026");
    expect(soonDay(null)).toBe("");
  } finally {
    vi.useRealTimers();
  }
});
