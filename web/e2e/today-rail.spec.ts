// Today's right column and what opens from the list (design 7.7, 7.13): the column stands beside the queue and stays in view while the
// page scrolls, as long as all of it fits, whatever is open; a review opens in the panel at the window's right edge with the page behind
// it holding still, any other line opens under its own row, and Esc closes either and puts the cursor back on the row; no button is
// filled while a review that waits for no approval is open; no width scrolls sideways. The queue is served by the test, so the checks
// are of the screen and not of the demo's data; it shares the server of Today's capacity, which no other scenario has added lines to.
import { PANE_FROM } from "../src/lib/widths";
import AxeBuilder from "@axe-core/playwright";
import { expect, type Locator, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";

const base = { untrusted: false, unpriced: 0, actions: [] as string[], questions: [] as string[], outcome: {}, count: 1 };
const todo = (n: number, text: string) => ({ ...base, key: `item:CS-1:${n}`, group: "review", kind: "batch_item", what: "action", text, request: "REQ-1", changeset: "CS-1", op: n });
const review = {
  ...base,
  key: "review:REQ-1",
  group: "review",
  kind: "review",
  count: 2,
  request: "REQ-1",
  changeset: "CS-1",
  changesets: ["CS-1"],
  outcome: { actions_added: 2 },
  title: { kind: "email", person_name: "Robin Sample", topic: "spine options" },
  items: [todo(0, "Send two spine options"), todo(1, "Book the proof run")],
};
// Fillers that stay one row each (several stale to-dos are one folded row).
const stale = (n: number) => ({ ...base, key: `decision:Q-${n + 1}`, group: "decide", kind: "decision", text: `Tidy the proofs, round ${n}: ink or toner?`, question: `Q-${n + 1}` });
const lines = [
  { ...base, key: "decision:Q-1", group: "decide", kind: "decision", text: "Cover finish for the hardcover: matte or soft-touch?", question: "Q-1" },
  review,
  ...Array.from({ length: 14 }, (_, n) => stale(n + 1)),
];

async function serve(page: Page) {
  await page.route("**/api/today/queue", (route) => route.fulfill({ json: lines }));
  // No briefing, so every line of the list shows and the page is long enough to scroll, and no calendar entries, so the column is short.
  await page.route("**/api/brief*", (route) => route.fulfill({ json: { form: null, day: "2026-10-12", forms: [], quiet: true, afternoon_from_hour: 12, evening_from: "17:00", on_today: 0, sections: [], goals: null, message: null } }));
  await page.route("**/api/today/agenda", (route) => route.fulfill({ json: [] }));
}

const railOf = (page: Page) => page.getByRole("group", { name: "Schedule and mail" });
/** The right column is whole once every card of it has answered: measured any sooner, it may still grow. */
const settled = (page: Page) => expect(page.locator("[data-today-rail][data-settled]")).toBeVisible();
const reviewRow = (page: Page) => page.locator('[data-queue-line="review"]');
const sheetOf = (page: Page) => page.locator("[data-review-sheet]");
const fitsWindow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const hasCursor = (row: Locator) => row.evaluate((el) => el.contains(document.activeElement));
/** Opens the first decision, which opens under its own row, and gives what opened. */
async function openDecision(page: Page) {
  const row = page.locator('[data-line-key="decision:Q-1"]');
  await row.getByRole("button", { name: "Answer", exact: true }).click();
  const opened = row.locator("[data-inset]");
  await expect(opened).toBeVisible();
  return { row, opened };
}
const tops = (page: Page) => page.locator("[data-queue-line]").evaluateAll((rows) => rows.map((row) => Math.round(row.getBoundingClientRect().top + window.scrollY)));
const filled = (page: Page) => page.locator('[data-weight="filled"]:visible').count();

test.describe("Today's right column", () => {
  for (const width of [1440, 1280]) {
    test(`at ${width}px the right column is beside the queue and stays in view while the page scrolls, and a line that opens takes nothing from it`, async ({ page }) => {
      await serve(page);
      await page.setViewportSize({ width, height: 900 });
      await openScreen(page, "today");
      const rail = railOf(page);
      // The schedule is the column's first card; what setup has left stands under the list, in the wide column.
      await expect(rail.locator("[data-col]").first()).toHaveAttribute("data-col", "schedule");
      await expect(rail.locator('[data-col="schedule"]')).toBeVisible();
      await expect(page.locator("[data-today-center] [data-setup-card]")).toBeVisible();
      await settled(page);
      const first = (await rail.boundingBox())!;
      const queue = (await page.locator("[data-queue-line]").first().boundingBox())!;
      expect(first.x).toBeGreaterThan(queue.x + queue.width);
      await expect(rail).toHaveAttribute("data-sticky", "");
      await page.evaluate(() => window.scrollTo(0, 700));
      await expect(async () => {
        const moved = (await rail.boundingBox())!;
        // Held under the header and the gutter, however far the queue has scrolled.
        expect(moved.y).toBeGreaterThan(40);
        expect(moved.y).toBeLessThan(120);
      }).toPass();
      expect(await fitsWindow(page)).toBe(true);
      // A line that opens in the list takes nothing from the column beside it.
      await page.evaluate(() => window.scrollTo(0, 0));
      const { opened } = await openDecision(page);
      expect(await rail.boundingBox()).toEqual(first);
      await expect(rail.locator('[data-col="schedule"]')).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(opened).toHaveCount(0);
    });
  }

  test("a right column taller than the window moves with the page and is never a scroll area of its own", async ({ page }) => {
    await serve(page);
    await page.setViewportSize({ width: 1440, height: 180 });
    await openScreen(page, "today");
    const rail = railOf(page);
    await expect(rail).toBeVisible();
    await expect(rail).not.toHaveAttribute("data-sticky", "");
    expect(await rail.evaluate((el) => getComputedStyle(el).overflowY)).not.toMatch(/auto|scroll/);
  });

  test("where two columns fit a review opens at the window's edge: the list and the right column hold still, no button is filled while nothing waits for an approval, and Esc closes it", async ({ page }) => {
    await serve(page);
    await page.setViewportSize({ width: 1280, height: 900 });
    await openScreen(page, "today");
    const row = reviewRow(page);
    await expect(row).toBeVisible();
    await expect(page.locator("[data-setup-card]")).toBeVisible();
    await settled(page);
    const before = { rows: await tops(page), rail: await railOf(page).boundingBox() };
    // With nothing open the first decision holds the one filled button.
    expect(await filled(page)).toBe(1);
    await row.getByRole("button", { name: "Look over", exact: true }).click();
    const panel = sheetOf(page).locator("[data-queue-inspector]");
    await expect(panel.getByText("Send two spine options")).toBeVisible();
    await expect(row.getByText("Send two spine options")).toHaveCount(0);
    // It stands over the page, ending where the page does, and moves nothing in it.
    const edge = await sheetOf(page).evaluate((el) => Math.round(document.documentElement.getBoundingClientRect().right - el.getBoundingClientRect().right));
    expect(edge).toBe(0);
    expect({ rows: await tops(page), rail: await railOf(page).boundingBox() }).toEqual(before);
    await expect.poll(() => hasCursor(sheetOf(page)), { message: "the cursor is in the panel" }).toBe(true);
    // What the assistant did is done and has its Undo, so the open line offers corrections and no approval: nothing is filled in it or beside it.
    await expect(panel.getByRole("button", { name: /^Dismiss/ })).toBeVisible();
    expect(await filled(page)).toBe(0);
    await page.keyboard.press("Escape");
    await expect(sheetOf(page)).toHaveCount(0);
    expect({ rows: await tops(page), rail: await railOf(page).boundingBox() }).toEqual(before);
    expect(await filled(page)).toBe(1);
    // The cursor is back on the line, so the keyboard carries on from there.
    await expect(row).toContainText("Look over");
    await expect.poll(() => hasCursor(row), { message: "the cursor is back on the row" }).toBe(true);
  });

  for (const width of [1440, 1100, 390]) {
    test(`at ${width}px a line opens under its own row, one at a time, and its Close and Esc put the cursor back on the row`, async ({ page }) => {
      await serve(page);
      await page.setViewportSize({ width, height: 900 });
      await openScreen(page, "today");
      const { row, opened } = await openDecision(page);
      // Another line opens in its place: never two at once.
      const other = page.locator('[data-line-key="decision:Q-2"]');
      await other.getByRole("button", { name: "Answer", exact: true }).click();
      await expect(other.locator("[data-inset]")).toBeVisible();
      await expect(page.locator("[data-inset]")).toHaveCount(1);
      await openDecision(page);
      await expect(page.locator("[data-inset]")).toHaveCount(1);
      // The button that opened it says Close, and closes it with the cursor still on it.
      const close = row.getByRole("button", { name: "Hide details", exact: true });
      await expect(close).toHaveCount(1);
      await close.click();
      await expect(opened).toHaveCount(0);
      expect(await hasCursor(row)).toBe(true);
      await openDecision(page);
      await page.keyboard.press("Escape");
      await expect(opened).toHaveCount(0);
      await expect.poll(() => hasCursor(row), { message: "the cursor is back on the row" }).toBe(true);
    });
  }

  // The title is the one its story cites; the widths are the ones the layout changes at now (src/lib/widths.ts).
  test("where two columns don't fit a review opens as a sheet over Today, and Esc closes it and puts the cursor back on its row", async ({ page }) => {
    await serve(page);
    await page.setViewportSize({ width: PANE_FROM - 1, height: 900 });
    await openScreen(page, "today");
    const row = page.locator('[data-queue-line="review"]');
    await row.getByRole("button", { name: "Look over", exact: true }).click();
    const sheet = page.locator("[data-review-sheet]");
    await expect(sheet.getByText("Send two spine options")).toBeVisible();
    await expect(row.getByText("Send two spine options")).toHaveCount(0);
    await page.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
    await expect.poll(() => hasCursor(row), { message: "the cursor is back on the row" }).toBe(true);
  });

  for (const width of [1440, 1280, 1100, 1024, 768]) {
    test(`at ${width}px nothing scrolls sideways, with a line open`, async ({ page }) => {
      await serve(page);
      await page.setViewportSize({ width, height: 900 });
      await openScreen(page, "today");
      const { opened } = await openDecision(page);
      expect(await fitsWindow(page), "a line under its row").toBe(true);
      await page.keyboard.press("Escape");
      await expect(opened).toHaveCount(0);
      await reviewRow(page).getByRole("button", { name: "Look over", exact: true }).click();
      await expect(sheetOf(page).getByText("Send two spine options")).toBeVisible();
      expect(await fitsWindow(page), "a review in its panel").toBe(true);
    });
  }

  for (const scheme of ["light", "dark"] as const) {
    test(`in ${scheme} mode Today passes the accessibility checks with a line open under its row, and with a review open in its panel`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await serve(page);
      await page.setViewportSize({ width: 1440, height: 900 });
      await openScreen(page, "today");
      const passes = async (what: string) => {
        await page.evaluate(() => window.scrollTo(0, 0));
        const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
        expect(results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`), what).toEqual([]);
      };
      const { opened } = await openDecision(page);
      await passes("a line open under its row");
      await page.keyboard.press("Escape");
      await expect(opened).toHaveCount(0);
      await reviewRow(page).getByRole("button", { name: "Look over", exact: true }).click();
      await expect(sheetOf(page).getByText("Send two spine options")).toBeVisible();
      await passes("a review open in its panel");
    });
  }
});
