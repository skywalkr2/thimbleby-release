// One schedule in four views (design 7.7; S-3101, S-3249). The Week has a column for each day whatever is in it: a week with nothing at a
// set time and an empty one have no hours under the days, a full one has them, and a phone keeps its list by day; none is wider than the
// window, by day or by night. Day, Week, Month and the Timeline hold the same things on a day, and a saved day opens what it was read
// from in each. The server (`--one-schedule`) says at /__e2e/one-schedule which days its weeks start on.
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { FIRST_SCREEN } from "./journey-helpers";

const LOADED = { timeout: 20_000 };
const SHOTS = process.env.SCHEDULE_SHOTS;

interface Seeded {
  today: string;
  quiet: string;
  empty: string;
  full: string;
  quote: string;
  project: string;
}

let seeded: Seeded;
test.beforeAll(async ({ request }) => {
  seeded = (await (await request.get("__e2e/one-schedule")).json()) as Seeded;
});

const plus = (day: string, n: number) => new Date(Date.parse(`${day}T12:00:00Z`) + n * 86_400_000).toISOString().slice(0, 10);

async function open(page: Page, view: string) {
  await page.addInitScript((v) => window.localStorage.setItem("cockpit:schedule-view", v), view);
  await page.goto("?token=e2e-token#schedule");
  await expect(page.getByRole("main").getByRole("heading", { level: 1, name: "Schedule" })).toBeVisible(FIRST_SCREEN);
  await settled(page);
}

const settled = (page: Page) => expect(page.locator("main [data-skeleton]")).toHaveCount(0, LOADED);

/** Moves the Week on by whole weeks, from this week's to the one that starts on `monday`. */
async function weekOf(page: Page, monday: string) {
  for (let day = plus(seeded.quiet, -7); day < monday; day = plus(day, 7)) {
    await page.getByRole("button", { name: "Next week", exact: true }).click();
    await settled(page);
  }
}

const shot = async (page: Page, name: string) => {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true });
};

const sideways = (page: Page) =>
  page.evaluate(() => Math.max(document.documentElement.scrollWidth, document.body.scrollWidth, document.querySelector("main")!.scrollWidth) - window.innerWidth);

/** What stands on a day, as the view on screen draws it: the kind and the record of each. */
const held = (page: Page, day: string) =>
  page.locator("main [data-entry-key]").evaluateAll((all, on) => {
    const keys = all.map((el) => el.getAttribute("data-entry-key")!.split("|")).filter((k) => k[2] === on);
    return [...new Set(keys.map((k) => `${k[0]}|${k[1]}`))].sort();
  }, day);

for (const scheme of ["light", "dark"] as const) {
  for (const width of [1440, 1024, 390]) {
    test(`the week has its days side by side at ${width}px in ${scheme}, whatever is in it, and never scrolls sideways`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      for (const week of ["quiet", "empty", "full"] as const) {
        await open(page, "week");
        await weekOf(page, seeded[week]);
        if (width < 640) await expect(page.locator("main [data-columns], main [data-grid]"), "a phone keeps its list by day").toHaveCount(0);
        else {
          const columns = page.locator(week === "full" ? "main [data-grid]" : "main [data-columns]");
          await expect(columns).toBeVisible(LOADED);
          const heads = columns.getByRole("heading", { level: 3 });
          await expect(heads).toHaveCount(5);
          const boxes = await heads.evaluateAll((all) => all.map((h) => h.getBoundingClientRect()).map((r) => ({ top: Math.round(r.top), left: r.left, width: r.width })));
          expect(new Set(boxes.map((b) => b.top)).size, "the days stand side by side").toBe(1);
          expect(Math.min(...boxes.map((b) => b.width))).toBeGreaterThan(80);
          await expect(page.locator("main [data-hours-col]"), "hours only where something has a time").toHaveCount(week === "full" ? 1 : 0);
          // No title runs out of its day's column.
          const out = await columns.locator("[data-entry-key]").evaluateAll((all) => all.filter((el) => el.scrollWidth > el.clientWidth + 1 || el.getBoundingClientRect().right > window.innerWidth).map((el) => el.textContent));
          expect(out).toEqual([]);
        }
        // An entry that is a link looks like the entries beside it, which open in place.
        const lines = await page.locator("main [data-entry-key]").evaluateAll((all) => [...new Set(all.map((el) => getComputedStyle(el).textDecorationLine))]);
        expect(lines).toEqual(week === "empty" ? [] : ["none"]);
        expect(await sideways(page), week).toBeLessThanOrEqual(0);
        await shot(page, `week-${week}-${width}-${scheme}`);
        if (week !== "empty") {
          const results = await new AxeBuilder({ page }).include("main").withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
          expect(results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
        }
      }
    });
  }
}

