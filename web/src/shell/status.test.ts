import type { S } from "../lib/api";
import { coverage } from "../lib/coverage";
import { aliveState, connectionState, initials, isWarn, readingState, toneOf, worstState } from "./status";

const status = (over: Partial<S["Status"]> = {}, backup: Partial<S["BackupStatus"]> = {}, spend: Partial<S["SpendStatus"]> = {}): S["Status"] => ({
  backup: { configured: true, last_success: null, age_hours: 1, needs_attention: false, last_error: null, encrypted: false, folder: "/mnt/drive", newest_hours: 1, key_pending: false, place_asked: false, ...backup },
  ai: { state: "ok", detail: null },
  assistant: { last_run_at: null, last_run_failed: false, runs_today: [], queued: 0, oldest_queued_since: null, chains: [], paused: [], working_count: 0, older_waiting: 0, older_held: 0, new_waiting: 0 },
  spend: { today_usd: 0, month_usd: 0, per_day_usd: 2, per_month_usd: 30, warn: false, warn_today: false, warn_month: false, maybe_today_usd: 0, maybe_month_usd: 0, equivalent_today_usd: 0, equivalent_month_usd: 0, day_state: "normal", month_state: "normal", day_resets_at: "", month_resets_at: "", ...spend },
  requests: { queued: 0, running: 0, review: 0, needs_you: 0 },
  version: 1,
  has_stages: false,
  restart_needed: null,
  can_restart: true,
  ...over,
});

test("all good is live", () => {
  expect(worstState({ live: "live", status: status(), restartPhase: "idle" })).toBe("live");
  expect(isWarn("live")).toBe(false);
});

test("All good is never said before the status has been read: until then the app says it is checking", () => {
  expect(worstState({ live: "live", status: undefined, restartPhase: "idle" })).toBe("checking");
  expect(worstState({ live: "connecting", status: undefined, restartPhase: "idle" })).toBe("connecting");
  expect(isWarn("checking")).toBe(false);
});

test("opening and refreshing come after every problem and before all good, and neither waits for the status read", () => {
  expect(worstState({ live: "live", status: undefined, restartPhase: "idle", page: "opening" })).toBe("opening");
  expect(worstState({ live: "connecting", status: undefined, restartPhase: "idle", page: "opening" })).toBe("opening");
  expect(worstState({ live: "live", status: status(), restartPhase: "idle", page: "refreshing" })).toBe("refreshing");
  expect(worstState({ live: "live", status: status(), restartPhase: "idle", refreshing: true })).toBe("refreshing");
  // Opening outranks refreshing.
  expect(worstState({ live: "live", status: status(), restartPhase: "idle", page: "opening", refreshing: true })).toBe("opening");
  // A problem outranks both.
  expect(worstState({ live: "live", status: status({ restart_needed: "settings" }), restartPhase: "idle", page: "opening" })).toBe("restart");
  expect(worstState({ live: "offline", status: undefined, restartPhase: "idle", page: "refreshing" })).toBe("offline");
  expect(worstState({ live: "live", status: status(), restartPhase: "idle", refreshFailed: true, page: "refreshing" })).toBe("refresh_failed");
  expect(isWarn("opening")).toBe(false);
  expect(isWarn("refreshing")).toBe(false);
  expect(isWarn("refresh_failed")).toBe(true);
});

test("the worst state wins: offline, then restart, then backup, then spend", () => {
  const all = status({ restart_needed: "settings" }, { needs_attention: true }, { warn: true });
  expect(worstState({ live: "offline", status: all, restartPhase: "idle" })).toBe("offline");
  expect(worstState({ live: "live", status: all, restartPhase: "idle" })).toBe("restart");
  expect(worstState({ live: "live", status: status({}, { needs_attention: true }, { warn: true }), restartPhase: "idle" })).toBe("backup");
  expect(worstState({ live: "live", status: status({}, {}, { warn: true }), restartPhase: "idle" })).toBe("spend");
  expect(isWarn("offline") && isWarn("restart") && isWarn("backup") && isWarn("spend")).toBe(true);
});

test("a restart being asked about is a restart to finish (a warning), one under way says so, and only one that failed is a danger", () => {
  expect(worstState({ live: "live", status: status(), restartPhase: "asking" })).toBe("restart");
  expect(toneOf("restart")).toBe("warn");
  for (const phase of ["stuck", "refused"]) expect(worstState({ live: "live", status: status(), restartPhase: phase })).toBe("restart_failed");
  expect(toneOf("restart_failed")).toBe("danger");
  expect(alive({}, "asking")).toEqual({ kind: "restart", tone: "warn" });
  expect(alive({}, "stuck")).toEqual({ kind: "restart_failed", tone: "bad" });
  expect(alive({}, "refused")).toEqual({ kind: "restart_failed", tone: "bad" });
  expect(worstState({ live: "live", status: status(), restartPhase: "waiting" })).toBe("restarting");
  // Done is over: back to what is true now.
  expect(worstState({ live: "live", status: status(), restartPhase: "done" })).toBe("live");
});

