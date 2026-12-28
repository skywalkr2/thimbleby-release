// The header and the sheets over the page, in WebKit and in Chromium, with a scroll bar that takes room (S-2809, S-2804, S-2783).
import { expect, type Page } from "@playwright/test";
import { openScreen } from "./open-screen";
import { test } from "./test";
import { panelFaults, showBars } from "./walk-faults";
import { laidOut } from "./overflow";

const BAR = 16;

/** The colors drawn at some points of the window, read from a picture of it. */
async function colors(page: Page, points: Array<[number, number]>): Promise<string[]> {
  const shot = (await page.screenshot({ scale: "css" })).toString("base64");
  return page.evaluate(
    async ([data, at]) => {
      const picture = await createImageBitmap(new Blob([Uint8Array.from(atob(data as string), (c) => c.charCodeAt(0))], { type: "image/png" }));
      const canvas = document.createElement("canvas");
      [canvas.width, canvas.height] = [picture.width, picture.height];
      const drawn = canvas.getContext("2d")!;
      drawn.drawImage(picture, 0, 0);
      return (at as Array<[number, number]>).map(([x, y]) => [...drawn.getImageData(x, y, 1, 1).data.slice(0, 3)].join(","));
    },
    [shot, points] as const,
  );
}
/** How far apart two colors are, in steps of the most different of the three parts. */
const apart = (a: string, b: string) => Math.max(...a.split(",").map((v, i) => Math.abs(Number(v) - Number(b.split(",")[i]))));

/** Where the parts of the page behind stand once a frame is drawn: the room for a bar that came or went is made before the next frame, so
 * between two frames the page stands where nobody sees it. */
const places = async (page: Page) => {
  await settled(page);
  return page.evaluate(() =>
    ["header[class] [data-header-ask]", "[data-status]", "main h1", "main [data-columns] > *", "nav[aria-label] a"].map((s) => {
      const r = document.querySelector(s)?.getBoundingClientRect();
      return r ? `${s} ${r.left.toFixed(1)} ${r.width.toFixed(1)}` : s;
    }),
  );
};

const settled = (page: Page) => page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));

const panel = "[data-header-ask] > div:last-child";

test("the search's panel is seen whole at every width, under a header no wider than the window (S-2809)", async ({ page }) => {
  test.setTimeout(180_000);
  await showBars(page, BAR);
  const found: string[] = [];
  for (const width of [1440, 1280, 1100, 1000, 900, 780, 640, 390]) {
    await page.setViewportSize({ width, height: 860 });
    await openScreen(page, "records/projects");
    const field = page.locator("[data-search-field]:visible");
    if (!(await field.count())) await page.getByRole("banner").getByRole("button", { name: /search/i }).first().click();
    for (const words of ["Order part", "When does the cover go out?"]) {
      await field.first().fill(words);
      const ask = page.getByRole("button", { name: /^Ask .* about/ }).first();
      await expect(ask, `${width}px`).toBeVisible();
      // What drops down holds the row that asks; on a phone it stands in the strip under the header.
      const drops = await ask.evaluate((row) => {
        const field = document.querySelector<HTMLElement>("[data-search-field]:focus")!;
        let up: HTMLElement = row as HTMLElement;
        while (up.parentElement && !up.parentElement.contains(field)) up = up.parentElement;
        up.setAttribute("data-dropped", "");
        return up.getBoundingClientRect().height;
      });
      expect(drops).toBeGreaterThan(60);
      found.push(...(await panelFaults(page, "[data-dropped]")).map((f) => `${width}px, "${words}": ${f}`));
    }
    const over = await page.evaluate(() => {
      const head = document.querySelector("header")!;
      return Math.max(head.getBoundingClientRect().right, ...[...head.children].map((c) => c.getBoundingClientRect().right)) - document.documentElement.clientWidth;
    });
    if (over > 0.5) found.push(`${width}px: the header is ${over}px wider than the window`);
  }
  expect(found).toEqual([]);
});

test("Enter on a question asks it and shows it sent, and Enter on a search that found something opens the first result (S-2809)", async ({ page }) => {
  await showBars(page, BAR);
  await page.setViewportSize({ width: 1280, height: 860 });
  await openScreen(page, "today");
  const field = page.locator("[data-search-field]").first();
  await field.fill("Spring plant");
  await expect(page.locator(panel).getByRole("button", { name: /Spring plant sale/ })).toBeVisible();
  await field.press("Enter");
  await expect(page.getByRole("heading", { level: 1, name: "Spring plant sale" })).toBeVisible();
  await openScreen(page, "today");
  await field.fill("When does the plant sale open?");
  const asked = page.waitForRequest((r) => r.method() === "POST" && /\/api\/ask/.test(r.url()));
  await field.press("Enter");
  const pane = page.locator("[data-ask-pane], [role=dialog]").filter({ hasText: "When does the plant sale open?" }).first();
  await expect(pane).toBeVisible();
  expect((await asked).postData()).toContain("When does the plant sale open?");
});

