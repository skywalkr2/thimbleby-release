// What every screen shows fits (S-1686) and a record page keeps its ask box in one piece (S-1688), measured in the browser: the side
// menu's long entry is read whole at 1440, the search box's "/" keycap never sits on its words at 1024, the menu's counts on the icon
// rail sit beside their icons, and on a to-do's and a project's page the box's hint, cost line and file button come together, with
// Activity after them. Project `layout`.
import { expect, type Locator, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen, PAGE_LOAD } from "./open-screen";

const AUTH = { Authorization: "Bearer e2e-token" };

type Box = { x: number; y: number; width: number; height: number };
const box = async (locator: Locator): Promise<Box> => {
  const found = await locator.boundingBox();
  expect(found, "the element is drawn").not.toBeNull();
  return found!;
};
const overlap = (a: Box, b: Box) => Math.max(0, Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y));

test("at 1440 the side menu's entry What … has learned is shown whole, wrapped if it must be, never cut (S-1686)", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "today");
  const nav = page.getByRole("navigation", { name: /./ }).filter({ has: page.getByRole("link", { name: /has learned/ }) }).first();
  const entry = nav.getByRole("link", { name: /has learned/ });
  await expect(entry).toBeVisible(PAGE_LOAD);
  const label = entry.locator("span").filter({ hasText: /has learned/ }).last();
  const sizes = await label.evaluate((el) => ({ scroll: el.scrollWidth, client: el.clientWidth, text: el.textContent ?? "", overflow: getComputedStyle(el).textOverflow }));
  console.log(`label ${JSON.stringify(sizes)}`);
  // The whole words are there and nothing is hidden past the label's edge, and the entry stays inside the menu.
  expect(sizes.text).toMatch(/^What .+ has learned$/);
  expect(sizes.scroll).toBeLessThanOrEqual(sizes.client + 1);
  expect(sizes.overflow).not.toBe("ellipsis");
  const [entryBox, navBox] = [await box(entry), await box(nav)];
  console.log(`entry ${JSON.stringify(entryBox)} nav ${JSON.stringify(navBox)}`);
  expect(entryBox.x + entryBox.width).toBeLessThanOrEqual(navBox.x + navBox.width + 1);
});

test("at 1024 the search box's / keycap stands clear of its words, and the menu's counts sit beside their icons, not on them (S-1686)", async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 900 });
  await openScreen(page, "today");
  const search = page.locator("header [data-search]").first();
  const keycap = search.locator("[data-key-hint]");
  await expect(keycap).toBeVisible(PAGE_LOAD);
  // Where the words in the box can reach: the input's right edge less its right padding and border.
  const words = await search.locator("input").evaluate((el) => {
    const style = getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return { right: rect.right - parseFloat(style.paddingRight) - parseFloat(style.borderRightWidth), width: rect.width };
  });
  const cap = await box(keycap);
  console.log(`search words end ${words.right} of ${words.width}, keycap starts ${cap.x}`);
  expect(words.right).toBeLessThanOrEqual(cap.x);

  const counted = page.getByRole("navigation").locator("a:has(svg)").filter({ has: page.locator("[class*=count]") });
  await expect(counted.first()).toBeVisible(PAGE_LOAD);
  const n = await counted.count();
  expect(n).toBeGreaterThan(0);
  for (let i = 0; i < n; i++) {
    const link = counted.nth(i);
    const [icon, count] = [await box(link.locator("svg").first()), await box(link.locator("[class*=count]").first())];
    console.log(`rail entry ${i}: icon ${JSON.stringify(icon)} count ${JSON.stringify(count)}`);
    expect(overlap(icon, count), `entry ${i}: the count sits on its icon`).toBe(0);
  }
});

/** On a record page: the ask box holds its hint, its cost line and its file button together, and Activity, when the page has one, comes
 * after the whole box with nothing of the box after it. */
async function askBoxWhole(page: Page, what: string): Promise<void> {
  const conversation = page.locator("main [data-conversation]").first();
  await expect(conversation, what).toBeVisible(PAGE_LOAD);
  const cost = conversation.locator("[data-disclosure-line]");
  await expect(cost, what).toBeVisible(PAGE_LOAD);
  const files = conversation.getByRole("button", { name: "Add a file or picture" });
  await expect(files, what).toBeVisible();
  const field = conversation.locator("textarea").first();
  const hint = conversation.locator(`[id="${await field.getAttribute("aria-describedby")}"]`);
  await expect(hint, what).toBeVisible();
  const [hintBox, costBox, filesBox] = [await box(hint), await box(cost), await box(files)];
  const activity = page.locator("main").getByRole("heading", { name: "Activity", exact: true });
  const shown = await activity.count();
  console.log(`${what}: hint ${JSON.stringify(hintBox)} cost ${JSON.stringify(costBox)} files ${JSON.stringify(filesBox)} activity headings ${shown}`);
  // The hint, then the cost line, then the file button, in one box.
  expect(costBox.y).toBeGreaterThanOrEqual(hintBox.y + hintBox.height);
  expect(filesBox.y).toBeGreaterThanOrEqual(costBox.y + costBox.height);
  await expect(conversation.getByRole("heading", { name: "Activity", exact: true }), what).toHaveCount(0);
  if (shown > 0) {
    const heading = await box(activity.first());
    console.log(`${what}: Activity heading ${JSON.stringify(heading)}`);
    expect(heading.y, `${what}: Activity comes after the whole ask box`).toBeGreaterThanOrEqual(filesBox.y + filesBox.height);
  }
}

test("a to-do's page and a project's page keep the ask box in one piece, with Activity after it (S-1688)", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const open = (await (await page.request.get("api/open-items", { headers: AUTH })).json()) as { actions: Array<{ id: string }> };
  expect(open.actions.length).toBeGreaterThan(0);
  await openScreen(page, `records/action/${open.actions[0].id}`);
  await expect(page.locator("main").getByRole("heading", { name: "Activity", exact: true }).first()).toBeVisible(PAGE_LOAD);
  await askBoxWhole(page, "to-do");
  const projects = (await (await page.request.get("api/projects", { headers: AUTH })).json()) as Array<{ id: string }>;
  expect(projects.length).toBeGreaterThan(0);
  await openScreen(page, `records/project/${encodeURIComponent(projects[0].id)}`);
  await askBoxWhole(page, "project");
});
