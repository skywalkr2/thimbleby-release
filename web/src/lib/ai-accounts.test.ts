import type { S } from "./api";
import { accountName, nameFromAddress, ago, broken, nextStep, orderAccounts, roleOf, stateOf, summarize, workWords } from "./ai-accounts";

type A = S["AiAccountView"];
const account = (name: string, extra: Partial<A> = {}): A => ({
  name,
  label: "",
  kind: null,
  adapter: "x",
  base_url: null,
  models: { everyday: "m" },
  used_for: [],
  backup_for: [],
  has_key: true,
  key_state: "saved",
  key_where: null,
  key_ending: false,
  answered_at: null,
  spent_today_usd: 0, equivalent_today_usd: 0,
  checked_for: [],
  check_failed_for: [],
  checked_at: null,
  paused_until: null,
  check_usd: null,
  accepted_unchecked: false,
  ...extra,
});
const t = (key: string, vars: Record<string, string | number> = {}) => `${key}${Object.keys(vars).length ? JSON.stringify(vars) : ""}`;
const names = (list: A[]) => list.map((a) => a.name);
const BOTH = ["routine", "deep"];

test("the summary names who does the work, who stands in and which kinds of work have no backup, for every combination", () => {
  // Nothing set up.
  expect(summarize([])).toMatchObject({ empty: true, mains: [], backups: [], gaps: [] });
  // Accounts, but none does the work.
  expect(summarize([account("a")])).toMatchObject({ empty: false, mains: [], gaps: [] });
  // One account does everything and nothing stands in: both kinds of work have a gap.
  const alone = summarize([account("a", { used_for: BOTH })]);
  expect(alone.mains.map((m) => [m.account.name, m.tiers])).toEqual([["a", BOTH]]);
  expect(alone.backups).toEqual([]);
  expect(alone.gaps).toEqual(BOTH);
  // One backs up everything: no gap.
  const covered = summarize([account("a", { used_for: BOTH }), account("b", { backup_for: BOTH })]);
  expect(names(covered.backups)).toEqual(["b"]);
  expect(covered.gaps).toEqual([]);
  // Only everyday work has a backup: harder work is the gap.
  expect(summarize([account("a", { used_for: BOTH }), account("b", { backup_for: ["routine"] })]).gaps).toEqual(["deep"]);
  // Two accounts split the work: each is named with what it does, and each kind of work needs its own backup.
  const split = summarize([account("a", { used_for: ["routine"] }), account("b", { used_for: ["deep"] }), account("c", { backup_for: ["routine"] })]);
  expect(split.mains.map((m) => [m.account.name, m.tiers])).toEqual([
    ["a", ["routine"]],
    ["b", ["deep"]],
  ]);
  expect(split.gaps).toEqual(["deep"]);
  // Two backups come in the order given; an account that does work is never also listed as a backup.
  expect(names(summarize([account("a", { used_for: BOTH }), account("b", { backup_for: BOTH }), account("c", { backup_for: ["deep"] })]).backups)).toEqual(["b", "c"]);
  expect(names(summarize([account("a", { used_for: ["routine"], backup_for: ["deep"] })]).backups)).toEqual([]);
  // An account listed as the backup of work it already does is not a backup, so those kinds of work stay gaps.
  const itself = summarize([account("a", { used_for: BOTH, backup_for: BOTH })]);
  expect(itself.backups).toEqual([]);
  expect(itself.gaps).toEqual(BOTH);
  expect(itself.short).toEqual([]);
  // A different account that is set to take over, but cannot see the work, is not coverage and is not a gap.
  const blocked = summarize([
    account("a", { used_for: BOTH }),
    account("b", { backup_for: BOTH, backup_limits: [{ tier: "routine", why: "data" }, { tier: "deep", why: "data" }] }),
  ]);
  expect(names(blocked.backups)).toEqual([]);
  expect(blocked.gaps).toEqual([]);
  expect(blocked.short.map((row) => [row.tier, row.account.name, row.whys])).toEqual([
    ["routine", "b", ["data"]],
    ["deep", "b", ["data"]],
  ]);
  // Pictures and a voice note on everyday work only: harder work is still covered, so the account still takes over.
  const partial = summarize([
    account("a", { used_for: BOTH }),
    account("b", { backup_for: BOTH, backup_limits: [{ tier: "routine", why: "pictures" }, { tier: "routine", why: "voice" }] }),
  ]);
  expect(names(partial.backups)).toEqual(["b"]);
  expect(partial.gaps).toEqual([]);
  expect(partial.short.map((row) => [row.tier, row.whys])).toEqual([["routine", ["pictures", "voice"]]]);
  // Everyday work is configured but unchecked, and harder work has nobody set to take over.
  const mixed = summarize([
    account("a", { used_for: BOTH }),
    account("b", { backup_for: ["routine"], backup_limits: [{ tier: "routine", why: "unchecked" }] }),
  ]);
  expect(names(mixed.backups)).toEqual([]);
  expect(mixed.gaps).toEqual(["deep"]);
  expect(mixed.short.map((row) => [row.tier, row.whys])).toEqual([["routine", ["unchecked"]]]);
});

