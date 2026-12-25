// The frame every screen shares (S-1322, S-1324, S-1385): the header and the side menu stay while a screen loads or fails, the page's
// add button is in the header in every state, and a failed read says what failed with Try again beside the message. Project `layout`.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen, PAGE_LOAD, screenReady } from "./open-screen";

const SCREENS = ["today", "work/open", "work/followups", "records/people", "records/files", "schedule"];

/** Holds every read the screen makes (the stream and the first configuration read stay, as a person's app has them by then). */
async function hold(page: Page): Promise<() => void> {
  let release: () => void = () => undefined;
  const released = new Promise<void>((resolve) => (release = resolve));
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    if (route.request().method() !== "GET" || url.pathname.endsWith("/events") || url.pathname.endsWith("/runtime-config")) return route.fallback();
    await released;
    return route.fallback().catch(() => undefined);
  });
  return release;
}

for (const width of [1440, 1024]) {
  test(`at ${width}: while a screen loads the header, the side menu, the title and a loading placeholder are on screen`, async ({ page }) => {
    // Six screens, each opened twice.
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: 900 });
    for (const hash of SCREENS) {
      await openScreen(page, "today");
      const release = await hold(page);
      await page.goto("about:blank");
      await page.goto(`?token=e2e-token#${hash}`);
      await expect(page.locator("header")).toBeVisible(PAGE_LOAD);
      await expect(page.getByRole("link", { name: "Today" }).first()).toBeVisible(PAGE_LOAD);
      await expect(page.locator("main h1").first(), hash).toBeVisible(PAGE_LOAD);
      await expect(page.locator("main [data-skeleton], main [aria-busy='true']").first(), hash).toBeVisible(PAGE_LOAD);
      release();
      await page.unroute("**/api/**");
      await screenReady(page);
    }
  });
}

test("the Files header has its Add a file button while the page loads and when it fails", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "today");
  await page.route("**/api/files", (route) => route.fulfill({ status: 500, json: { detail: "" } }));
  await page.goto("about:blank");
  await page.goto("?token=e2e-token#records/files");
  const add = page.locator("[data-page-header]").getByRole("button", { name: "Add a file" });
  await expect(add).toBeVisible(PAGE_LOAD);
  await expect(page.getByRole("alert").filter({ hasText: "The files couldn't be loaded." })).toBeVisible({ timeout: 20_000 });
  await expect(add).toBeVisible();
});

test("a failed read says what failed, that nothing is lost, and Try again stands beside the message", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "today");
  await page.route("**/api/followups**", (route) => route.fulfill({ status: 500, json: { detail: "" } }));
  await page.goto("about:blank");
  await page.goto("?token=e2e-token#work/followups");
  const failed = page.getByRole("alert").filter({ hasText: "Follow-ups couldn't be loaded." });
  await expect(failed).toBeVisible({ timeout: 20_000 });
  await expect(failed).toContainText("Nothing is lost.");
  const message = await failed.locator("p").first().boundingBox();
  const retry = await failed.getByRole("button", { name: "Try again" }).boundingBox();
  expect(retry!.x - (message!.x + message!.width), "the button follows the message").toBeLessThan(48);
  expect(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)).toBe(false);
});
