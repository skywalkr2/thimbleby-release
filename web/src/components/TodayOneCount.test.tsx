import "@testing-library/jest-dom/vitest";
import { screen, waitFor } from "@testing-library/react";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { RestartProvider } from "../lib/restart";
import { forgetLine, useTodayCount } from "../lib/today";
import { fakeApi, Refuse, renderApp, statusFixture, type Routes } from "../test-utils";
import { Today } from "./Today";

// Every row Today draws is counted (design 7.7): on a day with nothing else, a row that asks the person to act is one thing that needs
// them, in the heading and in every other place that gives the number, and nothing on the screen says that nothing does.

const Menu = () => <output data-testid="menu">{String(useTodayCount())}</output>;

function show(extra: Routes) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  fakeApi({
    "GET today/queue": () => [],
    "GET changes": () => [],
    "GET followups": () => [],
    "GET plugin-today": () => [],
    "GET acts": () => ({ acts: [], next: null }),
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET stages/requests": () => [],
    "GET today/agenda": () => [],
    "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0 }),
    "GET watch": () => [],
    "GET projects": () => [],
    "GET status": () => statusFixture({}, { assistant: { last_run_at: "2026-10-20T08:00:00Z" } }),
    "GET runtime-config": () => ({ instance: null }),
    ...extra,
  });
  renderApp(
    <RestartProvider hellos={1}>
      <Menu />
      <Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={vi.fn()} shortcuts={{ next: "j", previous: "k" }} />
    </RestartProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  forgetLine();
});

const saysNothing = () => document.querySelector("[data-queue-empty], [data-all-clear]") !== null || screen.queryByText(/nothing needs you/i) !== null;

test("reminders that have stopped are one thing that needs the person, never under a card that says nothing does", async () => {
  show({ "GET reminders/where": () => ({ where: "mail", account: "mailbox:work", standing: null, stale: ["acting"], accounts: [], missing: {}, switch_on: [] }) });
  expect(await screen.findByRole("button", { name: "Look again" })).toBeInTheDocument();
  await waitFor(() => expect(screen.getByTestId("menu")).toHaveTextContent("1"));
  expect(saysNothing()).toBe(false);
});

test("a connection whose add-on isn't running is one thing that needs the person, never under a card that says nothing does", async () => {
  const source = { id: "S1", label: "Mail", connector: "journey-mail/inbox", connector_label: "", enabled: true, reads: ["mail"], sides: [] } as unknown as S["AccountHealthSource"];
  show({ "GET watch/account-health": () => [source], "GET packs": () => ({ enabled: true, feeds: [], available: [], installed: [] }) });
  expect(await screen.findByRole("button", { name: "Open Add-ons" })).toBeInTheDocument();
  await waitFor(() => expect(screen.getByTestId("menu")).toHaveTextContent("1"));
  expect(saysNothing()).toBe(false);
});

test("while how reminders go isn't known, nothing is said to need the person or not, and a read that failed says so with a retry", async () => {
  let answer: (view: unknown) => void = () => {};
  show({ "GET reminders/where": () => new Promise((resolve) => (answer = resolve)) });
  await waitFor(() => expect(document.querySelector("[data-new-slot]")).not.toBeNull());
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(saysNothing()).toBe(false);
  expect(screen.getByTestId("menu")).toHaveTextContent("null");
  answer(new Refuse(500, "no"));
  expect(await screen.findByText(/Couldn't check whether your reminders still go out/)).toBeInTheDocument();
  expect(saysNothing()).toBe(false);
});

test("with nothing at all, the count is nothing and Today says so", async () => {
  show({});
  await waitFor(() => expect(screen.getByTestId("menu")).toHaveTextContent("0"));
  await waitFor(() => expect(saysNothing()).toBe(true));
});

test("a suggested area is not one of the things that need the person: the menu counts none, Today says so, and the suggestion stands after it", async () => {
  const area = { key: "area:AREA-1", group: "review", kind: "area", text: "Dentist", subject: "AREA-1", reason: "They are about your teeth.", count: 2, names: ["One", "Two"], untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} } as unknown as S["QueueLineView"];
  show({ "GET today/queue": () => [area] });
  await waitFor(() => expect(screen.getByTestId("menu")).toHaveTextContent("0"));
  const row = await waitFor(() => {
    const found = document.querySelector('[data-queue-line="area"]');
    expect(found).not.toBeNull();
    return found!;
  });
  const none = document.querySelector("[data-queue-empty], [data-all-clear]");
  expect(none).not.toBeNull();
  expect(none!.compareDocumentPosition(row) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});
