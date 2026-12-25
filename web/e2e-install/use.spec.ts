// One real use of the built app's page: it opens signed in, draws the person's to-do and takes the press that marks it
// done. The app is already running (FRESH_INSTALL_URL, FRESH_INSTALL_TOKEN) with the to-do in USE_CHECK_TODO on its list;
// `deploy/desktop/build_support/use_check.py` runs this, then asks the app itself whether the press changed anything.
import { expect, test } from "@playwright/test";

const todo = process.env.USE_CHECK_TODO ?? "";
const DRAWN = { timeout: 45_000 };

test("a page of the built app draws the person's to-do and marks it done with one press", async ({ page }, info) => {
  test.setTimeout(90_000);
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(error.message));
  await page.goto(`./?token=${process.env.FRESH_INSTALL_TOKEN ?? ""}#work/open`);
  const tick = page.getByRole("main").getByRole("button", { name: `Mark done: ${todo}`, exact: true });
  await expect(tick, `the page draws the to-do (page errors: ${problems.join("; ") || "none"})`).toBeVisible(DRAWN);
  const answered = page.waitForResponse((r) => r.request().method() === "POST" && r.url().includes("/api/actions/"), DRAWN);
  await tick.click();
  expect((await answered).status()).toBeLessThan(400);
  await expect(page.getByRole("button", { name: `Undo: ${todo}` })).toBeVisible(DRAWN);
  await page.screenshot({ path: info.outputPath("marked-done.png") });
  expect(problems).toEqual([]);
});
