// Today's brief card (design 7.7, "The brief card"; S-3169), in a browser on four served days: it reads down in one column whose days
// share an edge, nothing in it is wider than its room, the goals are on Today once, the week's briefing fits the first screen with one
// filled button on it, and a to-do finished while the card is read is marked in its place. Pictures only when a capture folder is given
// (SHOT_DIR).
import { expect, type Page } from "@playwright/test";
import { serverDay, test } from "./test";
import { checkAccessibility } from "./journey-helpers";
import { openScreen, PAGE_LOAD } from "./open-screen";
import { laidOut, overflow, tooWide } from "./overflow";
import { CLOSED_LATER, DAYS, GOALS, serveDay, withAsked } from "./today-brief-days";

const card = (page: Page) => page.locator("[data-today-center] [data-brief]");
const open = async (page: Page) => {
  await openScreen(page, "today");
  await expect(card(page)).toBeVisible(PAGE_LOAD);
};
/** On a phone the card is its title until it is unfolded. */
const unfold = async (page: Page) => {
  const toggle = card(page).locator('h2 button[aria-expanded="false"]');
  if ((await toggle.count()) > 0) await toggle.click();
};

/** What the card measures: its width, its sentence's and its gap's lines, and where each line's words and day start. The week's
 *  goals are a list with bullets, set in on purpose. */
const measure = (page: Page) =>
  card(page).evaluate((el) => {
    const lines = (node: Element | null) => (node ? Math.round(node.getBoundingClientRect().height / parseFloat(getComputedStyle(node).lineHeight)) : 0);
    const left = (node: Element) => Math.round(node.getBoundingClientRect().left * 10) / 10;
    return {
      width: el.getBoundingClientRect().width,
      sentence: lines(el.querySelector("[data-brief-sentence] > :first-child")),
      gap: lines(el.querySelector("[data-brief-gap] span")),
      days: [...new Set(Array.from(el.querySelectorAll("[data-section] li [data-line-meta]")).map((x) => left(x.parentElement as Element)))],
      words: [...new Set(Array.from(el.querySelectorAll("[data-section] li[data-line] > :first-child")).map(left))],
      text: el.textContent ?? "",
    };
  });