for (const scheme of ["light", "dark"] as const)
  test(`from 768px the header's color and line reach the window's edge, and nothing moves when the page starts to scroll, ${scheme} (S-2804)`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await showBars(page, BAR);
    const found: string[] = [];
    await page.setViewportSize({ width: 1280, height: 1800 });
    await openScreen(page, "records/projects");
    for (const width of [768, 1000, 1280, 1500]) {
      await page.setViewportSize({ width, height: 1800 });
      await laidOut(page);
      await settled(page);
      const [client, high, body] = await page.evaluate(() => [document.documentElement.clientWidth, document.querySelector("header")!.getBoundingClientRect().height, document.querySelector("main")!.getBoundingClientRect().right] as const);
      expect(client, `${width}px: a page with no scroll bar`).toBe(width);
      expect(body, `${width}px: the bar's room is kept`).toBeLessThanOrEqual(width - BAR);
      // The header's room at its right end, then the room of the bar: the same color all the way down to the line, the line, the page.
      const downs = [2, Math.round(high / 2), high - 3, high - 1, high + 6];
      const inside = await colors(page, downs.map((y) => [width - BAR - 4, y]));
      const edge = await colors(page, downs.map((y) => [width - 3, y]));
      for (const [i, y] of downs.entries()) if (apart(inside[i], edge[i]) > 1) found.push(`${width}px, ${y}px down: ${edge[i]} at the edge beside ${inside[i]}`);
      if (apart(inside[3], inside[1]) === 0) found.push(`${width}px: no line under the header`);
      const still = await places(page);
      // Something opened on the page makes it longer than the window.
      await page.evaluate(() => {
        const more = document.createElement("div");
        more.style.height = "3000px";
        more.id = "more";
        document.querySelector("main")!.append(more);
      });
      await settled(page);
      expect(await page.evaluate(() => document.documentElement.clientWidth), `${width}px: the bar is drawn`).toBe(width - BAR);
      const scrolling = await places(page);
      if (still.join() !== scrolling.join()) found.push(`${width}px: ${still.join(" | ")} became ${scrolling.join(" | ")}`);
      await page.evaluate(() => document.getElementById("more")!.remove());
    }
    expect(found).toEqual([]);
  });

for (const [what, height] of [["a page that scrolls", 860], ["a page with no scroll bar", 2600]] as const)
  test(`an open sheet over Today shades the window up to its edge and nothing behind it moves, over ${what} (S-2783)`, async ({ page }) => {
    test.setTimeout(180_000);
    await showBars(page, BAR);
    // A line whose detail opens as the review's own sheet, in a window with one column.
    await page.route("**/api/today/queue", async (route) => {
      const response = await route.fetch();
      const lines = (await response.json()) as Array<Record<string, unknown>>;
      await route.fulfill({ response, json: [{ ...lines[0], key: "batches:made", kind: "batches", group: "review" }, ...lines] });
    });
    const found: string[] = [];
    const look = async (width: number, open: () => Promise<void>, sheet: string) => {
      await page.setViewportSize({ width, height });
      await openScreen(page, "today");
      await expect(page.locator("[data-line-key]").first()).toBeVisible();
      const before = await places(page);
      // A point of the header, and one of the page beside the menu, each on its own ground; the edge has the same two grounds.
      const points: Array<[number, number]> = [[8, 4], [width - 3, 4], [70, height - 8], [width - 3, height - 8]];
      const bare = await colors(page, points);
      await open();
      await expect(page.locator(sheet)).toBeVisible();
      await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished.catch(() => undefined))));
      const during = await places(page);
      if (before.join() !== during.join()) found.push(`${width}px ${sheet} opened: ${before.join(" | ")} became ${during.join(" | ")}`);
      const shaded = await colors(page, points);
      // The shade is a part of the page and covers it from edge to edge; the sheet stands at the edge itself.
      const [shade, frame] = await page.evaluate((s) => {
        const el = document.querySelector(s)!;
        const over = el.closest<HTMLElement>("[class*=overlay]")!;
        const inner = el.querySelector("[data-modal-open], aside") ?? el;
        return [over.getBoundingClientRect().right, Math.round(inner.getBoundingClientRect().right)] as const;
      }, sheet);
      if (shade !== width) found.push(`${width}px ${sheet}: the shade ends at ${shade}`);
      if (Math.abs(frame - width) > 1) found.push(`${width}px ${sheet}: the sheet ends at ${frame}`);
      if (apart(shaded[0], bare[0]) < 10 || apart(shaded[2], bare[2]) < 10) found.push(`${width}px ${sheet}: the page is not shaded`);
      if (apart(shaded[1], bare[1]) > 0 && apart(shaded[1], bare[3]) === 0) found.push(`${width}px ${sheet}: a strip of the page at the edge`);
      await page.keyboard.press("Escape");
      await expect(page.locator(sheet)).toHaveCount(0);
      const after = await places(page);
      if (before.join() !== after.join()) found.push(`${width}px ${sheet} closed: ${before.join(" | ")} became ${after.join(" | ")}`);
    };
    for (const width of [1280, 900, 780]) await look(width, () => page.getByRole("banner").getByRole("button", { name: "Hand something in" }).click(), "[role=dialog]");
    for (const width of [900, 780]) await look(width, () => page.locator('[data-line-key="batches:made"] [data-key="primary"]').click(), "[data-review-sheet]");
    expect(found).toEqual([]);
  });
