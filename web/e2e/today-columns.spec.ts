// Today's columns (design 7.7; S-3164): from the width that holds both, the list with the brief under it, and beside them a short column that
// starts with the schedule; under it one column in the same order. A line opens under its own row and nothing beside it moves, and no
// part is pushed down while the page loads. The page's answers are served by the test (`today-columns.ts`), and the same places are
// checked in WebKit (`layout-copy-webkit.spec.ts`).
import { expect, type Page } from "@playwright/test";
import { openScreen } from "./open-screen";
import { serverDay, test } from "./test";
import { MENU_FROM, PANE_FROM } from "../src/lib/widths";
import { places, serveEvening, wrongColumns } from "./today-columns";

const shot = (name: string) => (process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/${name}.png` : null);

const WIDTHS = [320, 390, 768, PANE_FROM - 1, PANE_FROM, 1024, MENU_FROM - 1, MENU_FROM, 1280, 1440, 1728, 1920, 2560];
test("the schedule is first in the right column, never in the wide one, and below that width everything is one column in the same order, with no sideways scroll at any width", async ({ page, baseURL }) => {
  await serveEvening(page, baseURL);
  await openScreen(page, "today");
  for (const width of WIDTHS) {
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

/** Setup finished, so nothing about it is on the page. */
const setupDone = (page: Page) =>
  page.route("**/api/setup", async (route) => {
    const setup = await (await route.fetch()).json();
    await route.fulfill({ json: { ...setup, finished: true, steps: setup.steps.map((step: object) => ({ ...step, done: true })) } });
  });

test("on a quiet evening the wrap-up is right under the list, inside the first screen of a small laptop", async ({ page, baseURL }) => {
  await serveEvening(page, baseURL);
  await setupDone(page);
  await openScreen(page, "today");
  for (const [width, height] of [[1280, 720], [1440, 900], [1728, 1000]] as const) {
    await page.setViewportSize({ width, height });
    await expect(page.locator("[data-today-center] [data-brief]")).toBeVisible();
    const p = await places(page);
    const path = shot(`quiet-${width}`);
    if (path) await page.screenshot({ path });
    expect(p.brief!.bottom, `${width}px`).toBeLessThanOrEqual(height);
    expect(p.brief!.top - p.list.bottom, `${width}px`).toBeLessThanOrEqual(24);
  }
});

test("a long list shows its first lines while the brief is still to read, so the brief is in view, and every line on one press", async ({ page, baseURL }) => {
  await serveEvening(page, baseURL, { lines: 9 });
  await setupDone(page);
  await page.setViewportSize({ width: 1093, height: 614 });
  await openScreen(page, "today");
  await expect(page.locator("[data-today-center] [data-brief]")).toBeVisible();
  await expect(page.locator("[data-queue-line]")).toHaveCount(5);
  const path = shot("busy-1093");
  if (path) await page.screenshot({ path });
  expect((await places(page)).brief!.top + 40).toBeLessThanOrEqual(614);
  await page.getByRole("button", { name: "Show 4 more", exact: true }).click();
  await expect(page.locator("[data-queue-line]")).toHaveCount(9);
});

test("a line opens under its own row, with the one filled button inside it, and the schedule holds still", async ({ page, baseURL }) => {
  await serveEvening(page, baseURL);
  for (const width of [1440, 1100, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page, "today");
    await expect(page.locator("[data-setup-card]")).toBeVisible();
    const before = await places(page);
    const line = page.locator('[data-queue-line="decision"]');
    await line.getByRole("button", { name: "Answer", exact: true }).click();
    const opened = page.locator("[data-today-center] [data-inset]");
    await expect(opened).toBeVisible();
    await expect(opened.getByRole("textbox", { name: "Your answer" })).toBeVisible();
    const open = await places(page);
    expect(open.sideways).toBeLessThanOrEqual(0);
    expect(open.list.top).toBe(before.list.top);
    if (width >= PANE_FROM) expect([open.schedule, open.cameIn]).toEqual([before.schedule, before.cameIn]);
    const path = shot(`open-${width}`);
    if (path) await page.screenshot({ path });
    // Filled is what is drawn, not what is asked for: a row draws its primary button as an outline unless it holds the screen's one.
    const filled = () =>
      page.locator("[data-today-center] button").evaluateAll((all) => {
        const probe = document.createElement("i");
        document.body.append(probe);
        // The second is the same button while nothing is typed yet.
        const accents = ["var(--accent)", "color-mix(in srgb, var(--accent) 55%, var(--surface))"].map((color) => {
          probe.style.background = color;
          return getComputedStyle(probe).backgroundColor;
        });
        probe.remove();
        return all.filter((el) => accents.includes(getComputedStyle(el).backgroundColor)).map((el) => (el.closest("[data-inset]") ? "in the open line" : el.textContent));
      });
    await expect.poll(filled, { message: `${width}px` }).toEqual(["in the open line"]);
    await page.keyboard.press("Escape");
    await expect(opened).toHaveCount(0);
    expect(await places(page)).toEqual(before);
  }
});

test("a review opens in the panel at the window's edge, over a page that doesn't move, and closes with Escape", async ({ page, baseURL }) => {
  await serveEvening(page, baseURL);
  await openScreen(page, "today");
  for (const width of [1100, 1440, 1728]) {
    await page.setViewportSize({ width, height: 900 });
    const before = await places(page);
    await page.locator('[data-queue-line="review"]').getByRole("button", { name: "Look over", exact: true }).click();
    await expect(page.locator("[data-review-sheet]").getByText("Send two spine options").first()).toBeVisible();
    const path = shot(`review-${width}`);
    if (path) await page.screenshot({ path });
    expect(await places(page), `${width}px`).toEqual(before);
    await page.keyboard.press("Escape");
    await expect(page.getByText("Send two spine options")).toHaveCount(0);
  }
});

test("with nothing in the list, the steps setup still has are the list, once, and with setup done one short card says nothing waits", async ({ page, baseURL }) => {
  await serveEvening(page, baseURL, { right: false });
  await page.route(/\/api\/today\/queue(\?.*)?$/, (route) => route.fulfill({ json: [] }));
  await page.setViewportSize({ width: 1280, height: 720 });
  await openScreen(page, "today");
  const steps = page.locator("[data-setup-step]");
  await expect(steps.first()).toBeVisible();
  expect(await steps.count()).toBeLessThanOrEqual(3);
  await expect(page.locator("[data-setup-card]")).toHaveCount(0);
  for (const name of await steps.locator("[id^=setup-step-]").allInnerTexts()) await expect(page.locator("[data-today-center]").getByText(name, { exact: true })).toHaveCount(1);
  const first = shot("first-1280");
  if (first) await page.screenshot({ path: first });
  await setupDone(page);
  await openScreen(page, "today");
  await expect(page.locator("[data-queue-empty]")).toBeVisible();
  await expect(page.locator("[data-setup-step]")).toHaveCount(0);
  expect((await page.locator("[data-queue-empty]").boundingBox())!.height).toBeLessThanOrEqual(220);
  const clear = shot("clear-1280");
  if (clear) await page.screenshot({ path: clear });
});

for (const width of [1440, 1200]) {
  test(`at ${width}px no part of Today moves once it is drawn, however late each answer comes`, async ({ page, baseURL }) => {
    // The list, the mail, the schedule, the week and the briefing answer one after another, the ones that stand highest last.
    await serveEvening(page, baseURL, { held: { "today/queue": 500, "today/arrived": 900, "today/agenda": 700, "week-ahead": 100, brief: 1100 } });
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      const seen: Record<string, number[]> = {};
      Object.assign(window, { __tops: seen });
      const parts = { list: "[data-queue-line]", schedule: '[data-col="schedule"]', cameIn: '[data-col="arrived"]', brief: "[data-today-center] [data-brief]", setup: "[data-setup-card]" };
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
    await expect(page.locator("[data-today-center] [data-brief]")).toBeVisible();
    await expect(page.locator("[data-setup-card]")).toBeVisible();
    await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
    const tops = await page.evaluate(() => (window as unknown as { __tops: Record<string, number[]> }).__tops);
    console.log(`MEASURE tops ${width} ${JSON.stringify(tops)}`);
    for (const [name, at] of Object.entries(tops)) expect(at, name).toHaveLength(1);
  });
}

test("Came in is one line until it is opened, then three messages, each its title on one line, with when it came and its sender on the next, however long they are (S-3119)", async ({ page, baseURL }) => {
  const titles = [
    "Your statement for the storage unit is ready, with a change to what it costs from February",
    "Reminder: maintenance on the building's water supply this Thursday between nine and noon",
    "The proof copies have arrived",
    "Weekly digest: twelve new conversations in the groups that you follow",
  ];
  await serveEvening(page, baseURL, { titles, sender: "Northfield Self Storage Customer Service" });
  await openScreen(page, "today");
  const card = page.locator('[data-col="arrived"]');
  await expect(card).toBeVisible();
  for (const width of [390, 1093, 1280, 1440, 1728, 1920]) {
    await page.setViewportSize({ width, height: 1000 });
    const fold = card.getByRole("button", { name: /^Came in/ });
    expect((await card.boundingBox())!.height, `${width}px folded`).toBeLessThanOrEqual(44);
    await fold.click();
    const rows = card.locator("[data-message]");
    await expect(rows).toHaveCount(3);
    const found = await rows.evaluateAll((all) => all.map((row) => ({ height: Math.round(row.getBoundingClientRect().height), title: Math.round(row.querySelector("[data-title]")!.getBoundingClientRect().width) })));
    const path = shot(`came-in-long-${width}`);
    if (path) await page.screenshot({ path, fullPage: true });
    // One left edge: the messages start where the card's name and the schedule's heading do.
    const edge = await page.evaluate(() => {
      const left = (el: Element | null | undefined) => {
        const words = document.createRange();
        words.selectNodeContents(el!);
        return Math.round(words.getBoundingClientRect().left);
      };
      return [left(document.querySelector('[data-col="arrived"] button [class*="name"]')), left(document.querySelector("[data-message] [data-title]")), left(document.querySelector('[data-col="schedule"] h2 [class*="name"]') ?? document.querySelector('[data-col="schedule"] h2'))];
    });
    expect(Math.max(...edge) - Math.min(...edge), `${width}px ${edge}`).toBeLessThanOrEqual(1);
    for (const row of found) expect(row.height, `${width}px ${JSON.stringify(found)}`).toBeLessThanOrEqual(56);
    for (const row of found) expect(row.title, `${width}px ${JSON.stringify(found)}`).toBeGreaterThanOrEqual(150);
    expect((await places(page)).sideways, `${width}px sideways`).toBeLessThanOrEqual(0);
    await fold.click();
    await expect(rows).toHaveCount(0);
  }
});

test("with eight meetings left the schedule is a short card: the next one, three more on a line each, and the rest on one press", async ({ page, baseURL }) => {
  await page.clock.setFixedTime(new Date(`${await serverDay(baseURL)}T08:00:00`));
  await serveEvening(page, baseURL, { events: 8 });
  await setupDone(page);
  await openScreen(page, "today");
  const card = page.locator('[data-col="schedule"]');
  for (const width of [1093, 1440, 1728]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(card.locator("[data-agenda]")).toHaveCount(4);
    const path = shot(`schedule-full-${width}`);
    if (path) await page.screenshot({ path });
    expect((await card.boundingBox())!.height, `${width}px`).toBeLessThanOrEqual(280);
  }
  await card.getByRole("button", { name: "Show 4 more", exact: true }).click();
  await expect(card.locator("[data-agenda]")).toHaveCount(8);
});
