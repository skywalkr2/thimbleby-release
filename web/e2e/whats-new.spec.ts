// What's new after an upgrade (design 7.0, 11.7; S-3233): the first time Today opens in an upgraded workspace, a page with what the
// version brought opens by itself, once. Closed, it doesn't come back, its line has left Today, and Help has it from then on. It fits a
// phone, a tablet and a desk by day and by night. The server (`--upgraded`) is updated again by POST /__e2e/upgraded. The highlights are
// the app's own, from the changelog.
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { FIRST_SCREEN } from "./journey-helpers";
import { test } from "./test";

const SHOTS = process.env.WHATS_NEW_SHOTS;

let version = "";
test.beforeEach(async ({ request }) => {
  version = ((await (await request.post("__e2e/upgraded")).json()) as { version: string }).version;
});

const sheet = (page: Page) => page.getByRole("dialog", { name: `Thimbleby ${version}` });
const line = (page: Page) => page.locator('[data-queue-line="updated"]');

async function openToday(page: Page) {
  await page.goto("?token=e2e-token#today");
  await expect(page.locator("main").getByRole("heading", { level: 1, includeHidden: true })).toBeAttached(FIRST_SCREEN);
}

/** Opens Today again and waits until what the page depends on has been read and drawn, so one that would open by itself has opened. */
async function reloadToday(page: Page) {
  const reads = ["whats-new", "today/queue", "setup"].map((path) => page.waitForResponse((r) => new URL(r.url()).pathname === `/api/${path}`, FIRST_SCREEN));
  await page.reload();
  await Promise.all(reads);
  await expect(page.locator("main [data-skeleton]")).toHaveCount(0, FIRST_SCREEN);
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
}

test("an upgraded workspace opens the page by itself once; closed, it is found again in Help and its line is gone", async ({ page, request }) => {
  const told = (await (await request.get("api/whats-new", { headers: { Authorization: "Bearer e2e-token" } })).json()) as { show: { highlights: { title: string }[] }[] };
  await openToday(page);
  await expect(sheet(page)).toBeVisible(FIRST_SCREEN);
  await expect(sheet(page).getByRole("heading", { name: `Thimbleby ${version}` })).toBeFocused();
  for (const item of told.show[0].highlights) await expect(sheet(page).getByRole("heading", { name: item.title })).toBeVisible();
  await expect(sheet(page).getByRole("link", { name: /^All the changes, example.com/ })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(sheet(page)).toHaveCount(0);
  await expect(line(page)).toHaveCount(0);

  await reloadToday(page);
  await expect(sheet(page)).toHaveCount(0);
  await expect(line(page)).toHaveCount(0);

  const help = page.getByRole("button", { name: "Help" });
  await help.click();
  await page.getByRole("menuitem", { name: "What's new" }).click();
  await expect(sheet(page)).toBeVisible();
  await sheet(page).getByRole("button", { name: "Close" }).click();
  await expect(sheet(page)).toHaveCount(0);
  await expect(help).toBeFocused();
});

for (const scheme of ["light", "dark"] as const) {
  for (const width of [1440, 720, 390]) {
    test(`the page fits at ${width}px in ${scheme}: every highlight can be read, nothing runs out sideways and axe finds nothing`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme, reducedMotion: "reduce" });
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await openToday(page);
      await expect(sheet(page)).toBeVisible(FIRST_SCREEN);
      await expect(page.locator("main [data-skeleton]")).toHaveCount(0, FIRST_SCREEN);
      // Nothing in the dialog, the panel it scrolls in, nor the page under it, is wider than its room. (The dialog's own box is left out: the
      // shared footer reaches over the panel's padding to its edges.)
      const wide = await sheet(page).evaluate((dialog) => {
        const all = [dialog.parentElement!, ...Array.from(dialog.querySelectorAll<HTMLElement>("*"))].filter((el) => !el.closest("svg"));
        return all.filter((el) => el.getBoundingClientRect().right > window.innerWidth + 1 || (el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1)).map((el) => `${el.tagName} ${el.className}`);
      });
      expect(wide).toEqual([]);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
      const cards = await sheet(page).getByRole("listitem").evaluateAll((all) => all.map((el) => el.getBoundingClientRect().width));
      expect(cards.length).toBeGreaterThan(0);
      expect(Math.min(...cards), "a highlight has room for a sentence").toBeGreaterThan(240);
      const close = sheet(page).getByRole("button", { name: "Close" });
      await expect(close).toBeInViewport({ ratio: 1 });
      if (SHOTS) await page.screenshot({ path: `${SHOTS}/whats-new-${width}-${scheme}.png` });
      const found = await new AxeBuilder({ page }).include('[role="dialog"]').analyze();
      expect(found.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(", ")}`)).toEqual([]);
      await sheet(page).getByRole("listitem").last().scrollIntoViewIfNeeded();
      await expect(sheet(page).getByRole("listitem").last()).toBeInViewport();
      await close.click();
      await expect(sheet(page)).toHaveCount(0);
      if (width !== 390) return;
      await page.getByRole("button", { name: "More", exact: true }).click();
      await page.getByRole("dialog", { name: "More" }).getByRole("button", { name: "What's new" }).click();
      await expect(sheet(page)).toBeVisible();
    });
  }
}
