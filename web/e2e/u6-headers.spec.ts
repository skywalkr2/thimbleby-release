// The header uses its width (S-1240): the title, its count line and a screen's controls stand side by side, so the screen's first real
// content starts high on the page, and nothing is wider than the window on a phone.
import { expect } from "@playwright/test";
import { test } from "./test";
import { screenReady } from "./open-screen";
import { laidOut } from "./overflow";

// The line each screen's first content must start above, in the layout server (measured with a margin; before the change they were 413, 157 and 242).
const SCREENS = [
  // Schedule's first content is the week's card when it is drawn (its height follows what other tests added), else the calendar.
  { name: "Schedule", hash: "schedule", first: "[data-week-ahead], [data-swipe]", above: 380 },
  { name: "Today", hash: "today", first: "[data-queue-line]", above: 150 },
  { name: "To-dos", hash: "work/open", first: "main li, #main li", above: 262 },
];

async function open(page: import("@playwright/test").Page, hash: string) {
  await page.goto("?token=e2e-token");
  await page.evaluate((h) => { window.location.hash = h; }, hash);
  await screenReady(page);
}

async function startsHigh(page: import("@playwright/test").Page, width: number) {
  await page.setViewportSize({ width, height: 900 });
  for (const s of SCREENS) {
    await open(page, s.hash);
    const first = page.locator(s.first).first();
    await expect(first).toBeVisible({ timeout: 20_000 });
    const top = (await first.boundingBox())!.y;
    expect(top, `${s.name} at ${width}`).toBeLessThan(s.above);
  }
}

test("the first content of Schedule, Today and To-dos starts high at 1440 wide", async ({ page }) => startsHigh(page, 1440));
test("the first content of Schedule, Today and To-dos starts high at 1024 wide", async ({ page }) => startsHigh(page, 1024));

test("the count line stands on the title's row when there is room", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await open(page, "schedule");
  const title = await page.locator("[data-page-header] h1").boundingBox();
  // The line itself, once the days are read: the bar that holds its place while they load is not it.
  const line = page.locator("[data-page-header] [data-summary]");
  await expect(line).toBeVisible({ timeout: 20_000 });
  const sub = await line.boundingBox();
  expect(Math.abs(title!.y + title!.height / 2 - (sub!.y + sub!.height / 2))).toBeLessThan(title!.height);
});

test("no screen is wider than the window at 390", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await laidOut(page);
  for (const s of SCREENS) {
    await open(page, s.hash);
    const wide = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    expect(wide, s.name).toBe(false);
  }
});
