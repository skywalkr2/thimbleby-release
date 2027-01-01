import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { fakeApi, Refuse, renderApp, statusFixture, type Routes } from "../test-utils";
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
  renderApp(<Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onHandIn={vi.fn()} onOpenRecord={vi.fn()} />);
  return calls;
};

afterEach(() => {
  vi.unstubAllGlobals();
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

const payment = { ...expiry, state: "bill" as const, text: "The house payment is withdrawn automatically" };

test("a payment has Got it on its row: one press takes it away, says it won't come back, and Undo brings it back (S-3242)", async () => {
  const user = userEvent.setup();
  const calls = show([payment]);
  await user.click(await screen.findByRole("button", { name: /^Got it/ }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST date-reminders/put-away").map((c) => c.body)).toEqual([{ key: payment.key, how: "done" }]));
  expect(await screen.findByText("You won’t be reminded of this payment again.")).toBeInTheDocument();
  expect(screen.queryByText(/Marked as done/)).toBeNull();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST suggestions/not-now/SIG-1/undo")).toBe(true));
});

test("a payment's menu opens it, puts it off or says it isn't needed, and never offers It's done beside Got it (S-3242)", async () => {
  const user = userEvent.setup();
  show([payment]);
  const menu = await menuOf(user, "date_reminder");
  expect(within(menu).getByRole("menuitem", { name: "Open it" })).toBeInTheDocument();
  expect(within(menu).getByRole("menuitem", { name: "I don’t need this" })).toBeInTheDocument();
  expect(within(menu).getByRole("menuitem", { name: /^In 7 days/ })).toBeInTheDocument();
  expect(within(menu).queryByRole("menuitem", { name: "It’s done" })).toBeNull();
});

test("a payment the person could not put away stays on Today, and nothing says it went (S-3242)", async () => {
  const user = userEvent.setup();
  fakeApi({ ...routes([payment]), "POST date-reminders/put-away": () => new Refuse(503, "The app is busy.") });
  renderApp(<Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onHandIn={vi.fn()} onOpenRecord={vi.fn()} />);
  await user.click(await screen.findByRole("button", { name: /^Got it/ }));
  await waitFor(() => expect(document.querySelector('[data-queue-line="date_reminder"]')).not.toBeNull());
  expect(screen.queryByText("You won’t be reminded of this payment again.")).toBeNull();
});

test.each(["deadline", "renewal", "expiry", "warranty"] as const)("a %s keeps its buttons: Open it on the row and It's done in the menu (S-3242)", async (state) => {
  const user = userEvent.setup();
  show([{ ...expiry, state }]);
  expect(await screen.findByRole("button", { name: /^Open it/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Got it/ })).toBeNull();
  expect(within(await menuOf(user, "date_reminder")).getByRole("menuitem", { name: "It’s done" })).toBeInTheDocument();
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
