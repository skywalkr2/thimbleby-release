import "@testing-library/jest-dom/vitest";
import { screen, waitFor } from "@testing-library/react";
import type { S } from "../lib/api";
import { time } from "../lib/dates";
import { fakeApi, renderApp } from "../test-utils";
import { AllClear } from "./TodayAllClear";
import { useCoverage } from "../lib/coverage";

const NOW = new Date(2026, 9, 19, 9, 0);
const LATEST = new Date(2026, 9, 19, 7, 40);
const read = (id: string, when: Date): S["WatchSourceView"] => ({
  id,
  label: id,
  connector: "kind-a",
  connector_label: "A kind",
  enabled: true,
  every_minutes: 15,
  items: 0,
  last: { outcome: "ok", started_at: when.toISOString(), new: 0, changed: 0, removed: 0 },
  read_at: when.toISOString(),
  failures: 0,
  problem: null,
});

function Card() {
  const found = useCoverage();
  return found ? <AllClear found={found} /> : null;
}

const due = (on: string, mine = true): S["ThisWeekView"]["due"][number] => ({ action: `ACT-${on}`, text: "Send the proofs", due: on, owners: [], mine, kind: "due", side: null });

function open(dues: S["ThisWeekView"]["due"] = []) {
  fakeApi({ "GET watch": () => [read("a", LATEST), read("b", new Date(2026, 9, 19, 6, 0))], "GET today/week": () => ({ first: "2026-10-19", last: "2026-10-23", due: dues, waiting: [], meetings: [] }) });
  renderApp(<Card />);
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});
afterEach(() => vi.useRealTimers());

test("an empty Today is one short card: that nothing needs the person, when things were read, the next to-do's day and the way to the to-dos", async () => {
  open([due("2026-10-23"), due("2026-10-21"), due("2026-10-20", false), due("2026-10-14")]);
  expect(await screen.findByRole("heading", { name: "Nothing needs you" })).toBeInTheDocument();
  expect(await screen.findByText("Your next to-do is due Wed, Oct 21.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "See your to-dos" }).getAttribute("href")).toMatch(/work\/open$/);
  expect(document.querySelectorAll("[data-queue-empty] :is(img, svg)")).toHaveLength(0);
});

test("with nothing of the person's due this week the card doesn't speak of a next to-do", async () => {
  open([due("2026-10-20", false)]);
  await screen.findByRole("heading", { name: "Nothing needs you" });
  await waitFor(() => expect(screen.getByText(/^Checked 2 connections/)).toBeInTheDocument());
  expect(screen.queryByText(/next to-do/)).toBeNull();
});

test("the coverage stays as a quiet line under the card, with Missed something?", async () => {
  open();
  expect(await screen.findByText(`Checked 2 connections, last at ${time(LATEST)}`)).toBeInTheDocument();
  expect(document.querySelector("[data-queue-empty] [data-coverage-line]")).not.toBeNull();
  expect(screen.getByRole("button", { name: "Tell it what" })).toBeInTheDocument();
});
