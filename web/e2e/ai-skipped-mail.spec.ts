// A person who chose "Skip for now" on Your AI account and then reaches the mail step is told what connecting does now:
// it reads mail only into their own records, with nothing going to an AI, and what begins once the assistant is turned on.
import { expect } from "@playwright/test";
import { test } from "./test";
import { pressStart, showSteps } from "./journey-helpers";

const LOADED = { timeout: 30_000 };

test("after Your AI account is left out, the mail step says no AI sees the mail until the assistant is on (S-0916)", async ({ page }, info) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("?token=e2e-token");
  await expect(page.getByRole("heading", { level: 1, name: "Getting started" })).toBeVisible(LOADED);
  await pressStart(page);
  await showSteps(page);
  const steps = page.getByRole("navigation", { name: /steps/i });
  await steps.locator('button[data-screen="ai"]').click();
  const main = page.getByRole("main");
  await page.getByRole("button", { name: "Skip for now" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Leave it out" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await steps.locator('button[data-screen="mail"]').click();
  const box = page.getByRole("checkbox", { name: "Set aside newsletters, sales and mailing lists" });
  await expect(box).toBeVisible(LOADED);
  // What reaches the AI account is said in the fold under the choice: opened, as the person opens it, it can be read.
  await main.locator("[data-sorting-privacy] summary").click();
  await expect(main.getByText(/no AI account is on, so nothing in it goes to an AI/)).toBeVisible();
  await expect(main.getByText(/While this is on, every message's sender, subject and category go to your AI account/)).toHaveCount(0);
  await page.screenshot({ path: info.outputPath("mail-after-ai-skipped.png"), fullPage: true });
});
