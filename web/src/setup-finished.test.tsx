import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "./App";
import words from "./wording/en.json";
import type { S } from "./lib/api";
import { fakeApi, rcFixture, renderApp, setupStep, setupView, statusFixture, type Routes } from "./test-utils";

// Once setup is finished nothing leads back to it (S-3251): each thing it did is done in its own place, and what needs a look opens there.

const STEPS = ["workspace", "work", "ai", "mail", "backup", "people"];
/** Every step done, or left out on purpose, but the ones named. */
const setup = (...left: string[]) => setupView(STEPS.map((id) => setupStep(id, left.includes(id) ? {} : id === "people" ? { skipped: true } : { done: true })));

function open(at: string, answer: S["SetupView"], ai: S["Status"]["ai"] = { state: "ok", detail: null }, extra: Routes = {}) {
  window.location.hash = at;
  const calls = fakeApi({
    "GET panels": () => [],
    "GET asks": () => [],
    "GET watch": () => [],
    "GET ai-accounts": () => [],
    "GET settings": () => ({ fingerprint: "fp", items: [] }),
    "GET setup": () => answer,
    "GET status": () => statusFixture({}, { ai }),
    ...extra,
  });
  renderApp(<App rc={rcFixture()} />);
  return calls;
}

const statusOpen = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(await screen.findByRole("button", { name: /^App status: / }));
  return await screen.findByRole("dialog");
};

afterEach(() => {
  window.location.hash = "";
});

for (const state of ["untested", "failing", "not_set_up"] as const) test(`with setup finished, an account that is ${state} opens in Settings, not setup`, async () => {
  const adds = state === "not_set_up";
  const user = userEvent.setup();
  open("records/files", setup(), { state, detail: null });
  const dialog = await statusOpen(user);
  expect(dialog).not.toHaveTextContent(/setup guide/i);
  await user.click(within(dialog).getByRole("button", { name: adds ? "Add an AI account" : "Open AI accounts" }));
  await waitFor(() => expect(window.location.hash).toBe("#settings/ai"));
  expect(screen.queryByRole("heading", { level: 1, name: "Getting started" })).toBeNull();
  // With no account the form that adds one is open there, so nobody has to look for it.
  if (adds) expect(await screen.findByRole("dialog", { name: words["ai_add.title"] })).toBeInTheDocument();
});

test("with a step left, an account that needs a look still opens in Settings, and one never added opens its step of setup", async () => {
  const user = userEvent.setup();
  open("records/files", setup("people"), { state: "failing", detail: "The account said no." });
  await user.click(within(await statusOpen(user)).getByRole("button", { name: "Open AI accounts" }));
  await waitFor(() => expect(window.location.hash).toBe("#settings/ai"));
});

test("with the AI step left, Add an AI account opens that step", async () => {
  const user = userEvent.setup();
  open("records/files", setup("ai"), { state: "not_set_up", detail: null });
  await user.click(within(await statusOpen(user)).getByRole("button", { name: "Add an AI account" }));
  await waitFor(() => expect(window.location.hash).toBe("#setup"));
});

test("with setup finished, Set up backups opens the Backups page of Settings", async () => {
  const user = userEvent.setup();
  open("records/files", setup());
  await user.click(within(await statusOpen(user)).getByRole("button", { name: "Set up backups" }));
  await waitFor(() => expect(window.location.hash).toBe("#settings/backups"));
});
