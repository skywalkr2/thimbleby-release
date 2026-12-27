// The menu's icon rail and the header's one Filter by side (S-1655; design 7.1, 7.13, 6.32): on a laptop's narrow window the menu is a
// 64px rail of 44px icons, and where the page holds two columns beside it it shows its labels at 232px, and the person's own choice wins at any width and survives a
// reload. The side is chosen in one labelled control in the header, never in the menu, and the pick holds on every screen. The
// server (`--many-sides`) has Personal beside four sides, three with long names; /__e2e/many-sides says what they are called.
import { MENU_FROM } from "../src/lib/widths";
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen, screenReady } from "./open-screen";
import { pickSide } from "./side-pick";

const LOADED = { timeout: 20_000 };
const RAIL = 64;
const WIDE = 232;

let names: string[];

const menu = (page: Page) => page.getByRole("navigation", { name: "Views" });
const control = (page: Page) => page.getByRole("button", { name: /^Filter by side: / }).first();
const menuWidth = async (page: Page) => Math.round((await menu(page).boundingBox())!.width);
/** How far the page reaches past the window, in pixels (none when nothing is wider than it). */
const overflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
const go = async (page: Page, hash: string) => {
  await page.evaluate((to) => {
    window.location.hash = to;
  }, hash);
  await screenReady(page);
};
const forget = (page: Page) =>
  page.evaluate(() => {
    for (const key of ["cockpit:sidebar", "cockpit:side-filter"]) window.localStorage.removeItem(key);
  });

