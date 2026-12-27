// The way back from every kind of page a button on another page opens, and the app's own Back and Forward keys (S-2830). Runs in WebKit and
// in Chromium against the walk's made-up workspace.
import { expect, type Page } from "@playwright/test";
import { openScreen, screenReady } from "./open-screen";
import { test } from "./test";
import { seeded } from "./walk-faults";

const title = (page: Page) => page.locator("main h1").first();
const way = (page: Page) => page.locator("main [data-back-link]").first();
const at = (page: Page) => page.evaluate(() => location.hash);

/** Presses a link or button on the page, and waits for the page it opens. */
async function through(page: Page, press: () => Promise<void>): Promise<void> {
  const from = await at(page);
  await press();
  await expect.poll(() => at(page)).not.toBe(from);
  await screenReady(page);
}

test("a list, a record and a page of settings opened from another page each lead back to it by name, at the same place (S-2830)", async ({ page, baseURL }) => {
  test.setTimeout(180_000); // a dozen pages, each opened and left again
  await page.setViewportSize({ width: 1280, height: 860 });
  const made = await seeded(page, baseURL);
  const found: string[] = [];
  // Every kind of page, opened by a link another page holds: a list of each kind, the schedule, what the assistant did, settings.
  await openScreen(page, `records/project/${made.side}`);
  const name = (await title(page).textContent())!.trim();
  const record = await way(page).count() ? await way(page).boundingBox() : null;
  for (const view of ["records/projects", "records/people", "records/files", "records/notes", "records/knowledge", "work/open", "work/followups", "work/changed", "work/stages", "schedule", "settings", "guide", "quality"]) {
    await openScreen(page, `records/project/${made.side}`);
    await expect(title(page)).toHaveText(name);
    // The link stands in the page's own content, as the button that opens the list does.
    await through(page, () =>
      page.evaluate((to) => {
        const link = document.createElement("a");
        link.href = `#${to}`;
        document.querySelector("main")!.append(link);
        link.click();
      }, view),
    );
    if ((await way(page).count()) !== 1) { found.push(`${view}: no way back`); continue; }
    if ((await way(page).textContent())!.trim() !== name) found.push(`${view}: the way back says "${await way(page).textContent()}"`);
    const box = (await way(page).boundingBox())!;
    if (record && Math.abs(box.x - record.x) > 1) found.push(`${view}: the way back is at ${box.x}, a record's at ${record.x}`);
    await through(page, () => way(page).click());
    if ((await title(page).textContent())!.trim() !== name) found.push(`${view}: the way back led to "${await title(page).textContent()}"`);
  }
  expect(found).toEqual([]);
});

test("the button on a side's page opens the projects, whose way back returns to that place on it; the menu's page has none (S-2830)", async ({ page, baseURL }) => {
  await page.setViewportSize({ width: 1280, height: 600 });
  const made = await seeded(page, baseURL);
  await openScreen(page, "records/projects");
  await expect(way(page)).toHaveCount(0);
  const side = page.locator(`main a[href$="records/project/${made.side}"]`).first();
  const name = (await side.textContent())!.trim();
  await through(page, () => side.click());
  await expect(way(page)).toHaveText(/Projects/);
  const every = page.getByRole("link", { name: /See every project/i }).or(page.getByRole("button", { name: /See every project/i })).first();
  await every.scrollIntoViewIfNeeded();
  const scrolled = await page.evaluate(() => window.scrollY);
  await through(page, () => every.click());
  await expect(title(page)).toHaveText("Projects");
  await expect(way(page)).toHaveText(name);
  await through(page, () => way(page).click());
  await expect(title(page)).toHaveText(name);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(scrolled);
  // From the menu nothing is behind the page.
  await through(page, () => page.locator('nav [data-view="records/projects"]').click());
  await expect(way(page)).toHaveCount(0);
});

test("a way back returns with the side that was picked still picked (S-2830)", async ({ page, baseURL }) => {
  await page.setViewportSize({ width: 1280, height: 860 });
  const made = await seeded(page, baseURL);
  await openScreen(page, "records/projects");
  await page.evaluate((side) => window.localStorage.setItem("picked-for-test", side), made.side);
  await page.getByRole("banner").getByRole("button", { name: /Filter by side/ }).click();
  await page.getByRole("dialog").or(page.getByRole("listbox")).getByText(/Harborview/).first().click();
  await page.keyboard.press("Escape");
  const picked = await page.getByRole("banner").getByRole("button", { name: /Filter by side/ }).textContent();
  expect(picked).toContain("Harborview");
  await through(page, () => page.locator(`main a[href$="records/project/${made.bare}"]`).first().click());
  await through(page, () => way(page).click());
  expect(await page.getByRole("banner").getByRole("button", { name: /Filter by side/ }).textContent()).toBe(picked);
});

for (const [machine, platform, back, forward] of [["a Mac", "MacIntel", "Meta+BracketLeft", "Meta+BracketRight"], ["Windows", "Win32", "Alt+ArrowLeft", "Alt+ArrowRight"]] as const)
  test(`in the app's window ${back} and ${forward} go back and forward on every page on ${machine}, and never while typing (S-2830)`, async ({ page }) => {
    await page.addInitScript((is) => {
      Object.defineProperty(navigator, "platform", { get: () => is });
      (window as unknown as { pywebview: unknown }).pywebview = { api: { open_external: () => Promise.resolve(true) } };
    }, platform);
    await page.setViewportSize({ width: 1280, height: 860 });
    const pages = ["records/projects", "schedule", "work/open", "work/followups", "records/people", "settings", "guide"];
    await openScreen(page, "today");
    // The page the visit began on is the last one: the window never leaves the app.
    await page.keyboard.press(back);
    expect(await at(page)).toBe("#today");
    for (const view of pages) {
      await page.evaluate((to) => void (location.hash = to), view);
      await screenReady(page);
    }
    const seen: string[] = [];
    for (let n = 0; n < pages.length; n++) {
      const here = await at(page);
      await page.keyboard.press(back);
      await expect.poll(() => at(page), `back from ${here}`).not.toBe(here);
      await screenReady(page);
      seen.push(await at(page));
    }
    expect(seen.at(-1)).toBe("#today");
    await page.keyboard.press(forward);
    await expect.poll(() => at(page)).toContain("records/projects");
    await screenReady(page);
    // The words typed in a field are never lost to the key.
    const field = page.locator("[data-search-field]").first();
    await field.fill("some words");
    await page.keyboard.press(back);
    await page.waitForFunction(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(true)))));
    expect(await at(page)).toContain("records/projects");
    await expect(field).toHaveValue("some words");
  });
