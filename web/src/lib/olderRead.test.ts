import { expect, test } from "vitest";
import { clockTime, setTimePrefs } from "./dates";
import { inHours } from "../test-utils";
import { holdWords, phaseWords, standingLines, stopWords, waitWhen } from "./olderRead";

const say = (key: string, vars?: Record<string, string | number>) => `${key}${vars?.time ? ` @${vars.time}` : ""}${vars?.when ? ` @${vars.when}` : ""}`;
const at = inHours(2);

test("a read the service asked to wait before taking anything says when reading starts, never that the rest continues", () => {
  expect(stopWords({ stopped: "throttled", continues_at: at, taken: 0 }, say)).toMatch(/^read\.stopped\.throttled\.start @read\.wait\.around/);
  expect(stopWords({ stopped: "offline", continues_at: at, taken: 0 }, say)).toMatch(/^read\.stopped\.offline\.start @read\.wait\.around/);
});

test("a read that took some and was slowed down says when the rest continues", () => {
  expect(stopWords({ stopped: "throttled", continues_at: at, taken: 100 }, say)).toMatch(/^read\.stopped\.throttled @read\.wait\.around/);
  expect(stopWords({ stopped: "throttled", continues_at: at }, say)).toMatch(/^read\.stopped\.throttled @read\.wait\.around/);
});

test("a read saved for the background, or between its slices, says it is being read and gives no time", () => {
  expect(stopWords({ stopped: "queued", continues_at: at, taken: 0 }, say)).toBe("read.stopped.queued");
  expect(stopWords({ stopped: "reading", continues_at: at, taken: 40 }, say)).toBe("read.stopped.reading");
});

test("a page that couldn't be worked through here is tried again by itself, and the mail service isn't blamed", () => {
  expect(stopWords({ stopped: "failed", continues_at: at, taken: 40 }, say)).toMatch(/^read\.hold\.retry read\.hold\.until @read\.wait\.around/);
  expect(stopWords({ stopped: "failed", gave_up: true, taken: 40 }, say)).toBe("read.stopped.gave_up");
});

import { firstReadLines, firstReadPending, stillReading } from "./olderRead";

const first = (over: Partial<Parameters<typeof firstReadPending>[0]> = {}) => ({ label: "Your inbox", enabled: true, read_at: null, account_state: "signed_in", last: null, ...over });

test("a read with some taken and about how many there will be says N of about M (H5-08)", () => {
  expect(stopWords({ stopped: "reading", continues_at: at, taken: 400, about: 1700 }, say)).toBe("read.stopped.of");
  expect(stopWords({ stopped: "queued", continues_at: at, taken: 0, about: 1700 }, say)).toBe("read.stopped.queued");
});

test("a new message being worked on is never called older mail (S-3122)", () => {
  const line = (window?: "none" | "partial" | "complete") => phaseWords("Your inbox", { phase: "reading", taken: 0, window } as never, say, (key) => key);
  expect([line("partial"), line("none"), line("complete")]).toEqual(["read.stopped.reading", "", ""]);
});

test("an account's card says what its first read is doing from sign-in on, and when it waits until (H5-08, H5-10)", () => {
  const waiting = first({ label: "Your calendar", last: { outcome: "throttled", retry_at: at } });
  expect(firstReadLines([first(), waiting], say)).toEqual(["read.first_look.taking", "read.first_look.waiting @read.wait.around @" + clockTime(at)]);
  expect(firstReadLines([first({ read_at: "2026-11-19T18:00:00Z" })], say)).toEqual([]);
});

test("a source that is off, signed out or failing has no first-look line, and only a first read to come or older mail being read counts as still reading", () => {
  for (const over of [{ enabled: false }, { account_state: "expired" }, { account_state: "signed_out" }, { last: { outcome: "failed" } }]) expect(firstReadPending(first(over))).toBe(false);
  expect(stillReading([first({ read_at: "x" })])).toBe(false);
  expect(stillReading([first({ read_at: "x", older_read: { gave_up: false } } as never)])).toBe(true);
  expect(stillReading([first({ read_at: "x", older_read: { gave_up: true } } as never)])).toBe(false);
  expect(stillReading([first()])).toBe(true);
});

test("a source whose older mail is being read, or that has looked back, has had its first look", () => {
  const base = { label: "Inbox", last: null, read_at: null };
  expect(firstReadPending(base)).toBe(true);
  expect(firstReadPending({ ...base, older_read: { gave_up: false } })).toBe(false);
  expect(firstReadPending({ ...base, looked_back_to: "2026-10-05" })).toBe(false);
});

const fromNow = (seconds: number) => new Date(Date.now() + seconds * 1000).toISOString();

