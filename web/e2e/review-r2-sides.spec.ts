// Batch R2, S-0362 (and S-1655): on a workspace with five sides (three with long names) the header's Filter by side opens under
// its button, and the narrow side menu (the icon rail) tells each icon apart by a name that shows on hover and on focus.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";

const LOADED = { timeout: 20_000 };

const open = async (page: Page, hash = "today") => {
  await page.goto(`?token=e2e-token#${hash}`);
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
};

test.describe("the side picker and the icon rail (S-0362)", () => {
  test("at 1440 Filter by side opens as a panel under its button, never a strip across the window's foot, and fits a phone's window", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page, "work/handled");
    const opener = page.getByRole("button", { name: /^Filter by side: / }).first();
    await expect(opener).toBeVisible(LOADED);
    await opener.click();
    const dialog = page.getByRole("dialog", { name: "Choose a side" });
    await expect(dialog).toBeVisible(LOADED);
    const box = (await dialog.boundingBox())!;
    const button = (await opener.boundingBox())!;
    expect(box.width).toBeLessThanOrEqual(520);
    // Under the button it opened from, and not resting on the window's bottom edge.
    expect(box.y).toBeGreaterThanOrEqual(button.y + button.height);
    expect(box.y + box.height).toBeLessThan(900 - 24);
    // Every side's whole name is there, to pick from.
    await expect(dialog.locator("[data-side-name]", { hasText: "Willowbrook Handmade Ceramics and Garden Supply Cooperative" })).toBeVisible();
    await page.keyboard.press("Escape");
    // On a phone the control is a strip above the page, and its list stays inside the window.
    await page.setViewportSize({ width: 390, height: 800 });
    await page.getByRole("button", { name: /^Filter by side: / }).first().click();
    const phone = (await page.getByRole("dialog", { name: "Choose a side" }).boundingBox())!;
    expect(phone.x).toBeGreaterThanOrEqual(0);
    expect(phone.x + phone.width).toBeLessThanOrEqual(390);
  });

  test("below 1024 each icon of the side menu shows its name when hovered or focused, and no side is in the menu", async ({ page }) => {
    await page.setViewportSize({ width: 1000, height: 900 });
    await open(page);
    const nav = page.getByRole("navigation", { name: "Views" });
    expect((await nav.boundingBox())!.width).toBeLessThan(80);
    const links = nav.getByRole("link");
    await expect(links.first()).toBeVisible(LOADED);
    const count = await links.count();
    expect(count).toBeGreaterThanOrEqual(8);
    const missing: string[] = [];
    for (let n = 0; n < count; n += 1) {
      const link = links.nth(n);
      // The name is the link's own label (hidden on the rail), and the tooltip shows it on hover and on focus.
      const name = ((await link.locator("[class*='label']").first().textContent()) ?? "").trim();
      if (!name) {
        missing.push(`a link has no label naming it`);
        continue;
      }
      await link.focus();
      await page.keyboard.press("Shift+Tab");
      await page.keyboard.press("Tab");
      if (!(await page.getByRole("tooltip").filter({ hasText: name }).count())) missing.push(`${name} shows no tooltip on focus`);
    }
    expect(missing).toEqual([]);
    // The sides are not in the menu: they are chosen in the header's Filter by side.
    await expect(nav.getByRole("link", { name: "Willowbrook Handmade Ceramics and Garden Supply Cooperative" })).toHaveCount(0);
  });

  test("hovering a menu link shows one name, the app's own tooltip, and the browser's title is not drawn as well", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page);
    const link = page.getByRole("navigation", { name: "Views" }).getByRole("link").nth(2);
    await expect(link).toBeVisible(LOADED);
    await expect(link.locator("xpath=..")).not.toHaveAttribute("title", /.+/);
    const box = (await link.boundingBox())!;
    await page.mouse.move(box.x + 2, box.y + box.height + 20);
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 6 });
    await expect(page.getByRole("tooltip")).toHaveCount(1);
  });
});
