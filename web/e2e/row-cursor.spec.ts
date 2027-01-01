// The row a person acts on in To-dos and Follow-ups: a to-do with no date keeps its place, struck through with its Undo, however it was
// ticked (S-1891), and the cursor goes to what replaced the row, never back to the top of the page (S-1894).
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen, PAGE_LOAD } from "./open-screen";

/** The row the cursor is on (its id), or what has it instead. */
const cursorOn = (page: Page) =>
  page.evaluate(() => document.activeElement?.closest("[data-cursor-row]")?.getAttribute("data-cursor-row") ?? document.activeElement?.tagName ?? "nothing");

/** A picture for a review of the change, only when a folder for them is named. */
async function shot(page: Page, name: string): Promise<void> {
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/${name}.png` });
}

test("a to-do with no date ticked by mouse, finger or key keeps its row with one Undo, the cursor on it, and Undo puts the cursor on the to-do", async ({ browser, baseURL }, info) => {
  test.setTimeout(120_000);
  const context = await browser.newContext({ baseURL, hasTouch: true, viewport: { width: 1280, height: 900 } });
  const page = await context.newPage();
  await openScreen(page, "work/open");
  // Each run's to-dos have names of their own: a run before it leaves its to-dos open.
  const run = `${info.repeatEachIndex + 1}${info.retry + 1}`;
  const ways = { mouse: `Book the small room ${run}`, finger: `Order more labels ${run}`, key: `Ask about the parking ${run}` };
  const add = page.getByRole("textbox", { name: "Add a to-do" });
  for (const text of Object.values(ways)) {
    await add.fill(text);
    await add.press("Enter");
    await expect(page.getByText(`Added: ${text}`)).toBeVisible(PAGE_LOAD);
  }
  // The to-dos with no date are the list's last group: its last page holds them when it has more than one.
  const next = page.getByRole("button", { name: "Next page" });
  while ((await next.count()) && (await next.isEnabled())) await next.click();
  const list = page.locator("[data-needs-rows]");
  /** The rows above one in the list, by id. */
  const above = async (id: string) => {
    const ids = await list.locator("> [data-cursor-row]").evaluateAll((rows) => rows.map((row) => row.getAttribute("data-cursor-row") ?? ""));
    expect(ids).toContain(id);
    return ids.slice(0, ids.indexOf(id));
  };
  for (const [how, text] of Object.entries(ways)) {
    const tick = list.getByRole("button", { name: `Mark done: ${text}`, exact: true });
    await expect(tick).toHaveCount(1, PAGE_LOAD);
    const id = await tick.evaluate((el) => el.closest("[data-cursor-row]")!.getAttribute("data-cursor-row")!);
    const before = await above(id);
    if (how === "mouse") await tick.click();
    else if (how === "finger") await tick.tap();
    else {
      await tick.focus();
      await page.keyboard.press("Enter");
    }
    const undo = page.getByRole("button", { name: `Undo: ${text}` });
    await expect(undo, `${how}: the row stays with one Undo`).toHaveCount(1, PAGE_LOAD);
    await expect(page.locator("[data-done-row]").filter({ hasText: text })).toContainText("Done just now");
    await expect(undo, `${how}: the cursor is on the row's Undo`).toBeFocused();
    if (how === "key") await shot(page, "todo-ticked-by-key");
    // Once the list has been read again without it, the row is still there, in its place.
    await expect.poll(async () => {
      const open = (await (await page.request.get("api/open-items")).json()) as { actions: { id: string }[] };
      return open.actions.some((a) => a.id === id);
    }, PAGE_LOAD).toBe(false);
    await expect(undo).toHaveCount(1);
    expect(await above(id), `${how}: the row keeps its place`).toEqual(before);
    await page.keyboard.press("Enter");
    await expect(undo).toHaveCount(0, PAGE_LOAD);
    await expect(tick).toHaveCount(1, PAGE_LOAD);
    // The message at the foot says so too: it no longer claims the to-do was marked done (S-2955).
    await expect(page.locator("[data-toast]").filter({ hasText: `Marked done: ${text}` }), how).toHaveCount(0);
    await expect(page.locator("[data-toast]").filter({ hasText: "Undone." }).first(), how).toBeVisible();
    await expect.poll(() => cursorOn(page), `${how}: the cursor is on the to-do that came back`).toBe(id);
  }
  await context.close();
});

test("after I've sent it the cursor is on the next person, and Undo puts it on the person who came back", async ({ page, context }) => {
  test.setTimeout(120_000);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await openScreen(page, "work/followups");
  const main = page.locator("main");
  const lines = main.locator("li[data-cursor-row]").filter({ has: page.locator("button[aria-current], button[aria-expanded]") });
  await expect(lines.first()).toBeVisible(PAGE_LOAD);
  expect(await lines.count(), "two people to write to").toBeGreaterThan(1);
  const [first, second] = [await lines.nth(0).getAttribute("data-cursor-row"), await lines.nth(1).getAttribute("data-cursor-row")];
  await lines.nth(0).getByRole("button").first().click();
  const pane = page.locator("aside[data-detail-pane]");
  await pane.getByRole("button", { name: "Copy message" }).first().click();
  await pane.getByRole("button", { name: "I've sent it" }).first().click();
  await expect(page.getByText(/^Marked as sent to /)).toBeVisible(PAGE_LOAD);
  await expect(main.locator(`li[data-cursor-row="${first}"]`)).toHaveCount(0, PAGE_LOAD);
  await expect.poll(() => cursorOn(page), "the cursor is on the next person").toBe(second);
  await shot(page, "followups-after-sent");
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(main.locator(`li[data-cursor-row="${first}"]`)).toHaveCount(1, PAGE_LOAD);
  await expect.poll(() => cursorOn(page), "the cursor is on the person who came back").toBe(first);
});
