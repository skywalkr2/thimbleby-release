// Today's right column and queue (the UI/UX review of build 63, batch U5: M1, S1, S2): the week's goals are in the right column, under
// the schedule, on any day when the week has them (the real routes, a confirmed week), and several stale to-dos are one row that says
// the fact once. The goals are taken out again after the test, because the server's week is shared with the other scenarios.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";

const GOALS = ["Approve the back-cover copy", "Approve the cover proof", "Book the print run"];
const base = { untrusted: false, unpriced: 0, actions: [] as string[], questions: [] as string[], outcome: {}, count: 1 };
const stale = (n: number, days: number) => ({ ...base, key: `stale:A-${n}`, group: "review", kind: "stale", actions: [`A-${n}`], waiting_days: days, subject: `Tidy the proofs, round ${n}`, choices: ["keep", "drop", "snooze"] });

test.describe("Today's right column and queue, batch U5", () => {
  test("the week's goals are in the right column under the schedule on an ordinary day, from the real routes", async ({ page, request }) => {
    // A save names the confirmed goals it replaces, so what the week holds now is read first.
    const before = (await (await request.get("api/brief?form=monday")).json()).goals;
    const kept = await request.put("api/brief/goals", { data: { goals: GOALS, seen: before?.confirmed ? before.goals : [] } });
    expect(kept.ok()).toBe(true);
    try {
      // An ordinary day whatever today is: on the weekly briefing's day the Monday form takes the goals' place, so the
      // brief due now is asked for as the morning brief, which the server answers as on any other day.
      await page.route(/\/api\/brief$/, (route) => route.continue({ url: `${route.request().url()}?form=morning` }));
      await page.setViewportSize({ width: 1440, height: 900 });
      await openScreen(page, "today");
      const goals = page.locator('[data-today-rail] [data-col="this-week"]');
      await expect(goals).toBeVisible();
      // They are one line, which opens in place.
      await goals.locator('h2 button[aria-expanded="false"]').click();
      for (const goal of GOALS) await expect(goals.getByText(goal)).toBeVisible();
      const schedule = (await page.locator('[data-today-rail] [data-col="schedule"]').boundingBox())!;
      expect((await goals.boundingBox())!.y).toBeGreaterThanOrEqual(schedule.y + schedule.height);
    } finally {
      await request.put("api/brief/goals", { data: { goals: [], seen: GOALS } });
    }
  });

  async function serveStale(page: Page, lines: unknown[]) {
    await page.route("**/api/today/queue", (route) => route.fulfill({ json: lines }));
  }

  test("two stale to-dos are one row that says the fact once", async ({ page }) => {
    await serveStale(page, [stale(1, 42), stale(2, 35)]);
    await page.setViewportSize({ width: 1440, height: 900 });
    await openScreen(page, "today");
    const rows = page.locator('[data-queue-line="stale"]');
    await expect(rows).toHaveCount(1);
    await expect(rows).toContainText("2 to-dos untouched, the longest for 42 days");
    await expect(page.getByText(/Decide whether you are still doing/)).toHaveCount(0);
    await expect(page.getByText(/The longest has gone/)).toHaveCount(0);
  });

  test("one stale to-do keeps its own row and choices", async ({ page }) => {
    await serveStale(page, [stale(1, 42)]);
    await page.setViewportSize({ width: 1440, height: 900 });
    await openScreen(page, "today");
    const row = page.locator('[data-queue-line="stale"]');
    await expect(row).toContainText("Decide whether you are still doing: Tidy the proofs, round 1");
    await expect(row.getByRole("button", { name: "Keep it" })).toBeVisible();
  });
});
