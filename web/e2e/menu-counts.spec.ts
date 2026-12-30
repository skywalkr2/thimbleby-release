// The menu's counts are whole in a short window (design 7.1, 7.13): at 1024 by 768 the icon rail is taller than the window, so on Windows,
// and on a Mac with a mouse, a scroll bar takes 15 of its 64px. Every count, up to "999+", still shows all of its figure, off its icon,
// in the usual font and in a wider one, and nothing scrolls sideways. Project `long-names`.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";

// Playwright starts the browser with its scroll bars hidden, hand-drawn ones too: this file's browser shows them.
test.use({ launchOptions: { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined, ignoreDefaultArgs: ["--hide-scrollbars"] } });

const menu = (page: Page) => page.getByRole("navigation", { name: "Views" });
/** How far the page reaches past the window, in pixels (none when nothing is wider than it). */
const overflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

// The bars are drawn by hand at the size Windows gives them, so they take their room on every system.
const classicScrollBars = (page: Page) =>
  page.addInitScript(() => {
    const style = document.createElement("style");
    style.textContent = "*::-webkit-scrollbar { width: 15px; height: 15px; background: #ddd; } *::-webkit-scrollbar-thumb { background: #888; }";
    document.addEventListener("DOMContentLoaded", () => document.head.appendChild(style));
  });

// The most a count says is "999+" (src/lib/counts.ts).
for (const text of ["11", "100", "999+"]) {
  test(`in a short window with scroll bars that take room, a count of ${text} on the rail is whole, in the usual font and in a wider one`, async ({ page }) => {
    const total = text.endsWith("+") ? Number(text.slice(0, -1)) + 1 : Number(text);
    await classicScrollBars(page);
    const waiting = { total, sides: [] };
    await page.route("**/api/waiting*", (route) => route.fulfill({ json: { changed: waiting, handled: { total: 0, sides: [] }, followups: waiting, open: waiting, people: waiting } }));
    // The menu of a person with stages and two add-ons, which is taller than this window.
    const panel = { tab: "work", kind: "demo/order", view: "table", columns: ["title"], primary_action: null, row_actions: [] };
    await page.route("**/api/panels", (route) => route.fulfill({ json: [{ ...panel, name: "demo/orders", title: "Orders" }, { ...panel, name: "demo/visits", title: "Visits" }] }));
    await page.setViewportSize({ width: 1024, height: 768 });
    await openScreen(page, "schedule");
    await expect(menu(page).getByRole("link", { name: "Visits" })).toHaveCount(1);
    const counted = menu(page).locator("a[data-view='work/followups'], a[data-view='work/open']");
    await expect(counted.locator("[data-nav-count]")).toHaveCount(2);
    // What was done for the person and who was added wait for nothing: their entries have no number (S-3150).
    await expect(menu(page).locator("a[data-view='work/changed'] [data-nav-count], a[data-view='records/people'] [data-nav-count]")).toHaveCount(0);
    for (const spacing of ["", "0.08em"]) {
      await menu(page).evaluate((nav, s) => nav.querySelectorAll<HTMLElement>("*").forEach((e) => (e.style.letterSpacing = s)), spacing);
      const found = await menu(page).evaluate((nav) => {
        const box = nav.getBoundingClientRect();
        const round = (n: number) => Math.round(n * 10) / 10;
        // What can be seen of the menu: inside its border and beside its scroll bar.
        const seen = { left: round(box.left + nav.clientLeft), right: round(box.left + nav.clientLeft + nav.clientWidth) };
        const counts = [...nav.querySelectorAll<HTMLElement>("[data-nav-count]")].map((el) => {
          const at = el.getBoundingClientRect();
          const icon = el.parentElement!.querySelector("svg")!.getBoundingClientRect();
          const over = at.left < icon.right && at.right > icon.left && at.top < icon.bottom && at.bottom > icon.top;
          return { text: el.textContent, left: round(at.left), right: round(at.right), top: round(at.top), cut: el.scrollWidth > el.clientWidth, iconLeft: round(icon.left), iconRight: round(icon.right), iconTop: round(icon.top), over };
        });
        return { menu: round(box.width), bar: Math.round(box.width) - nav.clientLeft - nav.clientWidth, scrolls: nav.scrollHeight > nav.clientHeight, sideways: nav.scrollWidth - nav.clientWidth, seen, counts };
      });
      console.log(`MEASURE rail counts ${text}${spacing ? ", wider font" : ""}: ${JSON.stringify(found)}`);
      // The state the fault needs: the menu is taller than the window, so its scroll bar shows and takes its room.
      expect(found.scrolls && found.bar >= 15, JSON.stringify(found)).toBe(true);
      for (const count of found.counts) {
        expect(count.left, JSON.stringify(count)).toBeGreaterThanOrEqual(found.seen.left);
        expect(count.right, JSON.stringify(count)).toBeLessThanOrEqual(found.seen.right);
        expect(count.cut || count.over, JSON.stringify(count)).toBe(false);
      }
      expect(found.sideways, "the menu is wider than itself").toBeLessThanOrEqual(0);
      expect(await overflow(page), "the page scrolls sideways").toBeLessThanOrEqual(0);
    }
  });
}
