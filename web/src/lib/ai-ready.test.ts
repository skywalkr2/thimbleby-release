import { hasAccount, readinessOf } from "./ai-ready";

test("an account in use is ready, tested or not or failing; a practice assistant or none is none (S-1136)", () => {
  expect(readinessOf({ state: "ok" })).toBe("ready");
  expect(readinessOf({ state: "untested" })).toBe("needs_check");
  expect(readinessOf({ state: "failing" })).toBe("failing");
  expect(readinessOf({ state: "not_set_up" })).toBe("none");
  expect(readinessOf({ state: "stand_in" })).toBe("none");
  expect(readinessOf(undefined)).toBeNull();
});

test("only an account that is set up counts as one, and nothing is claimed before the status has loaded", () => {
  expect(["ready", "needs_check", "failing"].every((r) => hasAccount(r as never))).toBe(true);
  expect(hasAccount("none")).toBe(false);
  expect(hasAccount(null)).toBe(false);
});
