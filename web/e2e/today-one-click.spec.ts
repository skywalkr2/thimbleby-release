// One click on a reviewed change reads only what it changed (the batch is looked over and kept in Handled, design 7.7): from the click to the screen being ready again, the page saves once and
// reads again only the screens that show what was written, fewer than 11 reads (the brief is read in two forms). Each read Today makes after a Keep shows
// something a Keep can change (the queue, the counts, the brief, the browser-notice count, Handled for you's count); a lower
// bar left some of them stale. The time the review took is recorded as its own small write, which may fall in the window or
// not; it is not a read and is left out of the count. The requests are printed.
import { expect } from "@playwright/test";
import { test } from "./test";
import { openScreen, screenReady } from "./open-screen";

// The This week card (S-0762) reads the Monday form of the brief on every day: a second brief read a Keep can change.
const MOST_READS = 11;
const REVIEW_TIME = "POST /api/quality/review-time";

test("Keeping a reviewed change makes fewer than 11 reads", async ({ page }) => {
  // A batch that needs no decision is Handled's, not a line of Today (design 7.7): it is looked over and kept there, where
  // its items open in a sheet with Keep at the end.
  await openScreen(page, "work/handled");
  const batches = page.locator("[data-handled-batches] li[data-row]");
  const row = batches.first();
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: /^Look over/ }).click();
  const sheet = page.locator("[data-handled-batch-sheet]");
  await expect(sheet).toBeVisible();
  const keep = sheet.getByRole("button", { name: /^Keep (it|all \d+)$/ }).last();
  const made: string[] = [];
  page.on("request", (request) => {
    if (new URL(request.url()).pathname.includes("/api/")) made.push(`${request.method()} ${new URL(request.url()).pathname}`);
  });
  const before = await batches.count();
  await keep.click();
  await expect(batches).toHaveCount(before - 1);
  await screenReady(page);
  console.log(`requests after one click on Handled: ${made.length}\n  ${made.join("\n  ")}`);
  expect(made.filter((r) => r.startsWith("POST") && r !== REVIEW_TIME)).toEqual(["POST /api/changesets/confirm"]);
  expect(made.filter((r) => r.startsWith("GET")).length).toBeLessThan(MOST_READS);
});
