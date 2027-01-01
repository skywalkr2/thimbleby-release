// S-1136 and S-1137, as one journey on a fresh install: a person names a command-line AI program in setup, answers that it may read open
// material only, and goes through the walkthrough. Every screen that says whether the assistant is ready (the setup summary, Today, the
// hand-in form, the setup guide) agrees that an account is in use; a hand-in they make then stops for want of access to its material, and
// Today says which account, which material and which source, and its one action puts that right and carries the hand-in to its review.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { expect } from "@playwright/test";
import { test } from "./test";
import { choose } from "./choose";
import { pressStart, showSteps, turnOnAndGoOn } from "./journey-helpers";
import { pasteIn } from "./paste-in";

const LOADED = { timeout: 60_000 };
const offset = Number(process.env.PW_PORT_OFFSET) || 0;
// The state folder the fresh server was started in (playwright.config.ts: the agent-account pair's port).
const state = join(tmpdir(), `cockpit-journeys-${8609 + offset}`);

test("S-1136, S-1137: a command-line account added in setup is ready on every screen, and a hand-in it may not read is stopped, named and put right from Today", async ({ page }) => {
  test.setTimeout(240_000);
  const info = JSON.parse(readFileSync(join(state, "info.json"), "utf8")) as { agent_command: string };
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("?token=e2e-token");
  await expect(page.getByRole("heading", { level: 1, name: "Getting started" })).toBeVisible(LOADED);
  await pressStart(page);
  const main = page.locator("main#main");
  await expect(main.getByRole("heading", { level: 2, name: "You" })).toBeVisible(LOADED);
  await main.getByLabel("Your full name").fill("Rowan Sample");
  await main.getByRole("button", { name: "Continue" }).click();
  await expect(main.getByRole("heading", { level: 2, name: "What it's for" })).toBeVisible(LOADED);
  await main.getByRole("button", { name: "Continue" }).click();
  await expect(main.getByRole("heading", { level: 2, name: "Your AI account" })).toBeVisible(LOADED);
  // With no key yet, the ways that cost nothing come first, whole at a laptop's and a phone's width.
  const free = main.locator("[data-free-ways]");
  await expect(free.getByRole("button")).toHaveCount(2);
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 900 });
    // The page lays itself out for its new width in the frame after the window changes.
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), { message: `no sideways scroll at ${width}px` }).toBeLessThanOrEqual(0);
    if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/setup-ai-${width}.png` });
  }
  await page.setViewportSize({ width: 1280, height: 900 });
  await main.getByRole("radio", { name: /Something else/ }).check();
  await main.getByRole("button", { name: /^An app or program/ }).click();
  // The last card of a long list: the cursor on it is clear of the step's footer, never under it.
  const agentCard = main.getByRole("radio", { name: /^Another command-line agent/ });
  await agentCard.focus();
  const clear = await agentCard.evaluate((radio) => {
    const card = radio.closest("[data-radio-card]")!.getBoundingClientRect();
    return { card: Math.round(card.bottom), footer: Math.round(document.querySelector("[data-step-footer]")!.getBoundingClientRect().top) };
  });
  console.log(`MEASURE the last card's bottom ${clear.card}, the step footer's top ${clear.footer}`);
  expect(clear.card, "the card the cursor is on is above the footer").toBeLessThanOrEqual(clear.footer);
  // Choosing a kind puts its own form in the list's place, so the card is gone once it is pressed.
  await agentCard.click();
  await main.locator("#ai-command").fill(info.agent_command);
  await main.locator("#ai-model").fill("stand-in");
  await choose(main.locator("#ai-agent-billing"), "A subscription: a run costs nothing more");
  await expect(main.getByText("Works. The check passed.")).toBeVisible(LOADED);
  await main.getByRole("radio", { name: /^No/ }).check();
  await main.getByRole("button", { name: "Continue" }).click();
  await turnOnAndGoOn(main);
  await showSteps(page);
  await page.getByRole("navigation", { name: /steps/i }).getByRole("button", { name: /^Where things stand/ }).click();
  // The setup summary: the account is done, never skipped, and nothing says the assistant has none.
  const row = main.getByText("Your AI account", { exact: true });
  await expect(row).toBeVisible(LOADED);
  const summary = (await main.innerText()).replace(/\s+/g, " ");
  // The page names the account between the step and its state.
  expect(summary).toMatch(/Your AI account Another command-line agent[^.]* Done Mail and calendar/);
  expect(summary).not.toMatch(/Your AI account Skipped|no AI account yet/);
  await main.getByRole("button", { name: "Go to Today" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible(LOADED);
  // Today: it offers the account its yes to private material, and never asks for an account to be added.
  await expect(page.locator('[data-queue-line="work_access"]')).toBeVisible(LOADED);
  await expect(page.locator('[data-queue-line="no_account"]')).toHaveCount(0);
  await expect(page.locator("main")).not.toContainText("Add an AI account so");
  // The setup guide says the same.
  await page.getByRole("button", { name: "Help" }).click();
  await page.getByRole("menuitem", { name: "Setup guide" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Getting started" })).toBeVisible(LOADED);
  await showSteps(page);
  await page.getByRole("navigation", { name: /steps/i }).getByRole("button", { name: /^Where things stand/ }).click();
  const guideMain = page.locator("main");
  await expect(guideMain.getByRole("heading", { name: "Where things stand" })).toBeVisible(LOADED);
  const guideWords = (await guideMain.innerText()).replace(/\s+/g, " ");
  expect(guideWords).toMatch(/Your AI account Another command-line agent[^.]* Done Mail and calendar/);
  expect(guideWords).not.toMatch(/Your AI account Skipped|no AI account yet/);
  await guideMain.getByRole("button", { name: "Go to Today" }).click();
  await expect(page.locator('[data-queue-line="work_access"]')).toBeVisible(LOADED);
  // The hand-in form names the account as kept from this material, never as none set up.
  await page.getByRole("button", { name: "Hand something in" }).first().click();
  const drawer = page.getByRole("dialog", { name: "Hand something in" });
  const note = `Ask the printer for the proof copies by Friday (${Date.now()})`;
  await pasteIn(drawer.getByLabel("Paste or type it here"), note);
  await drawer.getByRole("radio", { name: "Someone else" }).click();
  // S-1196: the form says private, and why, in the same word and the same reason the stopped line then gives.
  await expect(drawer).toContainText("isn't allowed to see private material yet", LOADED);
  await expect(drawer).toContainText("It counts as private because it is on the Personal side.", LOADED);
  await expect(drawer).not.toContainText("No AI account is set up");
  const sent = page.waitForResponse((r) => r.url().endsWith("/api/handin/sheet") && r.request().method() === "POST");
  await drawer.getByRole("button", { name: "Hand in", exact: true }).click();
  const request = ((await (await sent).json()) as { request: string }).request;
  // The run stops: Today's line names the account and the kind of material, and its one action lets that account see it.
  const stopped = page.locator(`[data-queue-line="refused"]`);
  await expect(stopped).toContainText("isn't allowed to see private material, so nothing was changed.", LOADED);
  await expect(stopped).toContainText("It counts as private because it is on the Personal side.", LOADED);
  await expect(stopped).not.toContainText("confidential");
  const allow = stopped.getByRole("button", { name: /^Let .+ see private material, such as “.+”$/ });
  await expect(allow).toBeVisible();
  await expect(stopped.getByRole("button", { name: "Try again" })).toHaveCount(0);
  await allow.click();
  await expect(page.getByRole("region", { name: "Notifications" })).toContainText("can now see private material. Trying again.", LOADED);
  await expect(stopped).toHaveCount(0, LOADED);
  // The run goes again and its review is the row of that very hand-in in What changed.
  await page.evaluate(() => void (window.location.hash = "work/changed"));
  const review = page.locator(`[data-row][data-choice="${request}"]`);
  await expect(review).toBeVisible(LOADED);
  const listed = (await (await page.request.get("api/changes")).json()) as Array<{ id: string; note: string | null; source_title: string | null }>;
  // What was pasted is the material of the hand-in, never the person's own note.
  expect(listed.find((c) => c.id === request)).toMatchObject({ source_title: note, note: null });
});
