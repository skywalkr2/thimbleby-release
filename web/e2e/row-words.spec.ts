// A Today row with a wide button can be read whole (S-2525, design 7.7 and 7.14): when its words would get less than about half of
// it, the buttons go under them, and the title of something to decide is never cut. Rows with short buttons keep them beside the
// words. The line under the heading leaves no separator at the end of a line. The server is the demo's, whose held
// drop reached people, so its answer is the wide button; the test reads and never answers it.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";

const LOADED = { timeout: 20_000 };
const WIDE = "Drop it and draft a note to them";
const LONG = "Confirm the seating plan for the annual supporters' dinner with the hall and the two caterers before the printed cards are ordered";

/** The queue as the server gives it, with the held drop's to-do under a title of an ordinary long length. */
async function withLongTitle(page: Page): Promise<void> {
  await page.route("**/api/today/queue*", async (route) => {
    const answer = await route.fetch();
    const lines = (await answer.json()) as Array<{ kind: string; text?: string; held?: { ask?: string; item: string; told?: string[] } }>;
    const held = lines.find((l) => l.kind === "held" && l.held?.ask === "drop" && (l.held.told ?? []).length > 0);
    if (held?.held) {
      held.text = `Drop '${LONG}'`;
      held.held.item = LONG;
    }
    await route.fulfill({ response: answer, json: lines });
  });
}

interface Measured {
  row: number;
  height: number;
  words: number;
  cut: boolean;
  under: boolean;
  buttons: string[];
}

const rows = (page: Page) =>
  page.evaluate(() =>
    Array.from(document.querySelectorAll<HTMLElement>("[data-queue-line]"))
      .filter((r) => r.offsetWidth > 0 && r.querySelector("[data-row-title]"))
      .map((r) => {
        const title = r.querySelector<HTMLElement>("[data-row-title]")!;
        const words = title.firstElementChild instanceof HTMLDivElement ? title.firstElementChild : title;
        const buttons = Array.from(r.querySelectorAll<HTMLElement>('[data-key="primary"], [data-key="other"]')).filter((b) => b.offsetWidth > 0);
        const main = title.parentElement!.getBoundingClientRect();
        return {
          row: Math.round(r.getBoundingClientRect().width),
          height: Math.round(r.getBoundingClientRect().height),
          words: Math.round(main.width),
          cut: words.scrollHeight > words.clientHeight + 1,
          under: buttons.length > 0 && buttons.every((b) => b.getBoundingClientRect().top >= main.bottom - 1),
          buttons: buttons.map((b) => b.textContent ?? ""),
          title: words.innerText,
        };
      }),
  ) as Promise<Array<Measured & { title: string }>>;

for (const [width, height] of [
  [1280, 800],
  [1024, 768],
  [390, 844],
] as const) {
  test(`at ${width} by ${height} a row with a wide button shows its whole title, with at least half the row for its words`, async ({ page }, info) => {
    await page.setViewportSize({ width, height });
    await withLongTitle(page);
    await page.goto("?token=e2e-token");
    await expect(page.getByRole("button", { name: WIDE }).first()).toBeVisible(LOADED);
    const seen = await rows(page);
    await page.screenshot({ path: info.outputPath(`today-${width}.png`) });
    const wide = seen.find((r) => r.buttons.includes(WIDE))!;
    expect(wide.cut, "the title is whole").toBe(false);
    expect(wide.title).toContain(LONG);
    expect(wide.words, "the words get at least half the row").toBeGreaterThanOrEqual(wide.row / 2);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  });
}

test("the line under the heading goes from the count to what was done with one separator and no gap, and no line of it ends with a separator", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("?token=e2e-token");
  await expect(page.locator("[data-what-was-done] a")).toBeVisible(LOADED);
  await expect(page.locator("[data-what-was-done]").locator("xpath=..").locator("strong")).toBeVisible(LOADED);
  /** Each piece of text of the line as it is drawn: its words and its box. */
  const drawn = () =>
    page.evaluate(() => {
      const line = document.querySelector("[data-what-was-done]")!.parentElement!;
      const walk = document.createTreeWalker(line, NodeFilter.SHOW_TEXT);
      const pieces: Array<{ text: string; left: number; right: number; top: number }> = [];
      while (walk.nextNode()) {
        if (getComputedStyle(walk.currentNode.parentElement!).visibility === "hidden") continue;
        const text = walk.currentNode.textContent ?? "";
        for (let at = 0; at < text.length; at++) {
          if (!text[at].trim()) continue;
          const range = document.createRange();
          range.setStart(walk.currentNode, at);
          range.setEnd(walk.currentNode, at + 1);
          const box = range.getBoundingClientRect();
          if (box.width > 0) pieces.push({ text: text[at], left: box.left, right: box.right, top: Math.round(box.top) });
        }
      }
      const link = line.querySelector<HTMLElement>("[data-what-was-done] a")!.getBoundingClientRect();
      const count = line.querySelector<HTMLElement>("strong")!.getBoundingClientRect();
      return { pieces, gap: link.left - count.right, sameLine: Math.abs(link.top - count.top) < 4 };
    });
  const whole = await drawn();
  expect(whole.sameLine).toBe(true);
  expect(whole.gap, "one separator's room and no more").toBeLessThan(20);
  for (let width = 130; width <= 520; width += 10) {
    await page.evaluate((w) => {
      document.querySelector<HTMLElement>("[data-what-was-done]")!.parentElement!.style.maxWidth = `${w}px`;
    }, width);
    const { pieces } = await drawn();
    const dot = pieces.findIndex((p, i) => p.text === "·" && pieces[i + 1] && Math.abs(pieces[i + 1].top - p.top) > 4 && pieces.slice(i + 1).map((x) => x.text).join("").startsWith("What"));
    expect(dot, `${width}px: no separator is left at a line's end before what was done`).toBe(-1);
  }
});
