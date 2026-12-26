// A long page that gets short while a menu is open over it: the page stays in the window, with the menu beside its button. The page
// under an open menu is hidden from a screen reader, so it is found by its tags here.
import { expect, type Locator, type Page } from "@playwright/test";

/** Makes the page long, scrolls down it, opens the menu of `button` and takes the length away, as a filter on a long list does. */
export async function shortenUnderMenu(page: Page, button: Locator, menu: Locator) {
  await page.evaluate(() => {
    const long = document.createElement("div");
    long.id = "e2e-long";
    long.style.height = "6000px";
    document.querySelector("main")!.append(long);
    window.scrollTo(0, 3000);
  });
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(3000);
  await button.click();
  await expect(menu).toBeVisible();
  await page.evaluate(() => document.getElementById("e2e-long")!.remove());
}

/** The header is at the top of the window, and the menu is in the window under its button. */
export async function expectPageAndMenuInView(page: Page, button: Locator, menu: Locator) {
  await expect.poll(async () => Math.round((await page.locator("header").first().boundingBox())!.y), { message: "the header is at the window's top" }).toBe(0);
  await expect(page.locator("main h1").first()).toBeVisible();
  await expect
    .poll(async () => {
      const at = (await button.boundingBox())!;
      return Math.round((await menu.boundingBox())!.y - (at.y + at.height));
    }, { message: "the menu is just under its button" })
    .toBeLessThan(60);
  const top = (await menu.boundingBox())!.y;
  expect(top).toBeGreaterThan(0);
  expect(top).toBeLessThan(page.viewportSize()!.height);
}