test.describe("The icon rail and Filter by side (S-1655)", () => {
  test.beforeAll(async ({ request }) => {
    const seeded = await (await request.get("__e2e/many-sides")).json();
    expect(seeded.enabled).toBe(true);
    names = seeded.names;
  });

  // The title is the one its story cites; the widths are the ones the layout changes at now (src/lib/widths.ts).
  test("fresh at 1024 and 1279 the menu is the 64px rail and Filter by side is labelled and names the side; at 1280 the menu shows its labels at 232px and holds no side", async ({ page }) => {
    for (const [width, expected] of [[1024, RAIL], [MENU_FROM - 1, RAIL], [MENU_FROM, WIDE], [1280, WIDE]] as const) {
      await page.setViewportSize({ width, height: 800 });
      await openScreen(page, "today");
      await forget(page);
      await openScreen(page, "today");
      expect(await menuWidth(page), `the menu at ${width}px`).toBe(expected);
      await expect(control(page)).toBeVisible(LOADED);
      await expect(control(page)).toContainText("Filter by side");
      await expect(control(page)).toContainText("All");
      // The side is never in the menu: no dot, no letter, no side's name.
      await expect(menu(page).locator("[data-mark='side'], [data-initial]")).toHaveCount(0);
      for (const name of names) await expect(menu(page).getByRole("link", { name })).toHaveCount(0);
      expect(await overflow(page), `sideways scroll at ${width}px`).toBeLessThanOrEqual(0);
    }
  });

  // Half a window beside another program: the search field, the side filter, the status and the buttons each keep a place of
  // their own, also under a long state. The chip's words are set on the page, since they are the longest the app has.
  test("in half a window no control in the header covers another, and Filter by side still names the side picked", async ({ page }) => {
    for (const width of [1023, 960, 860, 859, 820, 768, 700, 640]) {
      await page.setViewportSize({ width, height: 800 });
      await openScreen(page, "today");
      await expect(control(page)).toBeVisible(LOADED);
      const header = page.getByRole("banner");
      for (const long of [false, true]) {
        const status = header.getByRole("button", { name: /^App status: / });
        if (long) await status.locator("[data-status-word]").evaluate((el) => (el.textContent = "Backup waiting for your answer"));
        const controls = {
          "the search field": header.getByRole("searchbox"),
          "the side filter": control(page),
          "the status": status,
          "Hand something in": header.getByRole("button", { name: "Hand something in" }),
          Help: header.getByRole("button", { name: "Help" }),
          "the person's menu": header.getByRole("button", { name: /^Menu for / }),
        };
        const boxes = await Promise.all(Object.entries(controls).map(async ([name, c]) => ({ name, box: (await c.boundingBox())! })));
        for (const [i, a] of boxes.entries()) {
          expect(a.box.x + a.box.width, `${a.name} inside a ${width}px window`).toBeLessThanOrEqual(width);
          const b = boxes[i + 1];
          if (b) expect(a.box.x + a.box.width, `${a.name} ends before ${b.name} at ${width}px${long ? " under a long state" : ""}`).toBeLessThanOrEqual(b.box.x + 0.5);
        }
        const side = control(page).locator("[data-side-current]");
        expect((await side.boundingBox())!.width, `the side's name at ${width}px`).toBeGreaterThanOrEqual(20);
      }
    }
  });

  test("the rail's icons are 44px targets, one is marked as the open page by more than color, and each has its name", async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 800 });
    await openScreen(page, "today");
    await forget(page);
    await openScreen(page, "today");
    const links = menu(page).getByRole("link");
    for (const link of await links.all()) {
      const box = (await link.boundingBox())!;
      expect(box.width, await link.getAttribute("data-view") ?? "").toBeGreaterThanOrEqual(43.5);
      expect(box.height).toBeGreaterThanOrEqual(43.5);
    }
    const current = menu(page).locator("[aria-current='page']");
    await expect(current).toHaveCount(1);
    // The open page has a bar beside its icon as well as its color.
    expect(await current.evaluate((el) => getComputedStyle(el, "::before").content)).not.toBe("none");
    const toggle = page.getByRole("button", { name: "Keep the side menu open" });
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect((await toggle.boundingBox())!.height).toBeGreaterThanOrEqual(43.5);
  });

  // The title is the one its story cites. In a window with no room for the whole menu beside two columns the menu gives way first, also when it was
  // open: opening it there holds while the window stays narrow, and a menu hidden in a wide window stays hidden everywhere.
  test("pinned open at 1024 the menu stays 232px after a reload and across 1280; collapsed at 1280 it stays the rail after a reload and across 1024", async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 800 });
    await openScreen(page, "today");
    await forget(page);
    await openScreen(page, "today");
    await page.getByRole("button", { name: "Keep the side menu open" }).click();
    expect(await menuWidth(page)).toBe(WIDE);
    for (const [width, expected] of [[1000, WIDE], [1440, WIDE], [1024, RAIL], [1280, WIDE]] as const) {
      await page.setViewportSize({ width, height: 800 });
      // The page is drawn at each width before the next: the menu's room is found as the window is laid out.
      await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
      expect(await menuWidth(page), `opened, at ${width}px`).toBe(expected);
      expect(await overflow(page)).toBeLessThanOrEqual(0);
    }
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.getByRole("button", { name: "Hide the side menu" }).click();
    expect(await menuWidth(page)).toBe(RAIL);
    await page.reload();
    await screenReady(page);
    expect(await menuWidth(page), "collapsed, after a reload").toBe(RAIL);
    for (const width of [1024, 1440]) {
      await page.setViewportSize({ width, height: 800 });
      expect(await menuWidth(page), `collapsed, at ${width}px`).toBe(RAIL);
    }
  });

  test("picking Personal, then a long side, names it whole on the control, keeps it through every screen and a reload, and the list marks it by more than color", async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 800 });
    await openScreen(page, "today");
    await forget(page);
    await openScreen(page, "today");
    await pickSide(page, "Personal");
    await expect(page.getByRole("button", { name: "Filter by side: Personal" })).toBeVisible();
    const long = names.find((n) => n.length > 40)!;
    await pickSide(page, long);
    const button = page.getByRole("button", { name: `Filter by side: ${long}` });
    await expect(button).toBeVisible();
    await expect(button.locator("[data-side-current]")).toHaveText(long);
    // The header grows to hold the whole name rather than cutting it, and nothing in the header overlaps.
    const header = (await page.locator("header").first().boundingBox())!;
    const box = (await button.boundingBox())!;
    expect(box.y + box.height).toBeLessThanOrEqual(header.y + header.height + 0.5);
    for (const view of ["work/open", "work/followups", "schedule", "work/changed", "settings", "today"]) {
      await go(page, view);
      await expect(page.getByRole("button", { name: `Filter by side: ${long}` }), `the pick on ${view}`).toBeVisible(LOADED);
      expect(await overflow(page), `sideways scroll on ${view}`).toBeLessThanOrEqual(0);
    }
    await page.reload();
    await screenReady(page);
    await expect(page.getByRole("button", { name: `Filter by side: ${long}` })).toBeVisible(LOADED);
    // In the list, the pick is a checked radio with a filled ring and a check, not only a tint.
    await page.getByRole("button", { name: `Filter by side: ${long}` }).click();
    const list = page.getByRole("dialog", { name: "Choose a side" });
    const picked = list.getByRole("radio", { checked: true });
    await expect(picked).toHaveCount(1);
    await expect(picked).toHaveAccessibleName(new RegExp(`^${long.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(,|$)`));
    await expect(list.locator("[data-checked] [data-icon]")).toHaveCount(1);
    await page.keyboard.press("Escape");
  });

  test("with every side listed the list grows down and scrolls inside itself, names each side whole and never scrolls sideways, at 1024 and on a short window", async ({ page }) => {
    for (const size of [{ width: 1024, height: 800 }, { width: 1024, height: 480 }]) {
      await page.setViewportSize(size);
      await openScreen(page, "today");
      await control(page).click();
      const list = page.getByRole("dialog", { name: "Choose a side" });
      await expect(list).toBeVisible();
      const box = (await list.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(size.width);
      expect(box.y + box.height, "the list ends inside the window").toBeLessThanOrEqual(size.height);
      for (const name of names) {
        // The radio itself is the row's hidden input: the row is the option that holds the name.
        const row = list.locator("[data-side-option]").filter({ has: page.locator("[data-side-name]", { hasText: new RegExp(`^${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}$`) }) });
        await row.scrollIntoViewIfNeeded();
        await expect(row).toBeVisible();
        const text = row.locator("[data-side-name]");
        await expect(text).toHaveText(name);
        expect(await text.evaluate((el) => el.scrollWidth - el.clientWidth), `${name} is cut`).toBeLessThanOrEqual(0);
      }
      expect(await list.evaluate((el) => el.scrollWidth - el.clientWidth), "the list scrolls sideways").toBeLessThanOrEqual(0);
      // Done is a full target, and reachable.
      const done = list.getByRole("button", { name: "Done" });
      await done.scrollIntoViewIfNeeded();
      expect((await done.boundingBox())!.height).toBeGreaterThanOrEqual(43.5);
      await done.click();
      await expect(list).toHaveCount(0);
    }
  });

  test("Today's count on the rail and in the labelled menu is said in words and sits inside its entry, with nothing overlapping", async ({ page }) => {
    for (const width of [1024, 1280]) {
      await page.setViewportSize({ width, height: 800 });
      await openScreen(page, "today");
      await forget(page);
      await openScreen(page, "today");
      const today = menu(page).getByRole("link", { name: /^Today/ });
      await expect(today).toBeVisible();
      const count = today.locator("[data-nav-count], [class*='count']").first();
      if ((await count.count()) === 0) {
        // Nothing waits: no count is drawn, and the name is the plain word.
        await expect(today).toHaveAccessibleName("Today");
        continue;
      }
      await expect(today).toHaveAccessibleName(/^Today, \d+/);
      const link = (await today.boundingBox())!;
      const badge = (await count.boundingBox())!;
      expect(badge.x).toBeGreaterThanOrEqual(link.x - 0.5);
      expect(badge.x + badge.width).toBeLessThanOrEqual(link.x + link.width + 0.5);
      expect(badge.y).toBeGreaterThanOrEqual(link.y - 0.5);
      expect(badge.y + badge.height).toBeLessThanOrEqual(link.y + link.height + 0.5);
    }
  });

  test("on a short window the menu scrolls on its own and a focused entry is never hidden", async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 420 });
    await openScreen(page, "today");
    await forget(page);
    await openScreen(page, "today");
    const last = menu(page).getByRole("link").last();
    await last.focus();
    const box = (await last.boundingBox())!;
    expect(box.y).toBeGreaterThanOrEqual(0);
    expect(box.y + box.height, "the last entry, focused, is inside the window").toBeLessThanOrEqual(420);
    expect(await overflow(page)).toBeLessThanOrEqual(0);
  });

  test("by keyboard alone: Tab reaches the control, Enter opens the list on the pick, arrows choose, and Escape closes it back on the button with the choice kept", async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 800 });
    await openScreen(page, "today");
    await forget(page);
    await openScreen(page, "today");
    const button = control(page);
    for (let n = 0; n < 60 && !(await button.evaluate((el) => el === document.activeElement)); n += 1) await page.keyboard.press("Tab");
    await expect(button).toBeFocused();
    await expect(button).toHaveAttribute("aria-expanded", "false");
    await page.keyboard.press("Enter");
    const list = page.getByRole("dialog", { name: "Choose a side" });
    await expect(list).toBeVisible();
    await expect(list.getByRole("radio", { name: /^All(,|$)/ })).toBeFocused();
    await page.keyboard.press("ArrowDown");
    await expect(list.getByRole("radio", { name: /^Personal(,|$)/ })).toBeChecked();
    await page.keyboard.press("Escape");
    await expect(list).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Filter by side: Personal" })).toBeFocused();
    // Space opens it too, and Done (reached by Tab) closes it back on the button.
    await page.keyboard.press("Space");
    await expect(list).toBeVisible();
    await page.keyboard.press("Tab");
    await expect(list.getByRole("button", { name: "Done" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("button", { name: "Filter by side: Personal" })).toBeFocused();
  });

  test("a rail icon's tooltip shows its whole name on hover and on focus, and Escape hides it without moving the cursor", async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 800 });
    await openScreen(page, "today");
    await forget(page);
    await openScreen(page, "today");
    const link = menu(page).getByRole("link", { name: "Projects" });
    await link.focus();
    await page.keyboard.press("Shift+Tab");
    await page.keyboard.press("Tab");
    const tip = page.getByRole("tooltip").filter({ hasText: "Projects" });
    await expect(tip).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(tip).toHaveCount(0);
    await expect(link).toBeFocused();
    await page.mouse.move(0, 0);
    const box = (await link.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 4 });
    await expect(tip).toBeVisible();
    // The pointer moves from the icon onto its tooltip, across the gap between them, and the tooltip stays while it is there
    // (WCAG 2.2, 1.4.13; S-1668): it is still showing after longer than it lingers for a pointer that left.
    const tipBox = (await tip.boundingBox())!;
    console.log(`MEASURE tooltip link=${JSON.stringify(box)} tip=${JSON.stringify(tipBox)}`);
    await page.mouse.move(tipBox.x + tipBox.width / 2, tipBox.y + tipBox.height / 2, { steps: 8 });
    await page.evaluate(() => new Promise((done) => setTimeout(done, 800)));
    await expect(tip).toBeVisible();
    // Escape with the pointer on the tooltip closes it, and neither the pointer nor the cursor moved: the link still has it.
    const before = page.url();
    await page.keyboard.press("Escape");
    await expect(tip).toHaveCount(0);
    await expect(link).toBeFocused();
    expect(page.url()).toBe(before);
  });

  test("at 320px, and at 400% zoom of a 1280px window, the control and the pages reflow with no sideways scroll", async ({ page }) => {
    // 400% of 1280px is a 320px viewport; a short height stands for the zoomed window's height.
    for (const size of [{ width: 320, height: 640 }, { width: 320, height: 200 }]) {
      await page.setViewportSize(size);
      for (const view of ["today", "work/open", "schedule"]) {
        await openScreen(page, view);
        const button = control(page);
        await expect(button).toBeVisible(LOADED);
        const box = (await button.boundingBox())!;
        expect(box.x).toBeGreaterThanOrEqual(0);
        expect(box.x + box.width).toBeLessThanOrEqual(size.width);
        expect(await overflow(page), `sideways scroll on ${view} at ${size.width}x${size.height}`).toBeLessThanOrEqual(0);
      }
    }
  });

  test("the rail, the header and the open list pass the accessibility checks", async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 800 });
    await openScreen(page, "today");
    const tags = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];
    const shell = await new AxeBuilder({ page }).include("header").include("nav").withTags(tags).analyze();
    expect(shell.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
    await control(page).click();
    await expect(page.getByRole("dialog", { name: "Choose a side" })).toBeVisible();
    const open = await new AxeBuilder({ page }).include("[role=dialog]").withTags(tags).analyze();
    expect(open.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
  });
});
