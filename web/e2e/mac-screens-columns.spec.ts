// The one rule for two columns (S-2824): Today and every list with a pane stand beside their second column wherever their own area has room
// for both, the side menu gives way first, and each width gives the same layout in both engines, with a scroll bar that takes room and
// without one. Runs in WebKit and in Chromium against the walk's made-up workspace.
import { expect, type Page } from "@playwright/test";
import { openScreen } from "./open-screen";
import { test } from "./test";
import { showBars } from "./walk-faults";

const LIST = 520;
const COLUMN = 320;
const BOTH = LIST + 24 + COLUMN;
const WIDTHS = [1680, 1512, 1440, 1290, 1280, 1200, 1160, 1140, 1040, 1010, 980, 960, 860, 780, 700, 560, 390];

const settled = (page: Page) => page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(() => done())))));

/** The page as it is drawn: its width, its menu, and whether anything is wider than it. */
const frame = (page: Page) =>
  page.evaluate(() => ({
    client: document.documentElement.clientWidth,
    over: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    menu: document.querySelector("[data-nav]")?.getAttribute("data-nav") ?? null,
    side: !!document.querySelector("nav[aria-label] [data-sidebar-toggle]"),
  }));

for (const bar of [0, 16]) {
  const room = bar ? "a scroll bar that takes room" : "a scroll bar that takes none";
  test(`Today has two columns wherever it has room for both, and the menu turns to icons first, with ${room} (S-2824)`, async ({ page }) => {
    await showBars(page, bar);
    // The person had the menu open: it gives way all the same.
    await page.addInitScript(() => window.localStorage.setItem("cockpit:sidebar", "expanded"));
    await page.setViewportSize({ width: 1680, height: 860 });
    await openScreen(page, "today");
    await expect(page.locator("[data-columns] [data-row]").first()).toBeVisible();
    const found: string[] = [];
    let last = { menu: "", columns: 0 };
    for (const width of [...WIDTHS, ...[...WIDTHS].reverse()]) {
      await page.setViewportSize({ width, height: 860 });
      await settled(page);
      const now = await frame(page);
      const today = await page.evaluate(() => {
        const box = (s: string) => document.querySelector(s)?.getBoundingClientRect();
        const area = document.querySelector<HTMLElement>("[data-columns]")!;
        const middle = box("[data-today-center]")!;
        const rail = box("[data-today-rail]")!;
        return { area: area.clientWidth, said: Number(area.dataset.columns), beside: rail.left >= middle.right && rail.top < middle.bottom, middle: middle.width, rail: rail.width };
      });
      const where = `${width}px (page ${now.client}px, Today ${today.area}px)`;
      if (now.over > 0) found.push(`${where}: ${now.over}px wider than the page`);
      const phone = !now.side;
      const two = !phone && today.area >= BOTH;
      if (today.beside !== two) found.push(`${where}: the columns are ${today.beside ? "" : "not "}side by side`);
      if (today.said !== (two ? 2 : 1)) found.push(`${where}: ${today.said} columns said`);
      if (two && (today.middle < LIST || today.rail < COLUMN)) found.push(`${where}: columns of ${today.middle} and ${today.rail}px`);
      // One column is only for a page with no room for two beside the menu's icons: the menu never keeps its words at the cost of a column.
      if (!phone && !two && now.menu === "full") found.push(`${where}: one column beside an open menu`);
      if (!phone && now.menu === "rail" && now.client >= 232 + 48 + BOTH) found.push(`${where}: icons where the menu has room for its words`);
      last = { menu: now.menu ?? "", columns: today.said };
    }
    expect(found).toEqual([]);
    expect(last.menu, "the menu opened again by itself").toBe("full");
    // The window's first size: two columns, with and without a bar that takes room.
    await page.setViewportSize({ width: 1280, height: 860 });
    await expect(page.locator('[data-columns="2"]')).toBeVisible();
    // In a narrow window the toggle still opens the menu there.
    await page.setViewportSize({ width: 1040, height: 860 });
    await expect(page.locator('[data-nav="rail"]')).toBeVisible();
    await page.locator("[data-sidebar-toggle]").click();
    await expect(page.locator('[data-nav="full"]')).toBeVisible();
    expect((await frame(page)).over).toBeLessThanOrEqual(0);
  });

  test(`a list keeps its room beside its pane wherever Today would have two columns, with ${room} (S-2824)`, async ({ page }) => {
    test.setTimeout(180_000);
    await showBars(page, bar);
    await page.setViewportSize({ width: 1440, height: 860 });
    const found: string[] = [];
    for (const view of ["records/projects", "work/open", "work/followups", "work/changed", "records/files", "records/people"]) {
      await page.setViewportSize({ width: 1440, height: 860 });
      await openScreen(page, view);
      const rows = page.locator("main [data-split] [data-row]");
      await expect(rows.first(), view).toBeVisible();
      if ((await page.locator("[data-detail-pane]").count()) === 0) {
        const preview = page.locator("main [data-split] [data-preview]").first();
        if (await preview.count()) await preview.click();
        else await rows.first().click({ position: { x: 6, y: 6 } });
      }
      await expect(page.locator("[data-detail-pane]"), view).toBeVisible();
      for (const width of [1440, 1290, 1280, 1200, 1140, 1040, 1010]) {
        await page.setViewportSize({ width, height: 860 });
        await settled(page);
        const now = await frame(page);
        const split = await page.evaluate(() => {
          const area = document.querySelector<HTMLElement>("main [data-split]")!;
          const list = area.querySelector<HTMLElement>(":scope > [data-region]")!.getBoundingClientRect();
          const pane = document.querySelector("[data-detail-pane]")?.getBoundingClientRect();
          return { area: area.clientWidth, list: list.width, right: list.right, pane: pane?.width ?? 0, left: pane?.left ?? -1 };
        });
        const where = `${view} at ${width}px (${split.area}px)`;
        if (now.over > 0) found.push(`${where}: ${now.over}px wider than the page`);
        if (split.area >= BOTH && (split.left < split.right || split.list < LIST || split.pane < COLUMN)) found.push(`${where}: a list of ${split.list}px and a pane of ${split.pane}px from ${split.left}, the list ending at ${split.right}`);
        if (split.area < BOTH) found.push(`${where}: no room for both`);
      }
    }
    expect(found).toEqual([]);
  });
}
