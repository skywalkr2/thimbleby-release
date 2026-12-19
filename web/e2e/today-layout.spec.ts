// Today's center and rail are laid out independently (design 7.7; S-0920): a rail taller than the queue never moves the queue's
// first decision away from the notice above it, the queue stays in the center column from 1680px, and on the phone Today and the
// rail stack with nothing scrolling sideways. The queue, the agenda and the learning notice are served by the test, so the
// checks are of the layout and not of the demo's data; it shares the server of Today's capacity.
import { expect, type Page } from "@playwright/test";
import { serverDay, test } from "./test";
import { openScreen } from "./open-screen";

const base = { untrusted: false, unpriced: 0, actions: [] as string[], questions: [] as string[], outcome: {}, count: 1 };
const decision = (n: number) => ({ ...base, key: `decision:Q-${n}`, group: "decide", kind: "decision", text: `Cover finish ${n}: matte or soft-touch?`, question: `Q-${n}` });
const lines = Array.from({ length: 4 }, (_, n) => decision(n + 1));
// Many entries on the server's day, so the rail is much taller than the queue.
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
    const railEl = document.querySelector('[role="group"][data-region]');
    // Under 1100px the rail is no box of its own (its cards sit in the one column), so its height is its cards' together.
    const cards = railEl ? [...railEl.querySelectorAll("section, [data-event]")].map((c) => c.getBoundingClientRect()).filter((r) => r.height > 0) : [];
    const rail = railEl && railEl.getBoundingClientRect().height > 0 ? railEl.getBoundingClientRect() : cards.length ? new DOMRect(cards[0].left, Math.min(...cards.map((r) => r.top)), cards[0].width, Math.max(...cards.map((r) => r.bottom)) - Math.min(...cards.map((r) => r.top))) : null;
    return {
      noticeBottom: notice && Math.round(notice.bottom + window.scrollY),
      decideTop: decide && Math.round(decide.top + window.scrollY),
      firstTop: first && Math.round(first.top + window.scrollY),
      queueX: queue && Math.round(queue.left),
      queueRight: queue && Math.round(queue.right),
      // The queue's first block: the first group's box, which holds its heading and the first decision.
      queueTop: (() => { const r = document.querySelector("[data-queue-line]")?.closest("section")?.getBoundingClientRect(); return r ? Math.round(r.top + window.scrollY) : null; })(),
      railX: rail && Math.round(rail.left),
      railHeight: rail && Math.round(rail.height),
      queueHeight: queue && Math.round(queue.height),
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
    };
  });

test.describe("Today's center and rail", () => {
  test("the first Decide row starts within 24px of the notice at 1099, 1100, 1279, 1280, 1679 and 1680px and does not move for a rail taller than the queue", async ({ page }) => {
    await serve(page);
    await page.setViewportSize({ width: 1099, height: 900 });
    await openScreen(page, "today");
    await expect(page.locator("[data-learning-notice]")).toBeVisible();
    await expect(page.locator("[data-queue-line]").first()).toBeVisible();
    // The served entries are on the server's day, so the rail shows them: a rail left empty would prove nothing below.
    await expect(page.getByText("Proof meeting number 1", { exact: true })).toBeVisible();
    const seen: Record<number, Awaited<ReturnType<typeof measure>>> = {};
    for (const width of [1099, 1100, 1279, 1280, 1679, 1680]) {
      await page.setViewportSize({ width, height: 900 });
      await expect(page.locator("[data-learning-notice]")).toBeVisible();
      const m = await measure(page);
      console.log(`MEASURE ${width} ${JSON.stringify(m)}`);
      seen[width] = m;
      expect(m.railHeight!, `${width}px: the rail is the taller column`).toBeGreaterThan(300);
      expect(m.decideTop, `${width}px: a Decide row is on screen`).not.toBeNull();
      expect(m.decideTop! - m.noticeBottom!, `${width}px: notice to the first Decide row`).toBeGreaterThanOrEqual(0);
      expect(m.decideTop! - m.noticeBottom!, `${width}px: notice to the first Decide row`).toBeLessThanOrEqual(24);
    }
    // The same page with a short rail puts the first decision in the same place: the rail's height is not the queue's.
    await page.unroute("**/api/today/agenda");
    await page.route("**/api/today/agenda", (route) => route.fulfill({ json: [] }));
    for (const width of [1099, 1100, 1279, 1280, 1679, 1680]) {
      await page.setViewportSize({ width, height: 900 });
      await page.reload();
      // Measured once the page has drawn what it measures: the notice comes from its own read, after the queue's.
      await expect(page.locator("[data-learning-notice]")).toBeVisible();
      await expect(page.locator("[data-queue-line]").first()).toBeVisible();
      const short = await measure(page);
      expect(Math.abs(short.firstTop! - seen[width].firstTop!), `${width}px`).toBeLessThanOrEqual(1);
    }
  });

  test("the queue is in the center column at 1680px, left of the rail", async ({ page }) => {
    await serve(page);
    await page.setViewportSize({ width: 1680, height: 900 });
    await openScreen(page, "today");
    await expect(page.locator("[data-learning-notice]")).toBeVisible();
    const m = await measure(page);
    const notice = (await page.locator("[data-learning-notice]").boundingBox())!;
    // The queue shares the notice's left edge and sits wholly left of the rail.
    expect(Math.abs(m.queueX! - Math.round(notice.x))).toBeLessThanOrEqual(1);
    expect(m.queueRight!).toBeLessThanOrEqual(m.railX!);
    expect(m.queueX!).toBeLessThan(m.railX!);
  });

  test("at 390x844 Today and the rail stack and nothing scrolls sideways", async ({ page }) => {
    await serve(page);
    await page.setViewportSize({ width: 390, height: 844 });
    await openScreen(page, "today");
    await expect(page.locator("[data-queue-line]").first()).toBeVisible();
    const m = await measure(page);
    console.log(`MEASURE 390 ${JSON.stringify(m)}`);
    expect(m.decideTop! - m.noticeBottom!, "390px: notice to the first Decide row").toBeGreaterThanOrEqual(0);
    expect(m.decideTop! - m.noticeBottom!, "390px: notice to the first Decide row").toBeLessThanOrEqual(24);
    expect(m.scrollWidth).toBeLessThanOrEqual(m.innerWidth);
    // The rail's schedule is below the queue's first line, not beside it.
    const rail = await page.getByRole("region", { name: "Schedule" }).boundingBox();
    expect(rail!.y).toBeGreaterThan(m.firstTop!);
    expect(rail!.x).toBeLessThan(40);
  });
});