test("before the stream connects the chip says it is connecting, not live", () => {
  expect(worstState({ live: "connecting", status: status(), restartPhase: "idle" })).toBe("connecting");
});

test("initials are up to two letters of the name", () => {
  expect(initials("Example Workspace")).toBe("EW");
  expect(initials("Casey Example")).toBe("CE");
  expect(initials("Casey Jordan Example")).toBe("CE");
  expect(initials("Cockpit")).toBe("C");
  expect(initials("  ")).toBe("");
  expect(initials("émile zola")).toBe("ÉZ");
});

test("work waiting for an internet connection is its own state: after offline, before a restart or a backup", () => {
  const waiting = { count: 2, since: "2026-10-13T14:05:00+00:00" };
  const all = status({ restart_needed: "settings", network_wait: waiting }, { needs_attention: true }, { warn: true });
  expect(worstState({ live: "live", status: all, restartPhase: "idle" })).toBe("network");
  expect(worstState({ live: "offline", status: all, restartPhase: "idle" })).toBe("offline");
  expect(worstState({ live: "live", status: status({ network_wait: null }), restartPhase: "idle" })).toBe("live");
  expect(isWarn("network")).toBe(true);
});

const alive = (over: Partial<S["Status"]> = {}, restartPhase = "idle", assistant: Partial<S["AssistantStatus"]> = {}) => {
  const base = status(over);
  return aliveState({ status: { ...base, assistant: { ...base.assistant, ...assistant } }, restartPhase });
};

test("the assistant's line is fine when nothing is wrong, whatever else the chip says", () => {
  expect(alive()).toEqual({ kind: "fine", tone: "ok" });
  expect(alive({}, "idle", { queued: 3 })).toEqual({ kind: "fine", tone: "ok" });
  expect(alive({ backup: { configured: true, last_success: null, age_hours: 100, needs_attention: true, last_error: null, encrypted: false, folder: "/mnt/drive", key_pending: false, place_asked: false } })).toEqual({ kind: "fine", tone: "ok" });
});

test("the assistant's line is amber for the states that hold its work up", () => {
  expect(alive({ network_wait: { count: 1, since: "2026-10-14T09:00:00" } })).toEqual({ kind: "network", tone: "warn" });
  expect(alive({ restart_needed: "A change needs a restart." })).toEqual({ kind: "restart", tone: "warn" });
  expect(alive({}, "waiting")).toEqual({ kind: "restarting", tone: "warn" });
  expect(alive({}, "idle", { paused: [{ account: "main", until: "2026-10-14T11:00:00+00:00" }] })).toEqual({ kind: "paused", tone: "warn" });
  expect(alive({ ai: { state: "not_set_up", detail: null } })).toEqual({ kind: "not_set_up", tone: "warn" });
});

test("a pause on an account outside the chain is not a warning, and a later account that is answering is working through", () => {
  const paused = [{ account: "old", until: "2026-10-14T11:00:00+00:00" }];
  expect(alive({}, "idle", { chains: [{ tier: "routine", accounts: ["main"] }], paused })).toEqual({ kind: "fine", tone: "ok" });
  const carrying = {
    chains: [{ tier: "routine", accounts: ["main", "spare"] }],
    paused: [{ account: "main", until: "9999-01-01T00:00:00+00:00" }],
    runs_today: [{ account: "spare", count: 1, failed: 0 }],
  };
  expect(alive({}, "idle", carrying)).toEqual({ kind: "carrying", tone: "ok", account: "spare" });
  expect(alive({}, "idle", { ...carrying, runs_today: [], working_count: 1 })).toEqual({ kind: "carrying", tone: "ok", account: "spare" });
  expect(alive({ ai: { state: "failing", detail: null } }, "idle", carrying)).toEqual({ kind: "failing", tone: "bad" });
});

test("the assistant's line is red when its account or its last run fails, ahead of the amber states", () => {
  expect(alive({ ai: { state: "failing", detail: null } })).toEqual({ kind: "failing", tone: "bad" });
  expect(alive({ network_wait: { count: 1, since: "2026-10-14T09:00:00" } }, "idle", { last_run_failed: true })).toEqual({ kind: "run_failed", tone: "bad" });
});