test("Day, Week, Month and the Timeline hold the same things on a day, and a saved day opens what it was read from in each", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const day = plus(seeded.quiet, 1);
  const found: Record<string, string[]> = {};
  for (const view of ["week", "month", "timeline", "day"] as const) {
    await open(page, view === "day" ? "week" : view);
    if (view === "week" || view === "day") await weekOf(page, seeded.quiet);
    if (view === "month" && (await page.locator(`main section[data-day="${day}"]`).count()) === 0) {
      await page.getByRole("button", { name: "Next month" }).click();
      await settled(page);
    }
    if (view === "day") {
      // The day is opened from the week, two weeks of arrows being no way to a day.
      await page.getByRole("tab", { name: "Day" }).click();
      const lane = page.locator("main ul[data-day]");
      await expect(lane).toHaveCount(1, LOADED);
      // The Day opens on the weekday it is today, in the week shown: the day looked for is some days before it or after.
      for (let at = (await lane.getAttribute("data-day"))!; at !== day; ) {
        const on = at < day;
        at = plus(at, on ? 1 : -1);
        await page.getByRole("button", { name: on ? "Next day" : "Previous day" }).click();
        await expect(page.locator(`main ul[data-day="${at}"]`)).toHaveCount(1, LOADED);
      }
    }
    // The Timeline's lane shows its short title, without the article.
    const saved = page.locator('main [data-entry-key^="fact|"]').filter({ hasText: /lantern plan renews/i }).first();
    await expect(saved).toBeVisible(LOADED);
    found[view] = await held(page, day);
    await shot(page, `day-in-${view}`);
    await saved.click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.locator("mark")).toContainText(seeded.quote, LOADED);
    await dialog.getByRole("button", { name: "Close" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(saved).toBeFocused();
  }
  expect(found.week).toHaveLength(2);
  expect(found).toEqual({ week: found.week, month: found.week, timeline: found.week, day: found.week });
});

test("Showing offers the kinds that are in no calendar, and hiding one hides it in the Week and on the Timeline", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await open(page, "week");
  await weekOf(page, seeded.quiet);
  await page.getByRole("button", { name: /^Showing: / }).click();
  const kinds = page.getByRole("list", { name: "Not in a calendar" });
  await expect(kinds.getByRole("button")).toHaveText(["Saved days", "Target days", "Finished to-dos", "Other people's to-dos"]);
  await shot(page, "showing");
  await kinds.getByRole("button", { name: "Saved days" }).click();
  await page.keyboard.press("Escape");
  await expect(page.locator('main [data-entry-key^="fact|"]')).toHaveCount(0);
  await expect(page.locator('main [data-entry-key^="target|"]')).toHaveCount(1);
  await page.getByRole("tab", { name: "Timeline" }).click();
  await settled(page);
  await expect(page.locator('main [data-entry-key^="target|"]').first()).toBeVisible(LOADED);
  await expect(page.locator('main [data-entry-key^="fact|"]')).toHaveCount(0);
});

/** How a calendar block is drawn now: its fill and its time line, as the browser composes them. */
const drawn = (block: ReturnType<Page["locator"]>) =>
  block.evaluate((el) => {
    const canvas = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!;
    const rgb = (css: string) => {
      canvas.fillStyle = css;
      canvas.fillRect(0, 0, 1, 1);
      return Array.from(canvas.getImageData(0, 0, 1, 1).data).slice(0, 3);
    };
    const light = (c: number[]) => {
      const [r, g, b] = c.map((v) => (v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4));
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const line = el.querySelector("[data-entry-line]")!;
    const [a, b] = [light(rgb(getComputedStyle(line).color)), light(rgb(getComputedStyle(el).backgroundColor))];
    return { contrast: (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05), fill: rgb(getComputedStyle(el).backgroundColor).join() };
  });

for (const theme of ["light", "dark"] as const) {
  test(`the time on a block reads under the pointer, and a chosen block stays marked, ${theme}`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: theme, reducedMotion: "reduce" });
    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page, "week");
    await weekOf(page, seeded.full);
    await settled(page);
    const found = page.locator("main button:is([data-color], [data-side-slot]):not([data-selected])").filter({ has: page.locator("[data-entry-line]") }).first();
    await expect(found).toBeVisible(LOADED);
    // The same block through the whole test, whatever is chosen.
    const block = page.locator(`main button[data-entry-key="${await found.getAttribute("data-entry-key")}"]`).first();
    const rest = await drawn(block);
    await block.hover();
    const pointed = await drawn(block);
    expect(pointed.fill).not.toBe(rest.fill);
    expect(Math.min(rest.contrast, pointed.contrast)).toBeGreaterThanOrEqual(4.5);
    await block.click();
    await page.mouse.move(2, 2);
    await expect(block).toHaveAttribute("data-selected", "");
    const chosen = await drawn(block);
    expect(chosen.fill).not.toBe(rest.fill);
    expect(chosen.contrast).toBeGreaterThanOrEqual(4.5);
  });
}
