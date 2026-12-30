// Today's two columns are laid out independently (design 7.7; S-0920): a right column taller than the queue never moves the queue's
// first decision away from the notice above it, a wide window has the same two columns and no third, and on the phone everything
// stacks with nothing scrolling sideways. The queue, the agenda and the learning notice are served by the test, so the
// checks are of the layout and not of the demo's data; it shares the server of Today's capacity.
import { expect, type Page } from "@playwright/test";
import { serverDay, test } from "./test";
import { openScreen } from "./open-screen";
import { COLUMN_GAP, MENU_FROM, PANE_FROM } from "../src/lib/widths";

const base = { untrusted: false, unpriced: 0, actions: [] as string[], questions: [] as string[], outcome: {}, count: 1 };
const decision = (n: number) => ({ ...base, key: `decision:Q-${n}`, group: "decide", kind: "decision", text: `Cover finish ${n}: matte or soft-touch?`, question: `Q-${n}` });
// One line, so the right column is taller than the queue whatever its cards fold.
const lines = [decision(1)];
// Many entries on the server's day.
const eventsOn = (today: string) => Array.from({ length: 16 }, (_, n) => ({
  snapshot: `EVT-tall-${n}`, source: "", title: `Proof meeting number ${n + 1}`, start: today, end: null, all_day: true, where: null, link: null,
  cancelled: false, days: [today], own: true, open_items: 0, agenda: [], views: [], also_in: [],
}));

async function serve(page: Page, tall = true) {
  await page.route("**/api/today/queue", (route) => route.fulfill({ json: lines }));
  const events = tall ? eventsOn(await serverDay(test.info().project.use.baseURL)) : [];
  await page.route("**/api/today/agenda", (route) => route.fulfill({ json: events }));
  await page.route("**/api/today/learning", (route) => route.fulfill({ json: { active: true, state: "reading", read: 120, of: 400, reason: null, until: null } }));
}

const measure = (page: Page) =>
  page.evaluate(() => {
    const box = (el: Element | null) => (el ? el.getBoundingClientRect() : null);
    const notice = box(document.querySelector("[data-learning-notice]"));
    const first = box(document.querySelector("[data-queue-line]"));
    const queue = box(document.querySelector("[data-queue-line]")?.closest("[data-region]") ?? null);
    // The first row whose type label says Decide: its own row, not the queue's first block.
    const decideRow = document.querySelector('[data-row-type="decide"]')?.closest("[data-queue-line]") ?? null;
    const decide = box(decideRow);
    const rail = box(document.querySelector("[data-today-rail]"));
    const schedule = box(document.querySelector('[data-col="schedule"]'));
    return {
      noticeBottom: notice && Math.round(notice.bottom + window.scrollY),
      decideTop: decide && Math.round(decide.top + window.scrollY),
      firstTop: first && Math.round(first.top + window.scrollY),
      queueX: queue && Math.round(queue.left),
      queueRight: queue && Math.round(queue.right),
      // The queue's first block: the first group's box, which holds its heading and the first decision.
      queueTop: (() => { const r = document.querySelector("[data-queue-line]")?.closest("section")?.getBoundingClientRect(); return r ? Math.round(r.top + window.scrollY) : null; })(),
      railX: rail && Math.round(rail.left),
      scheduleTop: schedule && Math.round(schedule.top + window.scrollY),
      scheduleX: schedule && Math.round(schedule.left),
      railHeight: rail && Math.round(rail.height),
      queueHeight: queue && Math.round(queue.height),
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
    };
  });

/** Reads the page again at the window's width now, and waits until it has drawn all that stands above the queue and the whole of the
 * right column. */
async function freshAt(page: Page, width: number) {
  await page.setViewportSize({ width, height: 900 });
  await page.reload();
  await expect(page.locator("[data-learning-notice]")).toBeVisible();
  await expect(page.locator("[data-queue-line]").first()).toBeVisible();
  await expect(page.locator("[data-today-rail][data-settled]")).toBeVisible();
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
}

// Either side of each width the page's columns or its menu change at, and a wide window.
const EDGES = [PANE_FROM - 1, PANE_FROM, MENU_FROM - 1, MENU_FROM, 1680];

