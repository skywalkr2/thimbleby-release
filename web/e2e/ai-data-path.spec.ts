// Every AI option says where its data goes before the person chooses it (design 6.16): in the setup's AI step, under "Something
// else", each option shows its path in words, only the options verified to run on this computer sit under the line that says
// nothing leaves it, and nothing scrolls sideways at a desktop and a phone width. The kinds come from the real catalog.
import { expect } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";
import { toToday } from "./journey-helpers";

const LOADED = { timeout: 20_000 };

test("in setup, under Something else, every option shows where its data goes, at 1280 and 390 wide", async ({ page }) => {
  // This workspace already has an account; the guide lists the kinds as it does for a first one only while none is set up.
  await page.route("**/api/ai/accounts", (route) => (route.request().method() === "GET" ? route.fulfill({ json: [] }) : route.continue()));
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page, "setup");
    await expect(page.locator("[data-walkthrough]")).toBeVisible(LOADED);
    // The step list is a row of buttons on a wide window and a menu on a phone: the AI step is reached by its own button.
    const step = page.locator('nav button[data-screen="ai"]');
    if (!(await step.isVisible())) await page.getByRole("button", { name: "Steps", exact: true }).click();
    await step.click();
    const main = page.locator("#main");
    await expect(main.getByRole("heading", { level: 2, name: "Your AI account" })).toBeVisible(LOADED);
    await main.getByRole("radio", { name: /Something else/ }).check();
    for (const title of [/^Another service/, /^An app or program/, /^One on this computer/]) {
      const line = main.getByRole("button", { name: title });
      if ((await line.count()) === 0) continue;
      if ((await line.getAttribute("aria-expanded")) !== "true") await line.click();
    }
    // Every option under a line has its Details folded under it; opened, each shows its path, in words, before it is chosen.
    const summaries = main.locator(".else-body [data-radio-details] > summary");
    for (let i = (await summaries.count()) - 1; i >= 0; i--) await summaries.nth(i).click();
    const paths = main.locator(".else-body [data-data-path]");
    const count = await paths.count();
    expect(count).toBeGreaterThan(0);
    for (let i = 0; i < count; i++) {
      await expect(paths.nth(i)).toBeVisible();
      await expect(paths.nth(i)).toHaveText(/^(Stays on this computer\.|Goes to .+\.|Where its model runs isn't known|Where it goes depends)/);
    }
    // Only a local option sits under the line that says nothing leaves this computer; an app or program never does.
    for (const text of await main.locator('[data-group="computer"] [data-data-path]').allTextContents()) expect(text).toBe("Stays on this computer.");
    for (const text of await main.locator('[data-group="app"] [data-data-path]').allTextContents()) expect(text).not.toMatch(/Stays on this computer/);
    // No sideways scroll.
    const reach = await page.evaluate(() => ({ page: document.documentElement.scrollWidth, window: window.innerWidth }));
    expect(reach.page).toBeLessThanOrEqual(reach.window);
    await toToday(page);
  }
});
