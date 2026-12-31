// A person with several sides whose names are long (design 6.32, 7.1; re-sweep X83; S-1655): the header's Filter by side and
// the icon rail hold at a phone, a tablet and a desktop width. The server (`--many-sides`) has Personal beside four sides, three
// with names long enough to cut; /__e2e/many-sides says what they are called. At every width nothing is wider than the window, the
// side picked is on the one line of the control, whole on hover when it is too long for it, the list names every side whole, and the menu holds no
// side at all: it is chosen in the header, and each side's page is reached from Projects.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";

const LOADED = { timeout: 20_000 };
const WIDTHS = [390, 768, 1024, 1280, 1440];

let names: string[];

const go = (page: Page, hash: string) =>
  page.evaluate((to) => {
    window.location.hash = to;
  }, hash);

/** The widest any element reaches past the window, in pixels (none when nothing is wider than it). */
const overflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test.describe("Long names of sides", () => {
  test.beforeAll(async ({ request }) => {
    const seeded = await (await request.get("__e2e/many-sides")).json();
    expect(seeded.enabled).toBe(true);
    names = seeded.names;
    expect(names.length).toBeGreaterThanOrEqual(4);
  });

  for (const width of WIDTHS) {
    test(`at ${width}px the side filter and the screens it sits on are never wider than the window`, async ({ page }) => {
      test.setTimeout(120_000);
      await page.setViewportSize({ width, height: 900 });
      await openScreen(page);
      for (const view of ["today", "schedule", "work/changed", "work/handled"]) {
        await go(page, view);
        // At every width the one control in the header (a strip above the page on a phone) chooses the side.
        await expect(page.getByRole("button", { name: /^Filter by side: / }).first()).toBeVisible(LOADED);
        expect(await overflow(page), `${view} at ${width}px scrolls sideways`).toBeLessThanOrEqual(0);
      }
    });
  }

  test("on a phone the side filter is one button that opens the list with every side by its full name, and choosing one keeps the window as it was", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await openScreen(page);
    await go(page, "today");
    const button = page.getByRole("button", { name: /^Filter by side: / });
    await expect(button).toHaveCount(1);
    await button.click();
    const list = page.getByRole("dialog", { name: "Choose a side" });
    await expect(list).toBeVisible();
    const labels = await list.locator("[data-side-option]:not([data-sub]) [data-side-name]").allTextContents();
    expect(labels.map((l) => l.trim())).toEqual(["All", "Personal", ...names]);
    await list.locator("[data-side-option]").filter({ has: page.getByRole("radio", { name: new RegExp(`^${names[0]}(,|$)`) }) }).click();
    await list.getByRole("button", { name: "Done" }).click();
    await expect(list).toHaveCount(0);
    await expect(page.getByRole("button", { name: `Filter by side: ${names[0]}` })).toBeVisible();
    expect(await overflow(page)).toBeLessThanOrEqual(0);
  });

  test("on a desktop a long side's name is one line on the control, whole on hover and in its list, and the control stays inside the window", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await openScreen(page);
    await go(page, "today");
    const long = names.find((n) => n.length > 40)!;
    const button = page.getByRole("button", { name: /^Filter by side: / });
    await expect(button).toBeVisible(LOADED);
    await button.click();
    const list = page.getByRole("dialog", { name: "Choose a side" });
    await list.locator("[data-side-option]").filter({ has: page.getByRole("radio", { name: new RegExp(`^${long}(,|$)`) }) }).click();
    await list.getByRole("button", { name: "Done" }).click();
    const box = (await button.boundingBox())!;
    expect(box.x + box.width, "the button ends inside the window").toBeLessThanOrEqual(1280);
    // The button is one line of name high; what doesn't fit ends in an ellipsis, with the whole name on hover.
    const shown = button.locator("[data-side-current]");
    await expect(shown).toHaveText(long);
    expect(await shown.evaluate((el) => getComputedStyle(el).textOverflow)).toBe("ellipsis");
    expect(await shown.evaluate((el) => el.clientHeight / parseFloat(getComputedStyle(el).lineHeight)), "lines of name").toBeLessThan(1.5);
    await expect(page.locator("header [data-side-control]")).toHaveAttribute("title", long);
    expect(await overflow(page)).toBeLessThanOrEqual(0);
  });

  test("the menu holds no side, on the rail or with labels: each side's page is reached from Projects", async ({ page }) => {
    for (const width of [1000, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await openScreen(page);
      await go(page, "today");
      const menu = page.getByRole("navigation", { name: "Views" });
      await expect(menu.getByRole("link", { name: "Projects" })).toBeVisible(LOADED);
      for (const name of ["Personal", ...names]) await expect(menu.getByRole("link", { name })).toHaveCount(0);
      await expect(menu.locator('[data-mark="side"], [data-initial]')).toHaveCount(0);
      expect(await menu.evaluate((el) => el.scrollWidth - el.clientWidth), "the menu scrolls sideways").toBeLessThanOrEqual(0);
      expect(await overflow(page)).toBeLessThanOrEqual(0);
    }
    await page.getByRole("navigation", { name: "Views" }).getByRole("link", { name: "Projects" }).click();
    const long = names.find((n) => n.length > 40)!;
    await expect(page.getByRole("main").getByRole("link", { name: long })).toBeVisible(LOADED);
  });
});
