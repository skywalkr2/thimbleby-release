import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import type { S } from "../lib/api";
import { fakeApi, renderApp } from "../test-utils";
import { WorkCosts } from "./WorkCosts";

const COSTS: S["AiWorkCosts"] = {
  window_days: 7,
  days: 2,
  tiers: [
    {
      name: "routine",
      label: null,
      runs: 30,
      unpriced_runs: 2,
      cost_per_day_usd: 0.3,
      kinds: [
        { name: "sort-mail", label: "Sort mail", runs: 28, unpriced_runs: 0, cost_per_day_usd: 0.3 },
        { name: "ex/draft-chapter", label: "Draft chapter", runs: 2, unpriced_runs: 2, cost_per_day_usd: 0 },
      ],
    },
    { name: "deep", label: null, runs: 0, unpriced_runs: 0, cost_per_day_usd: null, kinds: [] },
    { name: "account_check", label: null, runs: 1, unpriced_runs: 0, cost_per_day_usd: 0.004, kinds: [{ name: "account_check", label: "Account check", runs: 1, unpriced_runs: 0, cost_per_day_usd: 0.004 }] },
  ],
};

const open = (costs: S["AiWorkCosts"], accounts: unknown[] = [{ name: "main" }]) => {
  fakeApi({ "GET ai/routing": () => ({ kinds: [], tiers: [], rules: [], costs }), "GET ai/accounts": () => accounts });
  return renderApp(<WorkCosts />);
};
const cells = (row: HTMLElement) => [...row.children].map((c) => c.textContent);

test("what each kind of work costs a day is a table: one line a kind, over the days there was work, with no price said as such", async () => {
  open(COSTS);
  const table = await screen.findByRole("table", { name: "What each kind of work costs a day" });
  expect(within(table).getAllByRole("row").map(cells)).toEqual([
    ["Kind of work", "Calls", "Cost a day"],
    ["Everyday work", "30", "$0.30"],
    ["Sorting mail", "28", "$0.30"],
    ["Draft chapter", "2", "No price known"],
    ["Checking accounts", "1", "$0.004"],
    ["All of it", "31", "$0.30"],
  ]);
  expect(screen.getByText(/Worked out over the 2 days there was any work in the last 7 days\./)).toBeInTheDocument();
  expect(screen.getByText("2 calls had no known price, so these amounts are the least it cost.")).toBeInTheDocument();
});

test("with no work yet it says so, and with no account there is nothing", async () => {
  const shown = open({ window_days: 7, days: 0, tiers: [] });
  expect(await screen.findByText("There was no work in the last 7 days, so there is no cost to show.")).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
  shown.unmount();
  const none = open({ window_days: 7, days: 0, tiers: [] }, []);
  await waitFor(() => expect(none.container.querySelector("[data-work-costs]")).toBeNull());
});
