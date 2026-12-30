// Today's columns (design 7.7; S-2745): from the width that holds both the list, and under it the schedule and Came in side by side, with the briefing
// first in the right column, so the evening wrap-up is on the first screen; under it one column in the same order. A line the
// person opens takes the right column and nothing in the middle moves, and no part is pushed down while the page loads. The page's
// answers are served by the test (`today-columns.ts`), and the same places are checked in WebKit (`layout-copy-webkit.spec.ts`).
import { expect } from "@playwright/test";
import { openScreen } from "./open-screen";
import { test } from "./test";
import { MENU_FROM, PANE_FROM } from "../src/lib/widths";
import { places, serveEvening, wrongColumns } from "./today-columns";

const shot = (name: string) => (process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/${name}.png` : null);

// The title is the one its story cites; the widths are the ones the layout changes at now (src/lib/widths.ts).
test("where two columns fit the schedule and Came in stand side by side under the list with the wrap-up first on the right, and below it they are one column, with no sideways scroll at any width", async ({ page, baseURL }) => {
  await serveEvening(page, baseURL);
  await openScreen(page, "today");
  for (const width of [320, 390, 768, PANE_FROM - 1, PANE_FROM, 1024, MENU_FROM - 1, MENU_FROM, 1280, 1440, 1679, 1680, 1920]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(async () => {
      const p = await places(page);
      expect(p.width).toBe(width);
      expect(wrongColumns(p)).toEqual([]);
    }).toPass({ timeout: 10_000 });
    const path = shot(`columns-${width}`);
    if (path) await page.screenshot({ path, fullPage: true });
  }
});

test("with one line in the list and four messages in, the whole evening wrap-up is inside a window 900px high where two columns fit", async ({ page, baseURL }) => {
  await serveEvening(page, baseURL);
  await openScreen(page, "today");
  for (const width of [1280, 1440, 1680]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(page.locator("[data-today-rail] [data-brief]")).toBeVisible();
    const p = await places(page);
    expect(p.brief!.bottom, `${width}px`).toBeLessThanOrEqual(900);
  }
});

test("a line opened where two columns fit takes the right column, and the list, the schedule and Came in hold still", async ({ page, baseURL }) => {
  await serveEvening(page, baseURL);
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "today");
  await expect(page.locator("[data-setup-card]")).toBeVisible();
  const before = await places(page);
  const line = page.locator('[data-queue-line="decision"]');
  await line.getByRole("button", { name: "Answer", exact: true }).click();
  await expect(page.locator("[data-today-rail] [data-queue-inspector]")).toBeVisible();
  const open = await places(page);
  expect([open.list, open.schedule, open.cameIn]).toEqual([before.list, before.schedule, before.cameIn]);
  expect(open.brief).toBeNull();
  const path = shot("columns-1440-open");
  if (path) await page.screenshot({ path });
  await page.keyboard.press("Escape");
  await expect(page.locator("[data-today-rail] [data-brief]")).toBeVisible();
  expect(await places(page)).toEqual(before);
});

test("a review, which is wider, leaves the schedule and Came in readable, one over the other where two don't fit", async ({ page, baseURL }) => {
  await serveEvening(page, baseURL);
  await openScreen(page, "today");
  for (const width of [1280, 1440, 1680]) {
    await page.setViewportSize({ width, height: 900 });
    await page.locator('[data-queue-line="review"]').getByRole("button", { name: "Look over", exact: true }).click();
    await expect(page.getByText("Send two spine options").first()).toBeVisible();
    const p = await places(page);
    expect(p.sideways, `${width}px`).toBeLessThanOrEqual(0);
    for (const card of [p.schedule, p.cameIn]) expect(card.right - card.left, `${width}px`).toBeGreaterThanOrEqual(255);
    const path = shot(`columns-${width}-review`);
    if (path) await page.screenshot({ path });
    await page.keyboard.press("Escape");
  }
});

test("a right column with nothing in it gives its width to the list, and takes it back for a line that opens", async ({ page, baseURL }) => {
  await serveEvening(page, baseURL, { right: false });
  await page.route("**/api/setup", async (route) => {
    const setup = await (await route.fetch()).json();
    await route.fulfill({ json: { ...setup, finished: true, steps: setup.steps.map((step: object) => ({ ...step, done: true })) } });
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "today");
  await expect(page.locator('[data-col="arrived"]')).toBeVisible();
  const path = shot("columns-1440-bare");
  if (path) await page.screenshot({ path });
  const main = (await page.locator("[data-today-center]").boundingBox())!;
  const head = (await page.locator("[data-today-center]").evaluate((el) => el.parentElement!.getBoundingClientRect().width));
  expect(Math.round(main.width)).toBe(Math.round(head));
  await page.locator('[data-queue-line="decision"]').getByRole("button", { name: "Answer", exact: true }).click();
  await expect(page.locator("[data-today-rail] [data-queue-inspector]")).toBeVisible();
  expect((await page.locator("[data-today-center]").boundingBox())!.width).toBeLessThan(main.width - 300);
});

for (const width of [1440, 1200]) {
  test(`at ${width}px no part of Today moves once it is drawn, however late each answer comes`, async ({ page, baseURL }) => {
    // The list, the mail, the schedule, the week and the briefing answer one after another, the ones that stand highest last.
    await serveEvening(page, baseURL, { held: { "today/queue": 500, "today/arrived": 900, "today/agenda": 700, "week-ahead": 100, brief: 1100 } });
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      const seen: Record<string, number[]> = {};
      Object.assign(window, { __tops: seen });
      const parts = { list: "[data-queue-line]", schedule: '[data-col="schedule"]', cameIn: '[data-col="arrived"]', brief: "[data-today-rail] [data-brief]", week: '[data-col="this-week"]', setup: "[data-setup-card]" };
      const look = () => {
        for (const [name, selector] of Object.entries(parts)) {
          const el = document.querySelector(selector);
          if (!el || getComputedStyle(el).visibility === "hidden") continue;
          const r = el.getBoundingClientRect();
          const top = Math.round(r.top + window.scrollY);
          const tops = (seen[name] ??= []);
          if (r.height > 0 && tops[tops.length - 1] !== top) tops.push(top);
        }
        requestAnimationFrame(look);
      };
      requestAnimationFrame(look);
    });
    await openScreen(page, "today");
    await expect(page.locator("[data-today-rail] [data-brief]")).toBeVisible();
    await expect(page.locator("[data-setup-card]")).toBeVisible();
    await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
    const tops = await page.evaluate(() => (window as unknown as { __tops: Record<string, number[]> }).__tops);
    console.log(`MEASURE tops ${width} ${JSON.stringify(tops)}`);
    for (const [name, at] of Object.entries(tops)) expect(at, name).toHaveLength(1);
  });
}

// The four widths are a small laptop, a common one, a 16-inch one (three columns, the narrowest middle) and a monitor.
test("long titles and senders in Came in take three lines at most at every laptop width, with no word broken (S-3119)", async ({ page, baseURL }) => {
  const titles = [
    "Your statement for the storage unit is ready, with a change to what it costs from February",
    "Reminder: maintenance on the building's water supply this Thursday between nine and noon",
    "The proof copies have arrived",
    "Weekly digest: twelve new conversations in the groups that you follow",
  ];
  await serveEvening(page, baseURL, { titles, sender: "Northfield Self Storage Customer Service" });
  await openScreen(page, "today");
  for (const width of [1280, 1440, 1728, 1920]) {
    await page.setViewportSize({ width, height: 1000 });
    await expect(page.locator("[data-came-in]")).toHaveCount(titles.length);
    const found = await page.evaluate(() => {
      const rows = [...document.querySelectorAll("[data-came-in]")].map((row) => {
        const title = row.querySelector(".tb-title > span:last-child")!;
        const text = document.createTreeWalker(title, NodeFilter.SHOW_TEXT);
        let broken = 0;
        for (let node = text.nextNode(); node; node = text.nextNode()) {
          for (const word of (node.textContent ?? "").matchAll(/\S+/g)) {
            const range = document.createRange();
            range.setStart(node, word.index);
            range.setEnd(node, word.index + word[0].length);
            if (new Set([...range.getClientRects()].map((r) => Math.round(r.top))).size > 1) broken += 1;
          }
        }
        const line = parseFloat(getComputedStyle(title).lineHeight);
        return { broken, lines: Math.round(title.getBoundingClientRect().height / line), room: Math.round(row.querySelector(".tb-what")!.getBoundingClientRect().width) };
      });
      const card = document.querySelector('[data-col="arrived"]')!.getBoundingClientRect();
      return { rows, card: Math.round(card.width), sideways: document.documentElement.scrollWidth - window.innerWidth };
    });
    const path = shot(`came-in-long-${width}`);
    if (path) await page.screenshot({ path, fullPage: true });
    expect.soft(found.sideways, `${width}px sideways`).toBeLessThanOrEqual(0);
    for (const row of found.rows) {
      expect.soft(row.broken, `${width}px, words broken: ${JSON.stringify(found)}`).toBe(0);
      expect.soft(row.lines, `${width}px, lines of a title: ${JSON.stringify(found)}`).toBeLessThanOrEqual(3);
    }
  }
});
