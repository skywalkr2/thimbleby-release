// What changed with titles that wrap to two lines: every row takes the height of its own content, so no row draws over the
// one before it, and the heading of the open change sits inside its side panel. The history is served from here, so the
// titles are the length the check needs and nothing else in the workspace matters.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";

const LOADED = { timeout: 20_000 };
// A row's title is cut to its first words (design 7.7, "Titles are short"), so a title only takes a second line when its words are long
// ones: seven long words fill more than the width of the list at both widths.
const LONG = "Extraordinarily comprehensive internationalization documentation reorganization recommendations considerations implementations";

/** A change the assistant stopped on, titled by a note with a long topic: its row has a two-line title and a meta line. */
const change = (n: number) => ({
  id: `REQ-${n}`,
  version: 1,
  state: "failed",
  created_at: "2026-10-30T09:00:00Z",
  dismissed: false,
  first_go: false,
  stage_task: false,
  refused: false,
  changeset: null,
  note: null,
  source: null,
  source_title: null,
  waiting: null,
  title: { kind: "note", topic: `${LONG} (${n})` },
});

async function serveHistory(page: Page) {
  await page.route("**/api/changes", (route) => route.fulfill({ json: Array.from({ length: 12 }, (_, i) => change(i + 1)) }));
}

for (const width of [1280, 600]) {
  test(`What changed: rows with a two-line title do not overlap, at ${width}px`, async ({ page }) => {
    await serveHistory(page);
    await page.setViewportSize({ width, height: 800 });
    await page.goto("?token=e2e-token");
    await page.evaluate(() => {
      window.location.hash = "work/changed";
    });
    await expect(page.getByRole("heading", { level: 2, name: "What changed" })).toBeVisible(LOADED);
    const lists = page.locator("ol").filter({ has: page.locator("[data-row]") }).first();
    await expect(lists.locator("> [data-row]")).toHaveCount(12, LOADED);
    const rows = await lists.locator("> [data-row]").evaluateAll((els) =>
      els.map((e) => {
        const r = e.getBoundingClientRect();
        const title = e.querySelector("[id^='t-']")?.getBoundingClientRect();
        const meta = [...e.querySelectorAll("p")].pop()?.getBoundingClientRect();
        return { top: r.top, bottom: r.bottom, titleHeight: title?.height ?? 0, metaBottom: meta?.bottom ?? 0 };
      }),
    );
    // The title really wraps to more than one line, or the check proves nothing.
    expect(rows[0].titleHeight).toBeGreaterThan(30);
    for (let i = 1; i < rows.length; i++) {
      expect(rows[i].top, `row ${i + 1} starts below row ${i}`).toBeGreaterThanOrEqual(rows[i - 1].bottom - 0.5);
    }
    // Each row is tall enough to hold its own last line.
    for (const row of rows) expect(row.bottom).toBeGreaterThanOrEqual(row.metaBottom - 0.5);
  });
}

test("What changed: the open change's heading sits inside its side panel, also once the page is scrolled", async ({ page }) => {
  await serveHistory(page);
  await page.setViewportSize({ width: 1280, height: 700 });
  await page.goto("?token=e2e-token");
  await page.evaluate(() => {
    window.location.hash = "work/changed";
  });
  const pane = page.locator("[data-detail-pane]");
  await expect(pane).toBeVisible(LOADED);
  const heading = pane.getByRole("heading", { level: 2 }).first();
  await expect(heading).toBeVisible(LOADED);
  const inside = async () => {
    const p = (await pane.boundingBox())!;
    const h = (await heading.boundingBox())!;
    expect(h.height).toBeGreaterThan(30);
    expect(h.y).toBeGreaterThanOrEqual(p.y);
    expect(h.y + h.height).toBeLessThanOrEqual(p.y + p.height);
    // Nothing else (the page's header) is drawn over the heading's first line.
    const top = await heading.evaluate((el) => {
      const r = el.getBoundingClientRect();
      const hit = document.elementFromPoint(r.left + 4, r.top + 4);
      return hit !== null && el.contains(hit);
    });
    expect(top, "the heading's top is not covered").toBe(true);
  };
  await inside();
  await page.mouse.move(400, 400);
  await page.mouse.wheel(0, 300);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(100);
  await inside();
});

