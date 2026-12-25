// Settings, part three of batch 6b (S-1345, S-1349, S-1352): Your business is one list with one Add; an add-on's page is never
// an empty page; Quick links add on top, one line each, changed in place. It runs with the layout project's server.
import { expect } from "@playwright/test";
import { test } from "./test";
import { openScreen, PAGE_LOAD } from "./open-screen";
import { overflow, tooWide } from "./overflow";

const SIZES = [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
];

for (const size of SIZES) {
  test.describe(`at ${size.width}x${size.height}`, () => {
    test.beforeEach(async ({ page }) => {
      await page.setViewportSize(size);
    });

    test("Quick links: the add row is above the list, each link is one line, and a name is changed where it stands (S-1352)", async ({ page }) => {
      await openScreen(page, "settings/links");
      const main = page.locator("main#main");
      const label = `Plan ${size.width}`;
      const add = main.getByRole("button", { name: "Add this link" });
      await main.getByLabel("Name", { exact: true }).fill(label);
      await main.getByLabel("Address", { exact: true }).fill(`example.com/${size.width}`);
      // Name, address and the button share one line, above the list.
      const list = main.getByRole("list", { name: "Quick links" });
      const nameBox = (await main.getByLabel("Name", { exact: true }).boundingBox())!;
      const addBox = (await add.boundingBox())!;
      const listBox = (await list.boundingBox())!;
      expect(Math.abs(nameBox.y - addBox.y), "the name field and the button are on one row").toBeLessThan(60);
      expect(addBox.y + addBox.height).toBeLessThanOrEqual(listBox.y);
      await add.click();
      const row = list.getByRole("listitem").filter({ hasText: label });
      await expect(row).toBeVisible(PAGE_LOAD);
      // One line: the name and the address have the same top, and the row is a line high, not two.
      const nameTop = Math.round((await row.getByRole("button", { name: `Change ${label}` }).boundingBox())!.y);
      const addressTop = Math.round((await row.locator("span[title]").boundingBox())!.y);
      expect(Math.abs(nameTop - addressTop), "the name and the address are on one line").toBeLessThan(8);
      expect((await row.boundingBox())!.height).toBeLessThan(56);
      // Changed in place: the name opens as a box in the same row.
      await row.getByRole("button", { name: `Change ${label}` }).click();
      // The row holds boxes, not words, while it is open, so it is found by the list.
      const box = list.getByRole("textbox", { name: "Name" });
      await expect(box).toBeFocused();
      await box.fill(`${label} b`);
      await box.press("Enter");
      const renamed = list.getByRole("listitem").filter({ hasText: `${label} b` });
      // The list is read again after the save, so the new name shows once that read has answered.
      await expect(renamed).toBeVisible(PAGE_LOAD);
      expect(tooWide(await overflow(page))).toBeFalsy();
      // Tidy the shared workspace.
      await renamed.getByRole("button", { name: /^Remove / }).click();
      await expect(renamed).toHaveCount(0, PAGE_LOAD);
    });

    test("Your business: one Add, and one list with each row's own hours for Today (S-1345)", async ({ page }) => {
      await openScreen(page, "settings/business");
      const main = page.locator("main#main");
      await expect(main.getByRole("button", { name: "Add a job or business" })).toHaveCount(1);
      await expect(main.getByRole("button", { name: /^Add a (job|business)$/ })).toHaveCount(0);
      // One list holds every row, and no row stacks a list of its own beneath its name: the hours are in the row.
      const heights = await main.locator("[data-side-hours]").evaluateAll((els) => els.map((e) => (e.closest("li") as HTMLElement).getBoundingClientRect().height));
      expect(heights.length).toBeGreaterThan(0);
      for (const height of heights) expect(height, "a row is not a stack").toBeLessThan(120);
      await expect(main.getByRole("heading", { name: "When the assistant adds things to Today" })).toHaveCount(0);
      expect(tooWide(await overflow(page))).toBeFalsy();
    });

    test("Add-ons: no add-on's page is empty, and the add-on files are no menu entry of their own (S-1349)", async ({ page }) => {
      await openScreen(page, "settings/addons");
      const nav = page.getByRole("navigation", { name: "Settings sections" });
      await expect(nav.getByRole("link", { name: "Add-on files" })).toHaveCount(0);
      const hrefs = await nav.locator('a[href*="settings/addon/"]').evaluateAll((els) => els.map((e) => e.getAttribute("href") ?? ""));
      for (const href of hrefs) {
        await openScreen(page, href.slice(href.indexOf("#") + 1));
        await expect(page.locator("main#main").getByText("Nothing to set here")).toHaveCount(0);
      }
      // The catalogs, when there are any, are in a fold of their own.
      await openScreen(page, "settings/addons");
      for (const fold of await page.locator("main#main details[data-pack-catalog]").all()) await expect(fold).not.toHaveAttribute("open", /.*/);
      expect(tooWide(await overflow(page))).toBeFalsy();
    });
  });
}