test.describe("Today's two columns", () => {
  test("the first Decide row starts within 24px of the notice at every width the layout changes at, and does not move for a right column taller than the queue", async ({ page }) => {
    // Ten fresh reads of the page.
    test.setTimeout(180_000);
    await serve(page);
    await page.setViewportSize({ width: EDGES[0], height: 900 });
    await openScreen(page, "today");
    const seen: Record<number, Awaited<ReturnType<typeof measure>>> = {};
    for (const width of EDGES) {
      await freshAt(page, width);
      // The served entries are on the server's day, so the schedule shows them: a card left empty would prove nothing below.
      await expect(page.locator('[data-col="schedule"]')).toContainText("Proof meeting number 1");
      const m = await measure(page);
      console.log(`MEASURE ${width} ${JSON.stringify(m)}`);
      seen[width] = m;
      expect(m.railHeight!, `${width}px: the right column is taller than the queue`).toBeGreaterThan(m.queueHeight!);
      expect(m.decideTop, `${width}px: a Decide row is on screen`).not.toBeNull();
      expect(m.decideTop! - m.noticeBottom!, `${width}px: notice to the first Decide row`).toBeGreaterThanOrEqual(0);
      expect(m.decideTop! - m.noticeBottom!, `${width}px: notice to the first Decide row`).toBeLessThanOrEqual(24);
    }
    // The same page with a short schedule puts the first decision in the same place: the right column's height is not the queue's.
    await page.unroute("**/api/today/agenda");
    await page.route("**/api/today/agenda", (route) => route.fulfill({ json: [] }));
    for (const width of EDGES) {
      await freshAt(page, width);
      const short = await measure(page);
      expect(Math.abs(short.firstTop! - seen[width].firstTop!), `${width}px`).toBeLessThanOrEqual(1);
    }
  });

  test("the note about learning from older mail is one sentence beside its button, never more than two lines, at 1024, 1280 and 1440px (S-1653)", async ({ page }) => {
    await serve(page);
    for (const width of [1024, 1280, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await openScreen(page, "today");
      const notice = page.locator("[data-learning-notice]");
      await expect(notice).toBeVisible();
      await expect(notice).toContainText("is still learning from your older mail: 120 of 400 messages read.");
      const m = await notice.evaluate((el) => {
        const words = el.querySelector("p")!;
        const button = el.querySelector("button")!;
        const line = parseFloat(getComputedStyle(words).lineHeight);
        const w = words.getBoundingClientRect();
        const b = button.getBoundingClientRect();
        return { line, height: w.height, top: w.top, buttonTop: b.top, buttonBottom: b.bottom, bottom: w.bottom };
      });
      console.log(`MEASURE learning ${width} ${JSON.stringify(m)}`);
      // One sentence: one line where the column is wide, two at most where the menu shows its labels beside it (1280px).
      expect(m.height, `${width}px: the words are at most two lines`).toBeLessThan(m.line * 2.5);
      // The button stands on the same line as the words, not under them.
      expect(m.buttonTop, `${width}px: the button is beside the words`).toBeLessThan(m.bottom);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `${width}px: sideways scroll`).toBeLessThanOrEqual(0);
    }
  });

  test("at 1680px the queue is in the wide column with the right column next to it, and there is no third", async ({ page }) => {
    await serve(page);
    await page.setViewportSize({ width: 1680, height: 900 });
    await openScreen(page, "today");
    await expect(page.locator("[data-learning-notice]")).toBeVisible();
    await expect(page.locator("[data-today-rail][data-settled]")).toBeVisible();
    const m = await measure(page);
    const notice = (await page.locator("[data-learning-notice]").boundingBox())!;
    // The queue shares the notice's left edge, and only the gap is between it and the right column.
    expect(Math.abs(m.queueX! - Math.round(notice.x))).toBeLessThanOrEqual(1);
    expect(Math.abs(m.railX! - m.queueRight! - COLUMN_GAP), JSON.stringify(m)).toBeLessThanOrEqual(1);
    expect(m.scheduleX).toBe(m.railX);
  });

  test("at 390x844 everything on Today stacks and nothing scrolls sideways", async ({ page }) => {
    await serve(page);
    await page.setViewportSize({ width: 390, height: 844 });
    await openScreen(page, "today");
    await expect(page.locator("[data-queue-line]").first()).toBeVisible();
    const m = await measure(page);
    console.log(`MEASURE 390 ${JSON.stringify(m)}`);
    expect(m.decideTop! - m.noticeBottom!, "390px: notice to the first Decide row").toBeGreaterThanOrEqual(0);
    expect(m.decideTop! - m.noticeBottom!, "390px: notice to the first Decide row").toBeLessThanOrEqual(24);
    expect(m.scrollWidth).toBeLessThanOrEqual(m.innerWidth);
    // The schedule is below the queue's first line, not beside it.
    expect(m.scheduleTop!).toBeGreaterThan(m.firstTop!);
    expect(m.scheduleX!).toBeLessThan(40);
  });
});