test("a name is the person's own, else the service's and 'account', else a plain name", () => {
  expect(accountName(account("x", { label: " Main account " }), undefined, t)).toBe("Main account");
  expect(accountName(account("x"), { id: "k", name: "Service A" } as S["EndpointView"], t)).toBe('ai_accounts.default_name{"service":"Service A"}');
  expect(accountName(account("stub"), undefined, t)).toBe("ai_accounts.default_name_plain");
});

test("roles, and the order: the working account, then backups, then the rest, a broken one last in its group", () => {
  expect([roleOf(account("a", { used_for: ["deep"] })), roleOf(account("b", { backup_for: ["deep"] })), roleOf(account("c"))]).toEqual(["work", "backup", "none"]);
  expect(broken(account("a", { key_state: "missing" }))).toBe(true);
  expect(broken(account("a", { check_failed_for: ["deep"] }))).toBe(true);
  expect(broken(account("a"))).toBe(false);
  const list = [account("none"), account("work-lost", { used_for: ["routine"], key_state: "missing" }), account("work", { used_for: ["deep"] }), account("back", { backup_for: ["deep"] })];
  expect(names(orderAccounts(list))).toEqual(["work", "work-lost", "back", "none"]);
});

test("the kinds of work in words", () => {
  expect(workWords(BOTH, t)).toBe("ai_accounts.work.both");
  expect(workWords(["routine"], t)).toBe("ai_accounts.work.routine");
  expect(workWords(["deep"], t)).toBe("ai_accounts.work.deep");
  expect(workWords(["routine", "other"], t)).toBe("ai_accounts.work.other");
});

test("the worst state wins, and the next step follows it", () => {
  const needsKey = { needs_key: true } as S["EndpointView"];
  const first = (a: A, kind?: S["EndpointView"]) => stateOf(a, kind, BOTH).kind;
  expect(first(account("a", { key_state: "missing", check_failed_for: ["deep"], paused_until: "2026-10-16T10:00:00Z" }))).toBe("missing");
  expect(first(account("a", { key_state: "none" }), needsKey)).toBe("no_key");
  expect(first(account("a", { key_state: "none" }), { needs_key: false } as S["EndpointView"])).toBe("untested");
  expect(first(account("a", { check_failed_for: ["deep"], paused_until: "2026-10-16T10:00:00Z" }))).toBe("failed");
  expect(first(account("a", { paused_until: "2026-10-16T10:00:00Z", key_ending: true }))).toBe("paused");
  expect(first(account("a", { key_ending: true, answered_at: "2026-10-16T10:00:00Z" }))).toBe("ending");
  expect(first(account("a", { answered_at: "2026-10-16T10:00:00Z", checked_for: BOTH }))).toBe("ready");
  expect(stateOf(account("a", { checked_for: BOTH }), undefined, BOTH)).toEqual({ kind: "checked", tiers: [] });
  expect(stateOf(account("a", { checked_for: ["deep"] }), undefined, BOTH)).toEqual({ kind: "checked", tiers: ["deep"] });
  expect(first(account("a"))).toBe("untested");
  expect(nextStep("missing")).toEqual({ step: "add_key", primary: true });
  expect(nextStep("no_key")).toEqual({ step: "add_key", primary: true });
  expect(nextStep("untested")).toEqual({ step: null, primary: false });
  expect(nextStep("failed")).toEqual({ step: "see_why", primary: true });
  expect(nextStep("paused")).toEqual({ step: null, primary: false });
  expect(nextStep("ready")).toEqual({ step: null, primary: false });
  expect(nextStep("checked")).toEqual({ step: null, primary: false });
});

