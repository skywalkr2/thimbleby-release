import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useDayCostWords, useSortingCostWords } from "./sorting-cost";
import { WordingProvider } from "./wording";
import { api } from "./api";

const wrap = ({ children }: { children: ReactNode }) => (
  <WordingProvider base={{ assistant: "Reginald" }}>
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider>
  </WordingProvider>
);

async function words(cost: Record<string, unknown>) {
  vi.spyOn(api, "sortingCost").mockResolvedValue(cost as never);
  const { result } = renderHook(() => useSortingCostWords(), { wrapper: wrap });
  await waitFor(() => expect(result.current).not.toBeNull());
  return result.current as string;
}

afterEach(() => vi.restoreAllMocks());

test("a pay-per-use account's day is an estimate in money for the day's messages", async () => {
  expect(await words({ kind: "money", messages: 60, runs: 3, estimate_usd: 0.4, measured: true })).toBe("Sorting about 60 messages a day costs about $0.40. Reading the ones that matter and working on them costs more, up to your limit for the day.");
});

test("from the third day with work, the sorting's cost stands beside what my own days cost (S-3112)", async () => {
  const day = { kind: "money", messages: 60, runs: 3, measured: true, day_usd: 0.85, days: 5 };
  expect(await words({ ...day, estimate_usd: 0.4 })).toBe("Sorting about 60 messages a day costs about $0.40. Everything Reginald did cost about $0.85 a day over your last 5 days with work.");
  expect(await words({ ...day, estimate_usd: 0.001 })).toBe("Sorting about 60 messages a day costs less than a cent. Everything Reginald did cost about $0.85 a day over your last 5 days with work.");
  const { result } = renderHook(() => useDayCostWords(), { wrapper: wrap });
  await waitFor(() => expect(result.current).toBe("Everything Reginald did cost about $0.85 a day over your last 5 days with work."));
});

test("a plan's day is runs a day from the plan, with no money", async () => {
  const said = await words({ kind: "runs", messages: 60, runs: 3, estimate_usd: null, measured: false });
  expect(said).toBe("Sorting about 60 messages a day takes about 3 runs from your plan. Reading the ones that matter and working on them takes more.");
  expect(said).not.toContain("$");
});

test("an account whose price isn't known says so, in runs", async () => {
  expect(await words({ kind: "unknown", messages: 1, runs: 1, estimate_usd: null, measured: true })).toBe(
    "Sorting about 1 message a day takes about 1 run; the price of this account isn't known. Reading the ones that matter and working on them takes more.",
  );
});

test("with no account the words say the built-in rules sort", async () => {
  expect(await words({ kind: "none", messages: 60, runs: 3, estimate_usd: null, measured: false })).toBe(
    "Until an AI account is added, sorting uses the built-in rules.",
  );
});

test("an amount under a cent reads 'less than a cent', never 'about less than a cent'", async () => {
  const said = await words({ kind: "money", messages: 6, runs: 1, estimate_usd: 0.001, measured: false });
  expect(said).toBe("Sorting about 6 messages a day costs less than a cent. Reading the ones that matter and working on them costs more, up to your limit for the day.");
  expect(said).not.toMatch(/about less/);
});

test("a hook told there is nothing to estimate for says nothing and asks nothing", async () => {
  const asked = vi.spyOn(api, "sortingCost").mockResolvedValue({ kind: "money", messages: 12, runs: 1, estimate_usd: 0.001, measured: false } as never);
  const { result } = renderHook(() => useSortingCostWords(false), { wrapper: wrap });
  expect(result.current).toBeNull();
  expect(asked).not.toHaveBeenCalled();
});
