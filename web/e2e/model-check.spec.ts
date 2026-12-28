// A test of a model costs real money, so it can be watched and stopped (design 6.20, S-2301). The server (`--priced-account`) has
// an account with a real price on an AI service played on this computer, which takes a moment over each answer: the test is
// started from the compare page, says how far it is and what it spent, and Stop ends it with the amount still shown.
import AxeBuilder from "@axe-core/playwright";
import { expect } from "@playwright/test";
import { test } from "./test";
import { laidOut } from "./overflow";

const SEEN = { timeout: 20_000 };
/** What one answer of the played service really costs, and longer than one takes (`priced_service`, tests/e2e_server.py). */
const ANSWER_USD = 0.006;
const LONGER_THAN_AN_ANSWER = 1_000;

test("a model check is started, says what it has spent, and is stopped with the amount still shown", async ({ page }) => {
  test.setTimeout(150_000);
  await page.setViewportSize({ width: 1200, height: 900 });
  await page.goto("?token=e2e-token#settings/ai-compare");
  // The only account with a service of its own is the priced one; the price is on the button before any press.
  const start = page.getByRole("button", { name: /^Test all \(at most \$/ });
  await expect(start).toBeEnabled({ timeout: 60_000 }); // the first screen a server opens; slow beside other work
  await start.click();
  // The estimate is above the amount to be asked about first, so it waits for the person's go.
  await page.getByRole("button", { name: "Test anyway" }).click();

  const running = page.locator("[data-measuring]");
  await expect(running).toContainText(/[1-9]\d* of \d+ done\. \$0\.\d+ spent\./, SEEN);
  const seen = await new AxeBuilder({ page }).include("[data-measuring]").analyze();
  expect(seen.violations).toEqual([]);

  await running.getByRole("button", { name: /^Stop testing Priced account/ }).click();
  const stopped = page.getByText(/^Priced account.+ didn't finish: .+ [1-9]\d* of \d+ done\. \$0\.\d+ spent\.$/);
  await expect(stopped).toBeVisible(SEEN);
  await expect(running).toHaveCount(0);

  // Nothing new is started after the stop. What was under way counts as its estimate until it ends, then as its real cost, so the
  // amount can go down once; the line then says what the finished runs really cost, and reads the same each time.
  const amounts = async () => ((await stopped.textContent()) ?? "").match(/(\d+) of \d+ done\. \$(\d+\.\d+) spent/)!.slice(1).map(Number);
  const [done] = await amounts();
  await page.waitForTimeout(LONGER_THAN_AN_ANSWER);
  await page.reload();
  await expect(stopped).toBeVisible(SEEN);
  const [doneThen, spentThen] = await amounts();
  expect(doneThen).toBeGreaterThanOrEqual(done);
  expect(spentThen).toBeCloseTo(doneThen * ANSWER_USD, 2);
  const said = await stopped.textContent();
  await page.reload();
  await expect(stopped).toHaveText(said ?? "", SEEN);

  // It fits a phone, with no sideways scroll.
  await page.setViewportSize({ width: 390, height: 800 });
  await laidOut(page);
  await expect(stopped).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
});
