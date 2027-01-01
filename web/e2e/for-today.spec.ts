// The person's own to-dos for today (S-3223, S-3231, design 7.7), at a laptop and a phone width: a line for each that is due today or
// that somebody says can't wait, Done on the line with Undo, and past the first few one line that opens the rest under itself, each
// with its own Done. The server (`--for-today`) has nothing else on Today but setup; the test puts the to-dos there itself.
import { expect, type Page } from "@playwright/test";
import { checkAccessibility, collectProblems } from "./journey-helpers";
import { openScreen, PAGE_LOAD, screenReady } from "./open-screen";
import { laidOut, overflow, tooWide } from "./overflow";
import { test } from "./test";

interface Wanted {
  text: string;
  says?: string;
}

const LONG = "Send Osric Pell the corrected seating plan for the winter supper with the two tables by the window swapped and the list of who can't eat nuts";
/** How the long one's title starts: a title is cut at a word, and its whole words are in what opens. */
const LONG_STARTS = "Send Osric Pell the corrected seating plan";
const DUE: Wanted[] = [{ text: "Return the library books" }, { text: LONG }, { text: "Pay the window cleaner" }, { text: "Book the van for Saturday" }];
const URGENT: Wanted = { text: "Send the kitchen measurements to the joiner", says: "Dana Lark" };

/** Put these on Today, and look at it as somebody who opens the app does. */
async function today(page: Page, wanted: Wanted[]): Promise<void> {
  expect((await page.request.post("/__e2e/for-today", { data: wanted })).ok()).toBe(true);
  await openScreen(page, "today");
  await page.reload();
  await screenReady(page);
  // The page is whole: setup is the one part that stands there whatever the test put on Today.
  await expect(page.locator("main").getByRole("button", { name: /^(Set up|Continue setup)$/ }).first()).toBeVisible(PAGE_LOAD);
}

const lines = (page: Page) => page.locator('[data-queue-line="todo_now"]');
const lineOf = (page: Page, text: string) => lines(page).filter({ hasText: text });

async function noSidewaysScroll(page: Page, where: string): Promise<void> {
  await laidOut(page);
  const found = await overflow(page);
  expect(tooWide(found), `${where}: ${JSON.stringify(found)}`).toBe(false);
}

for (const width of [1440, 390]) {
  test(`to-dos for today have a line each, Done with Undo, and the rest open under one line, at ${width}px`, async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    await page.setViewportSize({ width, height: 900 });
    await today(page, [...DUE, URGENT]);
    // Three stand on their own and the rest are one line, whichever sort they are.
    await expect(lines(page)).toHaveCount(4, PAGE_LOAD);
    await expect(lineOf(page, DUE[0].text)).toContainText("Due today");
    await expect(lineOf(page, LONG_STARTS)).toBeVisible();
    await noSidewaysScroll(page, "closed");
    // Done on the line, and Undo.
    await lineOf(page, DUE[0].text).getByRole("button", { name: "Done", exact: true }).click();
    await expect(lineOf(page, DUE[0].text)).toHaveCount(0, PAGE_LOAD);
    await page.getByRole("button", { name: "Undo" }).first().click();
    await expect(lineOf(page, DUE[0].text)).toHaveCount(1, PAGE_LOAD);
    // The line for the rest opens them in place, each with who says so or that it is due, and its own Done.
    const rest = page.locator('[data-line-key="todo_now:more"]');
    await expect(rest).toContainText("2 more due today or that can’t wait");
    await rest.getByRole("button", { name: "Show them" }).click();
    await expect(rest.getByRole("listitem")).toHaveCount(2);
    const urgent = rest.getByRole("listitem").filter({ hasText: URGENT.text });
    await expect(urgent).toContainText("Dana Lark says it can’t wait");
    await noSidewaysScroll(page, "the rest opened");
    if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/today-five-opened-${width}-light.png` });
    await checkAccessibility(page);
    await urgent.getByRole("button", { name: `Mark done: ${URGENT.text}` }).click();
    await expect(page.locator('[data-line-key="todo_now:more"]')).toContainText("1 more due today", PAGE_LOAD);
    // A line of its own opens the to-do's details under itself.
    await lineOf(page, LONG_STARTS).locator('[id$="-title"]').click();
    await expect(lineOf(page, LONG_STARTS).locator("[data-inset]")).toBeVisible();
    await noSidewaysScroll(page, "a line opened");
    expect(problems).toEqual([]);
  });
}

test("Today with none, one, three and five such to-dos, light and dark", async ({ page }) => {
  test.setTimeout(120_000); // sixteen openings of Today, half a minute on an idle machine
  for (const [name, wanted, shown] of [
    ["none", [], 0],
    ["one", DUE.slice(0, 1), 1],
    ["three", [...DUE.slice(0, 2), URGENT], 3],
    ["five", [...DUE, URGENT], 4],
  ] as const) {
    for (const scheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 900 });
        await today(page, [...wanted]);
        await expect(lines(page)).toHaveCount(shown, PAGE_LOAD);
        await noSidewaysScroll(page, `${name}, ${scheme}, ${width}`);
        if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/today-${name}-${width}-${scheme}.png` });
      }
    }
  }
});