test("What changed lists no work in progress: no group for it and no row of it, while the assistant has something started (S-0678)", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  const auth = { Authorization: "Bearer e2e-token" };
  // Something handed in is started work, the assistant's own or the person's, until it finishes.
  const handed = await page.request.post("api/handin", { headers: auth, data: { note: `Check the proof copies before the phone review (${Date.now()}).` } });
  expect(handed.ok(), await handed.text()).toBe(true);
  const listed = page.waitForResponse((r) => r.url().endsWith("/api/changes") && r.ok());
  await page.goto("?token=e2e-token");
  await page.evaluate(() => {
    window.location.hash = "work/changed";
  });
  await expect(page.getByRole("heading", { level: 2, name: "What changed" })).toBeVisible(LOADED);
  const rows = (await (await listed).json()) as Array<{ state: string; cause: unknown; dismissed: boolean }>;
  for (const row of rows) {
    expect(row.dismissed || !["queued", "running"].includes(row.state), "the list holds no work in progress, whatever it waits for").toBe(true);
  }
  await expect(page.getByRole("heading", { level: 3, name: /^With / })).toHaveCount(0);
  await expect(page.locator("main")).not.toContainText("Learning from a correction");
});

// At 1100px with the menu open wide the panel lies over the list; at the others it stands beside it.
for (const [width, mode] of [[1440, "beside"], [1200, "beside"], [1100, "overlay"]] as const) {
  test(`the panel stays in view beside a long list and scrolls by itself, at ${width}px (S-2949)`, async ({ page }) => {
    const long = Array.from({ length: 90 }, (_, i) => `Reason ${i + 1} is written out here in full.`).join(" ");
    await page.route("**/api/changes", (route) => route.fulfill({ json: Array.from({ length: 25 }, (_, i) => ({ ...change(i + 1), waiting: long })) }));
    await page.setViewportSize({ width, height: 700 });
    await page.goto("?token=e2e-token");
    await page.evaluate(() => {
      window.location.hash = "work/changed";
    });
    const rows = page.locator("[data-row-list]:not([data-detail]) > li[data-row]");
    await expect(rows).toHaveCount(25, LOADED);
    const pane = page.locator("[data-detail-pane]");
    const choose = async (n: number) => {
      await rows.nth(n).scrollIntoViewIfNeeded();
      await rows.nth(n).locator("[id^='t-']").first().click({ position: { x: 4, y: 4 } });
      await expect(pane.getByRole("heading", { level: 2 })).toContainText(`(${n + 1})`);
    };
    /** Where the chosen row stands in the window: what comes in above the list later moves the page, never the row. */
    const rowTop = () => rows.nth(18).evaluate((el) => Math.round(el.getBoundingClientRect().top));
    /** Where the panel, its title and what scrolls in it stand in the window. */
    const measure = () =>
      pane.evaluate((el) => {
        const box = el.getBoundingClientRect();
        const body = Array.from(el.children).find((c) => getComputedStyle(c).overflowY === "auto") as HTMLElement | undefined;
        const header = document.querySelector("header")!.getBoundingClientRect();
        return {
          mode: el.closest("[data-split]")?.getAttribute("data-pane"),
          top: Math.round(box.top),
          bottom: Math.round(box.bottom),
          header: Math.round(header.bottom),
          title: Math.round(el.querySelector("h2")!.getBoundingClientRect().top),
          scrolled: body?.scrollTop ?? -1,
          more: body ? body.scrollHeight - body.clientHeight : -1,
          page: Math.round(window.scrollY),
          window: window.innerHeight,
          sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        };
      });
    if (mode === "overlay") {
      await page.getByRole("button", { name: "Keep the side menu open" }).click();
    }
    await choose(18);
    // What stands above the list can still come in after the rows: measure once the page has stopped growing.
    let grown = -1;
    await expect
      .poll(async () => {
        const before = grown;
        grown = await page.evaluate(() => document.documentElement.scrollHeight + window.scrollY);
        return grown === before;
      }, { intervals: [150, 250, 250] })
      .toBe(true);
    const opened = await measure();
    console.log(`measured the panel at ${width}px: ${JSON.stringify(opened)}`);
    expect(opened.mode).toBe(mode);
    expect(opened.page, "the list was scrolled, or this proves nothing").toBeGreaterThan(500);
    expect(opened.more, "the panel holds more than the window shows").toBeGreaterThan(300);
    expect(opened.top).toBeGreaterThanOrEqual(opened.header);
    expect(opened.bottom).toBeLessThanOrEqual(opened.window);
    expect(opened.scrolled).toBe(0);
    expect(opened.sideways).toBeLessThanOrEqual(0);
    // The wheel over the panel moves what is in it to its end, and neither the title nor the page behind it.
    const row = await rowTop();
    const box = (await pane.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, opened.more);
    await expect.poll(async () => (await measure()).scrolled).toBeGreaterThan(opened.more - 5);
    const ended = await measure();
    expect(Math.abs((await rowTop()) - row), "the list behind the panel stayed where it was").toBeLessThanOrEqual(1);
    expect(ended.title).toBe(opened.title);
    // Another row starts at its top again, though the last one was read to its end.
    await choose(20);
    const next = await measure();
    expect(next.scrolled).toBe(0);
    expect(next.top).toBeGreaterThanOrEqual(next.header);
    expect(next.bottom).toBeLessThanOrEqual(next.window);
  });
}