test("how long ago is said in the sheet's words", () => {
  const now = new Date("2026-10-16T12:00:00Z");
  expect(ago("2026-10-16T11:59:40Z", now, t)).toBe("ai_accounts.ago.now");
  expect(ago("2026-10-16T11:30:00Z", now, t)).toBe('ai_accounts.ago.min.other{"n":30}');
  expect(ago("2026-10-16T10:00:00Z", now, t)).toBe('ai_accounts.ago.hours.other{"n":2}');
  // One minute and one hour are singular, never "1 minutes" or "1 hours".
  expect(ago("2026-10-16T11:59:00Z", now, t)).toBe('ai_accounts.ago.min.one{"n":1}');
  expect(ago("2026-10-16T11:00:00Z", now, t)).toBe('ai_accounts.ago.hours.one{"n":1}');
  expect(ago("2026-10-12T12:00:00Z", now, t)).toBe('ai_accounts.ago.days{"n":4}');
});

describe("an account is never named by where it lives (X93)", () => {
  const plain = (key: string, vars: Record<string, string | number> = {}) => (key === "ai_accounts.default_name" ? `${vars.service} account` : key === "ai_accounts.default_name_own" ? "Your own AI service" : "AI account");
  const labelled = (label: string): Parameters<typeof accountName>[0] => ({ name: "x", kind: "k", label }) as never;
  const kind = { id: "k", name: "Another service" } as never;

  test("a label that is only a host and a port reads as the service's name", () => {
    expect(accountName(labelled("127.0.0.1:9355"), kind, plain)).toBe("Another service account");
    expect(accountName(labelled("localhost:8080"), kind, plain)).toBe("Another service account");
    expect(accountName(labelled("10.0.0.5"), kind, plain)).toBe("Another service account");
    expect(accountName(labelled("My server"), kind, plain)).toBe("My server");
  });

  test("the service the person typed an address for is never called by its menu name", () => {
    const own = { id: "other", name: "Another service" } as never;
    expect(accountName(labelled("127.0.0.1:9355"), own, plain)).toBe("Your own AI service");
    expect(accountName(labelled(""), own, plain)).toBe("Your own AI service");
  });

  test("a name made from a typed address is the domain, or the service's name for a host and a port", () => {
    expect(nameFromAddress("http://127.0.0.1:9355/v1", "Fallback")).toBe("Fallback");
    expect(nameFromAddress("http://localhost:11434", "Fallback")).toBe("Fallback");
    expect(nameFromAddress(`${"https" + "://"}api.example.com/v1`, "Fallback")).toBe("api.example.com");
    expect(nameFromAddress("not an address", "Fallback")).toBe("Fallback");
  });
});

test("the server's readiness keeps an old success, a later failure and changed settings apart (S-0875)", () => {
  const r = (
    state: S["AccountReadinessView"]["state"],
    more: Partial<S["AccountReadinessView"]> = {},
  ) =>
    ({
      account: "a",
      state,
      checked: false,
      check_outdated: false,
      recent: false,
      network: false,
      ...more,
    }) as S["AccountReadinessView"];
  const kind = (a: A) => stateOf(a, undefined, BOTH);
  const answered = "2026-10-16T10:00:00Z";
  // A success long ago is history, never "Ready".
  expect(
    kind(account("a", { answered_at: answered, readiness: r("unconfirmed") }))
      .kind,
  ).toBe("unconfirmed");
  expect(
    kind(
      account("a", {
        answered_at: answered,
        readiness: r("ready", { recent: true }),
      }),
    ).kind,
  ).toBe("ready");
  // A valid check without recent work shows the check, not an answer time.
  expect(
    kind(
      account("a", {
        answered_at: answered,
        checked_for: BOTH,
        readiness: r("ready", { checked: true }),
      }),
    ).kind,
  ).toBe("checked");
  // A later failure on one kind of work names only that kind.
  expect(
    kind(
      account("a", {
        answered_at: answered,
        readiness: r("failing", { failing_for: ["deep"] }),
      }),
    ),
  ).toEqual({ kind: "failing", tiers: ["deep"] });
  expect(
    kind(
      account("a", {
        answered_at: answered,
        checked_for: BOTH,
        readiness: r("checked_since_failure"),
      }),
    ).kind,
  ).toBe("checked_since_failure");
  expect(
    kind(account("a", { answered_at: answered, readiness: r("needs_check") }))
      .kind,
  ).toBe("needs_check");
  // A pause and a failed check still outrank readiness.
  expect(
    kind(
      account("a", {
        paused_until: answered,
        readiness: r("ready", { recent: true }),
      }),
    ).kind,
  ).toBe("paused");
  expect(
    kind(
      account("a", {
        check_failed_for: ["deep"],
        readiness: r("ready", { recent: true }),
      }),
    ).kind,
  ).toBe("failed");
});
