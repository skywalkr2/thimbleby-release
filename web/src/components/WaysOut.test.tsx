import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { forgetLine } from "../lib/today";
import { fakeApi, renderApp, statusFixture, type Routes } from "../test-utils";
import { Today } from "./Today";

type Line = S["QueueLineView"];
const line = (kind: Line["kind"], over: Partial<Line>): Line => ({ key: `${kind}:1`, group: "decide", kind, count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over });

const expiry = line("date_reminder", {
  key: "date_reminder:FACT-1",
  group: "risk",
  state: "expiry",
  text: "The lantern key",
  due: "2026-11-20",
  fact: "FACT-1",
  ways: ["done", "later", "not_needed"],
  snooze_days: [
    { days: 1, on: "2026-11-02" },
    { days: 7, on: "2026-11-08" },
  ],
});
const name = line("who_is", { key: "question:Q-1", question: "Q-1", text: "Wren Harrow", ways: ["leave_name", "later"] });

const routes = (lines: Line[]): Routes => ({
  "GET status": () => statusFixture({}, { assistant: { last_run_at: "2026-10-20T08:00:00Z" } }),
  "GET today/queue": () => lines,
  "GET people": () => [],
  "GET changes": () => [],
  "GET followups": () => [],
  "GET plugin-today": () => [],
  "GET stages/records": () => [],
  "GET stages/ready": () => [],
  "GET stages/requests": () => [],
  "GET today/agenda": () => [],
  "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0 }),
  "GET setup": () => ({ finished: true, steps: [], settled: 3, total: 3 }),
  "GET watch": () => [],
  "GET projects": () => [],
  "GET runtime-config": () => ({ instance: null }),
  "POST date-reminders/put-away": () => ({ signal: "SIG-1", until: null }),
  "POST suggestions/not-now": () => ({ signal: "SIG-2", until: "2026-11-02T00:00:00+00:00" }),
  "POST suggestions/not-now/SIG-1/undo": () => ({ ok: "SIG-1" }),
  "POST suggestions/not-now/SIG-2/undo": () => ({ ok: "SIG-2" }),
  "POST questions/Q-1/answer": () => ({ ok: "Q-1", request: null }),
  "POST questions/Q-1/answer/undo": () => ({ ok: "Q-1" }),
});

async function menuOf(user: ReturnType<typeof userEvent.setup>, kind: string) {
  const row = await waitFor(() => {
    const found = document.querySelector<HTMLElement>(`[data-queue-line="${kind}"]`);
    if (!found) throw new Error("the row isn't drawn yet");
    return found;
  });
  await user.click(within(row).getByRole("button", { name: /^More/ }));
  return screen.findByRole("menu");
}

const show = (lines: Line[]) => {
  const calls = fakeApi(routes(lines));
  renderApp(<Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onHandIn={vi.fn()} onOpenRecord={vi.fn()} shortcuts={{ next: "j", previous: "k" }} />);
  return calls;
};

afterEach(() => {
  vi.unstubAllGlobals();
  forgetLine();
});

test.each([
  ["It’s done", "done"],
  ["I don’t need this", "not_needed"],
])("%s on a renewal or an expiry puts it away at once, with Undo", async (label, how) => {
  const user = userEvent.setup();
  const calls = show([expiry]);
  await user.click(within(await menuOf(user, "date_reminder")).getByRole("menuitem", { name: label }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST date-reminders/put-away")?.body).toEqual({ key: expiry.key, how }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST suggestions/not-now/SIG-1/undo")).toBe(true));
});

test("Remind me later says the day each choice returns, and sends that day", async () => {
  const user = userEvent.setup();
  const calls = show([expiry]);
  const menu = await menuOf(user, "date_reminder");
  expect(within(menu).queryByRole("menuitem", { name: "Not now" })).toBeNull();
  await user.click(within(menu).getByRole("menuitem", { name: /^In 7 days · .*8/ }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST suggestions/not-now")?.body).toEqual({ key: expiry.key, until: "2026-11-08" }));
  expect(await screen.findByText(/^Back on Today on .*8/)).toBeInTheDocument();
});

test("a name nobody could place can be left as it is, or put off, from its own menu", async () => {
  const user = userEvent.setup();
  const calls = show([name]);
  const menu = await menuOf(user, "who_is");
  expect(within(menu).getByRole("menuitem", { name: "Not now" })).toBeInTheDocument();
  await user.click(within(menu).getByRole("menuitem", { name: "Leave the name as it is" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-1/answer")?.body).toEqual({ leave: true }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST questions/Q-1/answer/undo")).toBe(true));
});

test.each(["decision", "question", "owner", "overdue", "invitation", "since_yesterday", "terms", "needs_date"] as const)("a %s line can be put off, and the toast says the day it is back", async (kind) => {
  const user = userEvent.setup();
  const calls = show([line(kind, { text: "Pick the lamps", question: "Q-1", ways: ["later"] })]);
  await user.click(within(await menuOf(user, kind)).getByRole("menuitem", { name: "Not now" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST suggestions/not-now")?.body).toEqual({ key: `${kind}:1` }));
  expect(await screen.findByText(/^Back on Today on /)).toBeInTheDocument();
});
