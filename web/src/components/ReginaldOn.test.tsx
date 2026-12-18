import "@testing-library/jest-dom/vitest";
import userEvent from "@testing-library/user-event";
import { screen } from "@testing-library/react";
import type { S } from "../lib/api";
import { fakeApi, renderApp } from "../test-utils";
import { ReginaldOn } from "./ReginaldOn";

const account = (price: S["AiAccountView"]["price"], extra: Partial<S["AiAccountView"]> = {}) =>
  ({
    name: "main",
    label: "Main",
    kind: "service-a",
    adapter: "adapter-one",
    models: { everyday: "model-a" },
    used_for: ["routine", "deep"],
    backup_for: [],
    has_key: true,
    key_state: "saved",
    checked_at: new Date().toISOString(),
    check_failed_for: [],
    price,
    ...extra,
  }) as S["AiAccountView"];

function open(price: S["AiAccountView"]["price"]) {
  fakeApi({
    "GET setup": () => ({ steps: [], finished: false, local: true, first_go_given: false }),
    "GET ai/accounts": () => [account(price)],
    "GET ai/endpoints": () => [],
    "GET watch/sorting-cost": () => ({ kind: "none", messages: 0, runs: 0, estimate_usd: null, measured: false }),
  });
  renderApp(<ReginaldOn />);
}

test("before Turn on the price is stated: a price with its unit, Included, or Price unknown, never implied by the check passing (S-0918)", async () => {
  open({ kind: "priced", uses: [{ tiers: ["routine"], input_per_million: 1, output_per_million: 5 }], varies: false });
  expect(await screen.findByText("Main: Price: $1.00 to read and $5.00 to write, per million text units")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Turn on" })).toBeInTheDocument();
});

test("an account that is included says Included", async () => {
  open({ kind: "included", uses: [], varies: false });
  expect(await screen.findByText(/Main: Included/)).toBeInTheDocument();
});

test("an account whose check passed but whose model has no price still says Price unknown", async () => {
  open({ kind: "unknown", uses: [], varies: false });
  expect(await screen.findByText("Main: Price unknown")).toBeInTheDocument();
  expect(screen.queryByText(/to read and/)).toBeNull();
});

test("rates that differ by kind of work open in place before Turn on, with no model named (S-0918)", async () => {
  open({ kind: "priced", varies: true, uses: [{ tiers: ["routine"], input_per_million: 1, output_per_million: 5 }, { tiers: ["deep"], input_per_million: 3, output_per_million: 15 }] });
  expect(await screen.findByText("Main: Price differs by kind of work")).toBeInTheDocument();
  const button = screen.getByRole("button", { name: "See the rate for each kind of work" });
  expect(button).toHaveAttribute("aria-expanded", "false");
  await userEvent.setup().click(button);
  expect(button).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByText("everyday work: $1.00 to read and $5.00 to write, per million text units")).toBeInTheDocument();
  expect(screen.getByText("harder work: $3.00 to read and $15.00 to write, per million text units")).toBeInTheDocument();
  expect(document.body.textContent).not.toMatch(/model-a/);
});
