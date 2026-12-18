import { expect, test } from "vitest";
import type { S } from "./api";
import { accountsOnToday, RETRYING_LINE_AFTER_HOURS } from "./account-today";
import { accountStates } from "./connections";

type Source = S["WatchSourceView"];

const NOW = new Date("2026-12-02T12:00:00Z");
const hoursAgo = (h: number) => new Date(NOW.getTime() - h * 3600_000).toISOString();

/** One source of an account, as the card gets it; only the parts the rule reads are set. */
function source(over: Record<string, unknown>): Source {
  return { id: "s", label: "Your inbox", connector: "mail", enabled: true, account: "person@example.com", account_state: "signed_in", read_at: hoursAgo(1), ...over } as unknown as Source;
}
const onToday = (...sources: Source[]) => accountsOnToday(accountStates(sources), NOW).map((a) => a.key);

test("a short retry stays in the status: a read the service asked to wait on, or one that failed or found no network a moment ago, is no line on Today", () => {
  expect(onToday(source({ last: { outcome: "throttled" }, read_at: hoursAgo(1) }))).toEqual([]);
  expect(onToday(source({ last: { outcome: "failed", error_kind: "outage" }, read_at: hoursAgo(1) }))).toEqual([]);
  expect(onToday(source({ last: { outcome: "offline" }, read_at: hoursAgo(2) }))).toEqual([]);
});

test("a gap that lasts past the limit is a line on Today, whether the service keeps failing, there is no network, or it keeps asking to wait", () => {
  const long = hoursAgo(RETRYING_LINE_AFTER_HOURS + 6);
  expect(onToday(source({ last: { outcome: "failed", error_kind: "outage" }, read_at: long }))).toEqual(["person@example.com"]);
  expect(onToday(source({ last: { outcome: "offline" }, read_at: long }))).toEqual(["person@example.com"]);
  expect(onToday(source({ last: { outcome: "throttled" }, read_at: long }))).toEqual(["person@example.com"]);
});

test("an expired or withdrawn sign-in is a line at once, with no waiting for the limit", () => {
  expect(onToday(source({ account_state: "expired", last: { outcome: "failed", error_kind: "auth" } }))).toEqual(["person@example.com"]);
  expect(onToday(source({ account_state: "signed_out" }))).toEqual(["person@example.com"]);
});

test("a source the person turned off or left out never nags, however long it has gone unread", () => {
  const long = hoursAgo(RETRYING_LINE_AFTER_HOURS * 5);
  expect(onToday(source({ enabled: false, last: { outcome: "failed", error_kind: "outage" }, read_at: long }))).toEqual([]);
  expect(onToday(source({ enabled: false, account_state: "signed_out", read_at: null }))).toEqual([]);
  expect(onToday()).toEqual([]);
});

test("the compact account-health read gives the same accounts, in the same state, as the full source list does (S-1132)", () => {
  const sources = [
    source({ id: "a", account: "one@example.com", last: { outcome: "failed", error_kind: "outage" }, read_at: hoursAgo(40), sides: ["p-1"], reads: ["mail"] }),
    source({ id: "b", account: "one@example.com", last: { outcome: "ok" }, read_at: hoursAgo(1), reads: ["calendar"] }),
    source({ id: "c", account: "two@example.com", account_state: "expired", last: { outcome: "failed", error_kind: "auth" }, read_at: hoursAgo(3) }),
    source({ id: "d", account: null, label: "Folder", account_state: null, last: null, read_at: null }),
    source({ id: "e", account: "three@example.com", enabled: false, account_state: "signed_out" }),
  ];
  // What the compact read carries of each source: only the fields an account's standing is told from.
  const compact = sources.map((s) => ({ id: s.id, label: s.label, connector: s.connector, connector_label: s.connector_label, reads: s.reads, enabled: s.enabled, account: s.account, account_state: s.account_state, sides: s.sides, last: s.last ? { outcome: s.last.outcome, error_kind: s.last.error_kind } : null, read_at: s.read_at }));
  const states = (all: Parameters<typeof accountStates>[0]) => accountStates(all).map((a) => ({ key: a.key, need: a.need, fare: a.fare, waiting: a.waiting, since: a.since, latest: a.latest, tone: a.tone, ids: a.sources.map((x) => x.id), sides: a.sources.flatMap((x) => x.sides ?? []) }));
  expect(states(compact)).toEqual(states(sources));
  expect(accountsOnToday(accountStates(compact), NOW).map((a) => a.key)).toEqual(accountsOnToday(accountStates(sources), NOW).map((a) => a.key));
});