test.describe("Today's brief card", () => {
  let today = "";
  test.beforeEach(async ({ baseURL }) => {
    today = await serverDay(baseURL);
  });

  for (const kind of DAYS) {
    test(`${kind}: from 320 to 2560 nothing scrolls sideways, the days share one edge, and the sentence and the gap keep their lines`, async ({ page }) => {
      test.setTimeout(120_000);
      await serveDay(page, kind, today);
      await page.setViewportSize({ width: 1440, height: 900 });
      await open(page);
      const seen = new Set<string>();
      for (const width of [320, 390, 600, 768, 900, 1024, 1280, 1440, 1720, 1980, 2560]) {
        await page.setViewportSize({ width, height: 900 });
        await unfold(page);
        await laidOut(page);
        const wide = await overflow(page);
        expect(tooWide(wide), `${width}: ${JSON.stringify(wide)}`).toBe(false);
        const found = await measure(page);
        expect(found.text, `${width}`).not.toContain("…");
        expect(found.words.length, `${width}: the words start at ${found.words.join(", ")}`).toBeLessThanOrEqual(1);
        if (found.width < 600) {
          seen.add("narrow");
          continue;
        }
        seen.add("wide");
        expect(found.sentence, `${width}: the sentence's lines`).toBeLessThanOrEqual(3);
        expect(found.gap, `${width}: the gap's lines`).toBeLessThanOrEqual(1);
        expect(found.days.length, `${width}: the days start at ${found.days.join(", ")}`).toBeLessThanOrEqual(1);
      }
      expect([...seen].sort()).toEqual(["narrow", "wide"]);
    });

    test(`${kind}: each of the week's goals is on Today once, with one way to change them`, async ({ page }) => {
      await serveDay(page, kind, today);
      await page.setViewportSize({ width: 1440, height: 900 });
      await open(page);
      const folded = page.locator('[data-today-rail] [data-col="this-week"] h2 button[aria-expanded="false"]');
      if (kind === "monday") await expect(folded).toHaveCount(0);
      else await folded.click();
      for (const goal of GOALS) await expect(page.getByText(goal, { exact: true })).toHaveCount(1);
      await expect(page.getByRole("button", { name: "Change", exact: true })).toHaveCount(1);
    });
  }

  test("a to-do finished while the card is read is marked in its place, nothing under it moves, and it is gone when Today is opened again", async ({ page }) => {
    const state = await serveDay(page, "day", today);
    const without = state.brief;
    state.brief = withAsked(without);
    // The live stream says hello and ends, so it connects again every few seconds, and each time the page asks for what is new.
    await page.route("**/api/events", (route) => route.fulfill({ status: 200, contentType: "text/event-stream", body: "event: hello\ndata: {}\n\n" }));
    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page);
    const sentence = card(page).locator("[data-brief-sentence]");
    await expect(sentence).toContainText(CLOSED_LATER.words);
    const top = () => card(page).locator("[data-brief-groups]").evaluate((el) => el.getBoundingClientRect().top + window.scrollY);
    const before = await top();
    const size = await card(page).evaluate((el) => el.getBoundingClientRect().height);
    // Finished elsewhere: the server's brief has the line no more.
    state.closed = { [CLOSED_LATER.todo]: "done" };
    state.brief = { ...without, revision: "r2" };
    await expect(sentence.locator("[data-over-mark]")).toHaveText("Done", PAGE_LOAD);
    await expect(sentence).toContainText(CLOSED_LATER.words);
    expect(await top()).toBe(before);
    expect(await card(page).evaluate((el) => el.getBoundingClientRect().height)).toBe(size);
    if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/closed-1440x900.png` });
    await checkAccessibility(page);
    await page.reload();
    await expect(sentence).toBeVisible(PAGE_LOAD);
    await expect(card(page)).not.toContainText("the room for the proof review");
  });

  test("a line is pressed anywhere along it, by its day too, and the gap opens the full briefing", async ({ page }) => {
    await serveDay(page, "day", today);
    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page);
    const row = card(page).locator('[data-line="prepare:EVT-1"]');
    const box = (await row.boundingBox())!;
    expect(box.height).toBeGreaterThanOrEqual(24);
    // A line of one row of words is as high as its row and the room around it, whatever it opens.
    const one = card(page).locator('[data-line="fact:FACT-2"]');
    expect((await one.boundingBox())!.height).toBe(30);
    // A row's own button makes it no higher.
    const offered = card(page).locator('[data-line="remind:ACT-7"]');
    await expect(offered.getByRole("button", { name: "Remind me" })).toBeVisible();
    expect((await offered.boundingBox())!.height).toBe(30);
    await page.mouse.click(box.x + box.width - 4, box.y + box.height / 2);
    await expect.poll(() => page.evaluate(() => window.location.hash)).toContain("EVT-1");
    await openScreen(page, "today");
    await card(page).getByRole("button", { name: "Not up to date: 2 of 5 sources" }).click();
    await expect.poll(() => page.evaluate(() => window.location.hash)).toBe("#briefing/morning");
  });

  test("the week's briefing ends above 760 on a 1440 by 900 screen, with one filled button on the page", async ({ page }) => {
    await serveDay(page, "monday", today);
    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page);
    await expect(card(page).locator("[data-section=week] li")).toHaveCount(5);
    const heights = await card(page).locator("[data-section=week] li").evaluateAll((all) => all.map((li) => li.getBoundingClientRect().height));
    expect(new Set(heights).size, `a day, its time and its side stand on one line: ${heights.join(", ")}`).toBe(1);
    const bottom = await card(page).evaluate((el) => el.getBoundingClientRect().bottom + window.scrollY);
    expect(bottom).toBeLessThan(760);
    await expect(page.locator('[data-weight="filled"]:visible')).toHaveCount(1);
    await checkAccessibility(page);
  });

  if (process.env.SHOT_DIR)
    for (const kind of DAYS)
      test(`pictures: ${kind}`, async ({ page }) => {
        await serveDay(page, kind, today);
        for (const [width, height] of [[1980, 1100], [1440, 900], [1280, 720], [900, 800]]) {
          await page.setViewportSize({ width, height });
          await open(page);
          await expect(page.locator("[data-today-rail][data-settled]")).toBeVisible();
          await page.screenshot({ path: `${process.env.SHOT_DIR}/${kind}-${width}x${height}.png` });
          if (kind === "monday" && width === 1440) {
            await page.emulateMedia({ colorScheme: "dark" });
            await page.screenshot({ path: `${process.env.SHOT_DIR}/${kind}-night-${width}x${height}.png` });
            await page.emulateMedia({ colorScheme: null });
          }
          if (kind !== "day" || width !== 1440) continue;
          await card(page).getByRole("button", { name: /^Show \d+ more$/ }).click();
          await page.screenshot({ path: `${process.env.SHOT_DIR}/${kind}-open-${width}x${height}.png` });
        }
      });
});
