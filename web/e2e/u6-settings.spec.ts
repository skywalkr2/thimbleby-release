// Settings, part one of batch 6b (S-1344, S-1350, S-1353): Backups leads with its answer and one Restore block, with the key and the
// synced folder closed; Advanced ends on a small Delete and shows no folder path; Appearance's choices are buttons side by side.
// It runs with the layout project's server.
import { expect } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";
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

    test("Backups: the answer and its two buttons are the first things, Restore is one block above the fold, the synced folder is closed and optional, and the key is open while copies aren't locked (S-1344)", async ({ page }) => {
      await openScreen(page, "settings/backups");
      const main = page.locator("main#main");
      const where = main.getByRole("region", { name: "Your backups" });
      await expect(where.getByRole("button", { name: "Back up now" })).toBeVisible();
      await expect(where.getByRole("button", { name: "Choose a folder" })).toBeVisible();
      // No path to type: the folder is picked.
      await expect(where.getByRole("textbox")).toHaveCount(0);
      // One Restore block, with the explanation, the copies and the button in it.
      const restore = where.getByRole("heading", { name: "Restore", exact: true });
      await expect(restore).toHaveCount(1);
      await expect(main.getByText("Restore from a backup", { exact: true })).toHaveCount(0);
      await expect(main.getByText("Copies you can restore from", { exact: true })).toHaveCount(0);
      const box = (await restore.boundingBox())!;
      const folds = main.locator("details[data-optional]");
      await expect(folds).toHaveCount(2);
      // The copies here go to a folder with no key, which Today asks about, so the key's section is open and not called optional (S-1120).
      const key = main.locator('details[data-optional="backup-key"]');
      await expect(key).toHaveAttribute("open", /.*/);
      await expect(key.locator("summary")).toHaveText("Backup key");
      await expect(main.locator('details[data-optional="synced-folder"]')).not.toHaveAttribute("open", /.*/);
      await expect(main.getByText("Synced folder (optional)")).toBeVisible();
      // The Restore block starts in the first window, so the answer and what to do about it need no scroll.
      expect(box.y + box.height).toBeLessThanOrEqual(size.height);
      expect(tooWide(await overflow(page))).toBeFalsy();
    });

    test("Advanced: Delete everything is the last control, small and not full width, and no folder path is shown (S-1350)", async ({ page }) => {
      await openScreen(page, "settings/advanced");
      const main = page.locator("main#main");
      const del = main.getByRole("button", { name: "Delete everything…" });
      await expect(del).toBeVisible();
      const b = (await del.boundingBox())!;
      expect(b.width).toBeLessThan(300);
      expect(b.height).toBeLessThanOrEqual(40);
      // Nothing that can be pressed sits below it on the page itself (the list of sections beside it has its own end).
      const lower = await main.getByRole("button").evaluateAll((els, top) => els.filter((e) => !e.closest(".settings-side") && e.getBoundingClientRect().top > (top as number) + 1).length, b.y);
      expect(lower).toBe(0);
      await expect(main).toContainText("This removes all your records, settings and backups for good.");
      await expect(main).not.toContainText("Removing an item keeps its history");
      await expect(main).not.toContainText(/\/(home|Users|\.local)\/\S+\/logs/);
      expect(tooWide(await overflow(page))).toBeFalsy();
    });

    test("Appearance: theme, row height and clock are buttons side by side, and the time list step is not among them (S-1353)", async ({ page }) => {
      await openScreen(page, "settings/appearance");
      const main = page.locator("main#main");
      await expect(main.getByRole("combobox")).toHaveCount(0);
      for (const [name, options] of [
        ["Theme", ["Match the computer", "Light", "Dark"]],
        ["Row height", ["Roomy", "Compact"]],
        ["Clock", ["Automatic", "12-hour (9:30 AM)", "24-hour (09:30)"]],
      ] as Array<[string, string[]]>) {
        const group = main.getByRole("radiogroup", { name });
        await expect(group).toBeVisible();
        const radios = group.getByRole("radio");
        await expect(radios).toHaveCount(options.length);
        const tops = await radios.evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().top)));
        expect(new Set(tops).size, `${name} sits on one line`).toBe(1);
        expect(await radios.allTextContents()).toEqual(options);
      }
      // Choosing one is one press, and it takes effect.
      await main.getByRole("radiogroup", { name: "Theme" }).getByRole("radio", { name: "Dark" }).click();
      await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
      await main.getByRole("radiogroup", { name: "Theme" }).getByRole("radio", { name: "Match the computer" }).click();
      // The time list's step is rarely changed: behind More settings, not a row of the page.
      await expect(main.locator("details.more-settings").getByText("Time lists step by")).toHaveCount(1);
      await expect(main.locator("details.more-settings")).not.toHaveAttribute("open", /.*/);
      expect(tooWide(await overflow(page))).toBeFalsy();
    });
  });
}