// A connection the assistant can't read is something to act on, so the header never says all is well while one is failing or
// trying again: it reads the connections' real state, the one the Connections screen and Today's line already show.
test("a connection that failed is a state of its own, a danger; one trying again is a warning; neither is all good", () => {
  const ok = { live: "live" as const, status: status(), restartPhase: "idle" };
  expect(worstState({ ...ok, connections: "failed" })).toBe("connection_failed");
  expect(worstState({ ...ok, connections: "retrying" })).toBe("connection_retrying");
  expect(worstState({ ...ok, connections: "ok" })).toBe("live");
  expect(isWarn("connection_failed") && isWarn("connection_retrying")).toBe(true);
  expect(toneOf("connection_failed")).toBe("danger");
  expect(toneOf("connection_retrying")).toBe("warn");
  expect(toneOf("live")).toBe("ok");
});

test("the connection states come after what holds the app up and before a backup", () => {
  const all = status({ restart_needed: "settings" }, { needs_attention: true }, { warn: true });
  expect(worstState({ live: "live", status: all, restartPhase: "idle", connections: "failed" })).toBe("restart");
  expect(worstState({ live: "live", status: status({}, { needs_attention: true }, { warn: true }), restartPhase: "idle", connections: "retrying" })).toBe("connection_retrying");
  expect(worstState({ live: "offline", status: status(), restartPhase: "idle", connections: "failed" })).toBe("offline");
  expect(toneOf("offline")).toBe("danger");
});

test("the connections' state: a failed read is failed; no network, or too long since a read, is retrying; read and pending are fine", () => {
  const src = (over: object) => ({ id: "a", label: "A", connector: "k", connector_label: "K", enabled: true, every_minutes: 15, items: 0, last: null, read_at: null, failures: 0, problem: null, ...over });
  const at = "2026-10-19T09:00:00Z";
  const outcome = (kind: string) => ({ outcome: kind, started_at: at, new: 0, changed: 0, removed: 0 });
  expect(connectionState(null)).toBe("ok");
  expect(connectionState({ enabled: 1, read: [src({})], last: null, unread: [], throttled: [], pending: [], stale: [], complete: true } as never)).toBe("ok");
  expect(connectionState({ enabled: 1, read: [], last: null, unread: [{ source: src({ last: outcome("failed") }), kind: "failed" }], throttled: [], pending: [], stale: [], complete: false } as never)).toBe("failed");
  expect(connectionState({ enabled: 1, read: [], last: null, unread: [{ source: src({ last: outcome("offline") }), kind: "offline" }], throttled: [], pending: [], stale: [], complete: false } as never)).toBe("retrying");
  expect(connectionState({ enabled: 1, read: [], last: null, unread: [], pending: [], stale: [src({ read_at: at, stale: true })], complete: false } as never)).toBe("retrying");
  expect(connectionState({ enabled: 1, read: [], last: null, unread: [], throttled: [], pending: [src({})], stale: [], complete: false } as never)).toBe("ok");
});

test("after a person's own sign-out the chip says signed out as a warning, never all good and never a danger; a refused sign-in stays a danger", () => {
  const src = (over: object) => ({ id: "a", label: "A", connector: "k", connector_label: "K", enabled: true, every_minutes: 15, items: 0, last: null, read_at: null, failures: 0, problem: null, ...over });
  const cover = (kind: string) => ({ enabled: 1, read: [], last: null, unread: [{ source: src({}), kind }], throttled: [], pending: [], stale: [], complete: false }) as never;
  expect(connectionState(cover("signed_out"))).toBe("signed_out");
  expect(connectionState(cover("failed"))).toBe("failed");
  const kind = worstState({ live: "live", status: status(), restartPhase: "idle", connections: "signed_out" });
  expect(kind).toBe("connection_signed_out");
  expect(toneOf(kind)).toBe("warn");
  expect(toneOf(worstState({ live: "live", status: status(), restartPhase: "idle", connections: "failed" }))).toBe("danger");
});

test("the connection a restart the person chose drops is a restart, never offline, and without one it is still offline", () => {
  expect(worstState({ live: "offline", status: status(), restartPhase: "waiting" })).toBe("restarting");
  expect(worstState({ live: "connecting", status: status(), restartPhase: "waiting" })).toBe("restarting");
  // The app answered but the stream has not connected yet: still the restart, not "Connecting".
  expect(worstState({ live: "offline", status: status(), restartPhase: "done" })).toBe("restarting");
  expect(worstState({ live: "live", status: status(), restartPhase: "done" })).toBe("live");
  // A restart that never came, or none at all, leaves a lost connection offline.
  expect(worstState({ live: "offline", status: status(), restartPhase: "stuck" })).toBe("offline");
  expect(worstState({ live: "offline", status: status(), restartPhase: "idle" })).toBe("offline");
});

