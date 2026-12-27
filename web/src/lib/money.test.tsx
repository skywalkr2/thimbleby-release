import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { formatNumber, parseAmount, useAmount, useEstimate, useMoney, usePrice, useSmallMoney, useSpent, useTotal, useWriteAmount } from "./money";
import { WordingProvider } from "./wording";

const wrap = (locale?: string, overrides: Record<string, string> = {}) =>
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <WordingProvider locale={locale} overrides={overrides}>
        {children}
      </WordingProvider>
    );
  };

test("an amount is written to two decimals in the number format of the workspace's language", () => {
  const us = renderHook(() => useWriteAmount(), { wrapper: wrap("en-US") }).result.current;
  expect(us(1.5)).toBe("$1.50");
  expect(us(1234.5)).toBe("$1,234.50");
  // A language that writes a comma before the cents gets one; the sign is still the sheet's.
  const de = renderHook(() => useWriteAmount(), { wrapper: wrap("de-DE") }).result.current;
  expect(de(1234.5)).toBe("$1.234,50");
});

test("one writer serves every formatter: totals, estimates, small prices, amounts the person sets and what was spent", () => {
  const { result } = renderHook(() => ({ money: useMoney(), total: useTotal(), estimate: useEstimate(), small: useSmallMoney(), amount: useAmount(), spent: useSpent() }), {
    wrapper: wrap("en-US"),
  });
  const r = result.current;
  expect(r.money(0.8)).toBe("$0.80");
  expect(r.money(0.001)).toBe("less than a cent");
  expect(r.total(0)).toBe("$0.00");
  expect(r.total(0.001)).toBe("$0.00");
  expect(r.estimate(0.8)).toBe("About $0.80");
  expect(r.estimate(null)).toBeNull();
  expect(r.small(0.004)).toBe("$0.004");
  expect(r.small(0.25)).toBe("$0.25");
  expect(r.small(3)).toBe("$3.00");
  expect(r.amount(2)).toBe("$2");
  expect(r.amount(0.1)).toBe("$0.10");
  expect(r.spent(0.5, [0.4, 0.6])).toBe("Cost $0.50, estimated at $0.40 to $0.60");
  // A call that got no answer counts its estimate: the cost line says how much of the cost that is, and nothing without one.
  expect(r.spent(0.5, [0.4, 0.6], 0.08)).toBe("Cost $0.50, estimated at $0.40 to $0.60 · $0.08 of it may have been charged: a call got no answer, so its estimate is counted");
  expect(r.spent(0.5, null, 0.08)).toBe("Cost $0.50 · $0.08 of it may have been charged: a call got no answer, so its estimate is counted");
  expect(r.spent(0.5, null, 0)).toBe("Cost $0.50");
  // A cost under a cent is not followed by an estimate that only repeats it.
  expect(r.spent(0.001, [0.0004, 0.01])).toBe("Cost less than a cent");
  // An estimate that reached far above what the finished work cost is not said; one near it is.
  expect(r.spent(0.002, [0.002, 0.37])).toBe("Cost less than a cent");
  expect(r.spent(0.05, [0.05, 0.9])).toBe("Cost $0.05");
  expect(r.spent(0.03, [0.02, 0.08])).toBe("Cost $0.03, estimated at $0.02 to $0.08");
  expect(r.spent(0.9, [0.2, 0.4])).toBe("Cost $0.90, estimated at $0.20 to $0.40");
  expect(r.spent(0.5, null, null)).toBe("Cost $0.50");
});

test("the sign and the words around an amount are the sheet's, so a workspace can word them its own way", () => {
  const write = renderHook(() => useWriteAmount(), { wrapper: wrap("en-US", { "money.usd": "USD {amount}" }) }).result.current;
  expect(write(2)).toBe("USD 2.00");
});

test("a price in another currency names it from the sheet; US dollars are written like any amount", () => {
  const price = renderHook(() => usePrice(), { wrapper: wrap("en-US") }).result.current;
  expect(price(5, "USD")).toBe("$5.00");
  expect(price(5, "")).toBe("$5.00");
  expect(price(5, "eur")).toBe("5.00 eur");
});

test("an unknown language tag is written plainly, never an error", () => {
  expect(formatNumber(1.5, "not a tag")).toBe("1.50");
});

test.each([
  ["1.5", undefined, 1.5],
  ["$1.50", undefined, 1.5],
  [" $ 1.50 ", "en-US", 1.5],
  ["US$1,234.50", "en-US", 1234.5],
  ["1,234", "en-US", 1234],
  ["0.10", "en-US", 0.1],
  [".5", "en-US", 0.5],
  ["2", "en-US", 2],
  ["1,50", "de-DE", 1.5],
  ["1.234,50", "de-DE", 1234.5],
  ["$1,50", "de-DE", 1.5],
  // A plain number with a point is read as it is, in any language.
  ["1.5", "de-DE", 1.5],
  ["-2", "en-US", -2],
])("%s typed in %s is the amount %d", (text, locale, amount) => {
  expect(parseAmount(text, locale)).toBe(amount);
});

// A comma that does not group thousands in threes is not part of an amount where a point is the decimal mark.
test.each(["", "abc", "$", "1.2.3,4,5x", "--", "1,50", "1,5", "$1,000,00"])("%j is not an amount", (text) => {
  expect(parseAmount(text, "en-US")).toBeNull();
});

test("'1.5' and '$1.50' are the same amount, in any language", () => {
  for (const locale of ["en-US", "en-GB", "de-DE", "fr-FR", undefined]) {
    expect(parseAmount("1.5", locale)).toBe(parseAmount("$1.50", locale));
  }
});

test("a negative amount puts its minus before the sign: -$5.00, never $-5.00", () => {
  const { result } = renderHook(() => useWriteAmount(), { wrapper: wrap("en-US") });
  expect(result.current(-5)).toBe("-$5.00");
  expect(result.current(5)).toBe("$5.00");
});

describe("an amount typed with letters in it (S-0362)", () => {
  it("never reads 1e3 as 13 or 1e-7 as anything: a letter between the digits is not an amount", async () => {
    const { parseAmount } = await import("./money");
    expect(parseAmount("1e3")).toBeNull();
    expect(parseAmount("1e-7")).toBeNull();
    expect(parseAmount("12abc3")).toBeNull();
    expect(parseAmount("1.5-2")).toBeNull();
  });

  it("still reads a sign or a currency word beside the digits", async () => {
    const { parseAmount } = await import("./money");
    expect(parseAmount("$1.50")).toBe(1.5);
    expect(parseAmount("USD 1.50")).toBe(1.5);
    expect(parseAmount("1.50 USD")).toBe(1.5);
    expect(parseAmount("-$5")).toBe(-5);
    expect(parseAmount("1,250.50")).toBe(1250.5);
    expect(parseAmount("1,50")).toBeNull();
  });

  it("writes a tiny amount as digits, never in the exponent form", async () => {
    const { plainDigits } = await import("./money");
    expect(plainDigits(1e-7)).toBe("0.0000001");
    expect(plainDigits(2.5)).toBe("2.5");
  });
});