test("a wait of seconds, minutes or longer is said in words, then by the time of day, at the setting's limit (H5-07)", () => {
  setTimePrefs({ shortWait: 5 });
  expect(waitWhen(fromNow(-30), say)).toBe("read.wait.minute");
  expect(waitWhen(fromNow(60), say)).toBe("read.wait.minute");
  expect(waitWhen(fromNow(180), say)).toBe("read.wait.few");
  expect(waitWhen(fromNow(600), say)).toMatch(/^read\.wait\.around @/);
  setTimePrefs({ shortWait: 15 });
  expect(waitWhen(fromNow(600), say)).toBe("read.wait.few");
  setTimePrefs({ shortWait: 5 });
});

test("every line that says when a read carries on uses the words for a short wait (H5-07)", () => {
  setTimePrefs({ shortWait: 5 });
  const soon = fromNow(60);
  expect(stopWords({ stopped: "throttled", continues_at: soon, taken: 100 }, say)).toBe("read.stopped.throttled @read.wait.minute");
  expect(stopWords({ stopped: "throttled", continues_at: soon, taken: 0 }, say)).toBe("read.stopped.throttled.start @read.wait.minute");
  const waiting = first({ label: "Your calendar", last: { outcome: "throttled", retry_at: soon } });
  expect(firstReadLines([waiting], say)).toEqual(["read.first_look.waiting @read.wait.minute"]);
});

import { onceEach } from "./olderRead";

test("lines said about one account are each said once, in the order they first came (H5-35)", () => {
  expect(onceEach(["a", "b", "a", " a ", "", "c", "b"])).toEqual(["a", "b", "c"]);
  // By the words of each, whatever carries them: the inbox and the sent mail, both queued, are one line.
  expect(onceEach([["m", "same"], ["s", "same"], ["x", "other"]] as const, ([, words]) => words)).toEqual([["m", "same"], ["x", "other"]]);
});

test("a reach chosen before the first read says once that the older mail follows the first look, and an answer kept says so (H5-34)", () => {
  const chosen = [first({ full_read_chosen: 30 }), first({ label: "Your sent mail", full_read_chosen: 30 })];
  expect(firstReadLines(chosen, say)).toEqual(["read.first_look.taking", "read.first_look.then_older"]);
  expect(firstReadLines([first({ full_read_chosen: 0 })], say)).toEqual(["read.first_look.taking"]);
  expect(firstReadLines([first({ full_read_chosen: 30, read_at: at })], say)).toEqual([]);
  expect(stopWords({ stopped: "first_look", taken: 0 }, say)).toBe("read.first_look.then_older");
});

test("a source waiting its turn beside a held one follows it, and a hold says why and when from the one sentence everywhere", () => {
  const tn = (key: string, n: number) => `${key}#${n}`;
  expect(phaseWords("Sent mail", { phase: "queued" }, say, tn, true)).toBe("read.queued.beside");
  expect(phaseWords("Sent mail", { phase: "queued" }, say, tn, false)).toBe("read.stopped.queued");
  expect(phaseWords("Inbox", { phase: "held", why: "throttled", until: at, taken: 40 }, say, tn)).toMatch(/^coverage\.look_back\.done#40 read\.hold\.throttled @read\.wait\.around/);
  expect(holdWords("limit", null, say)).toBe("read.hold.limit");
  expect(holdWords("outage", null, say)).toBe("read.hold.outage.untimed");
});

test("the lines for all the reading say nothing until something is held or partial, and then hold, queue, partial and last check", () => {
  const join = (names: string[]) => names.join("+");
  expect(standingLines({ phase: "reading", held: [], queued: ["B"], partial: [] }, say, join)).toEqual([]);
  const lines = standingLines({ phase: "held", held: [{ source: "a", label: "A", why: "throttled", until: at }], queued: ["B"], partial: ["C"], last_read_at: at }, say, join);
  expect(lines.length).toBe(4);
  expect(lines[1]).toBe("read.standing.queued");
});

test("only a source with older mail still missing says so: a calendar whose check failed has none", () => {
  const line = (window: "none" | "partial" | "complete") =>
    phaseWords("Your calendar", { phase: "partial", window } as never, say, (key, n) => `${key}#${n}`);
  expect([line("none"), line("complete")]).toEqual(["", ""]);
  expect(line("partial")).toMatch(/^read\.partial/);
});

import { standingEntries } from "./olderRead";

test("two sources held for the same reason are one line with both sources under it, so each gets its action", () => {
  const held = [
    { source: "a", label: "Inbox", why: "go" },
    { source: "b", label: "Sent mail", why: "go" },
    { source: "c", label: "Other", why: "blocked", item: "REQ-1" },
  ];
  const entries = standingEntries({ phase: "held", held }, say, (names) => names.join(", "));
  expect(entries.map((e) => [e.why, e.sources.map((s) => s.id)])).toEqual([
    ["go", ["a", "b"]],
    ["blocked", ["c"]],
  ]);
  expect(entries[1].sources[0].item).toBe("REQ-1");
});