// S-1113: the chip never says All good while reading is behind or waiting.
const watched = (over: object) => ({ id: "a", label: "A", connector: "k", connector_label: "K", enabled: true, every_minutes: 15, items: 0, last: null, read_at: null, failures: 0, problem: null, ...over }) as never;
const throttledTry = { outcome: "throttled", started_at: "2026-10-19T09:00:00Z", retry_at: "2026-10-19T09:30:00Z", new: 0, changed: 0, removed: 0 };

test("a service that asked to slow down is its own coverage kind, read before or not, and the reading waits while the connection is fine", () => {
  const never = coverage([watched({ last: throttledTry })]);
  expect([never.throttled.length, never.pending.length, never.read.length, never.complete]).toEqual([1, 0, 0, false]);
  const before = coverage([watched({ last: throttledTry, read_at: "2026-10-19T08:00:00Z" })]);
  expect([before.throttled.length, before.read.length, before.complete]).toEqual([1, 0, false]);
  expect(connectionState(never)).toBe("ok");
  expect(connectionState(before)).toBe("ok");
  expect(readingState(never, undefined)).toBe("waiting");
  expect(readingState(before, { phase: "complete", held: [] })).toBe("waiting");
  const kind = worstState({ live: "live", status: status(), restartPhase: "idle", connections: connectionState(never), reading: readingState(never, undefined) });
  expect(kind).toBe("reading_waiting");
  expect(kind).not.toBe("live");
});

test("reading: held is waiting, older mail waiting for the person's choice is the choice, a source not read or still being read is behind, and otherwise ok", () => {
  const read = (over: object) => coverage([watched({ read_at: "2026-10-19T08:00:00Z", last: { outcome: "ok", started_at: "2026-10-19T08:00:00Z", new: 0, changed: 0, removed: 0 }, ...over })]);
  expect(readingState(null, undefined)).toBe("ok");
  expect(readingState(read({}), { phase: "complete", held: [] })).toBe("ok");
  expect(readingState(read({ older_waits: true }), { phase: "complete" })).toBe("choice");
  // Once they said "Not now" the choice stands in Connections and nothing tells them of it (S-3120).
  expect(readingState(read({ older_waits: true, full_read_later: true }), { phase: "complete" })).toBe("ok");
  // A source the person left at From now on never waits for a choice.
  expect(readingState(read({ older_waits: true, from_now_on: "2026-10-19" }), { phase: "complete" })).toBe("ok");
  expect(readingState(read({}), { phase: "reading" })).toBe("behind");
  expect(readingState(coverage([watched({})]), { phase: "saved" })).toBe("behind");
  // S-1113: only a source serving an older copy is behind, everything else healthy: the reading and the chip say so, never All good.
  expect(readingState(read({ serving_older_copy: { made_at: "2026-10-12T10:00:00Z" } }), { phase: "complete", held: [] })).toBe("older");
  expect(connectionState(read({ serving_older_copy: { made_at: "2026-10-12T10:00:00Z" } }))).toBe("ok");
  expect(worstState({ live: "live", status: status(), restartPhase: "idle", connections: "ok", reading: "older" })).toBe("reading_older");
  expect(readingState(read({}), { phase: "held", held: [{ why: "limit" }] })).toBe("waiting");
  expect(readingState(read({ older_waits: true }), { phase: "held", held: [{ why: "limit" }] })).toBe("waiting");
  // What the Morning brief calls not up to date is never "All good" here (S-1291).
  expect(readingState(read({}), { phase: "complete", behind: ["Your calendar"] })).toBe("gap");
  expect(readingState(read({}), { phase: "complete", behind: [] })).toBe("ok");
  for (const [reading, kind] of [["waiting", "reading_waiting"], ["choice", "reading_choice"], ["behind", "reading_behind"], ["older", "reading_older"], ["gap", "reading_gap"]] as const) {
    expect(worstState({ live: "live", status: status(), restartPhase: "idle", reading })).toBe(kind);
    expect(isWarn(kind)).toBe(true);
    // Never red: waiting for the person's own choice or for the service is not a fault.
    expect(toneOf(kind)).toBe("warn");
  }
  // A connection that failed still outranks reading that is behind.
  expect(worstState({ live: "live", status: status(), restartPhase: "idle", connections: "failed", reading: "behind" })).toBe("connection_failed");
});
