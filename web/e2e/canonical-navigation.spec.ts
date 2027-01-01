// Canonical navigation (design 7.14): a name opens its record in one click, Preview is its own action, and Back or Close puts the
// person back on the same row, scroll and control. The server is the people-records workspace, with the evidence made by `--evidence`.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";

const LOADED = { timeout: 20_000 };
const AUTH = { Authorization: "Bearer e2e-token" };

interface Evidence {
  enabled: boolean;
  quote: string;
  questions: Record<"cited" | "forgotten" | "removed", string>;
}

const go = (page: Page, hash: string) =>
  page.evaluate((to) => {
    window.location.hash = to;
  }, hash);

async function openAsk(page: Page) {
  const field = page.getByRole("banner").getByRole("searchbox");
  await field.click();
  await page.getByRole("list", { name: "Results" }).getByRole("button", { name: /^Ask / }).click();
  const dialog = page.getByRole("dialog", { name: /^Ask / }).or(page.getByRole("complementary", { name: /^Ask / }));
  await expect(dialog).toBeVisible(LOADED);
  return dialog;
}

test.describe("Canonical navigation", () => {
  test.beforeEach(async ({ page }) => {
    await page.goto("?token=e2e-token#today");
    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
  });

  test("from People, a row far down the list opens its page, Back restores the row, scroll and focus", async ({ page, request }) => {
    test.setTimeout(120_000);
    const stamp = Date.now().toString(36);
    for (let i = 0; i < 35; i++) {
      const full_name = `Zed Walker ${stamp} ${String(i).padStart(2, "0")}`;
      const res = await request.post("api/people", { headers: AUTH, data: { full_name } });
      expect(res.ok()).toBeTruthy();
    }
    await go(page, "records/people");
    await expect(page.getByRole("heading", { level: 1, name: "People" })).toBeVisible(LOADED);
    const link = page.getByRole("link", { name: `Zed Walker ${stamp} 34` });
    // The list comes in pages, by name: this one is on the last of them.
    const people = page.getByRole("navigation", { name: "Pages of People" });
    const next = people.getByRole("button", { name: "Next page" });
    await expect(people).toBeVisible(LOADED);
    while (await next.isEnabled()) await next.click();
    const onPage = await people.getByText(/^Page \d+ of \d+$/).innerText();
    await link.scrollIntoViewIfNeeded();
    const before = await page.evaluate(() => window.scrollY);
    expect(before).toBeGreaterThan(0);
    await link.click();
    await expect(page.getByRole("heading", { level: 1, name: `Zed Walker ${stamp} 34` })).toBeVisible(LOADED);
    await page.goBack();
    const back = page.getByRole("link", { name: `Zed Walker ${stamp} 34`, exact: true });
    await expect(back).toBeFocused(LOADED);
    await expect(people.getByText(onPage)).toBeVisible();
    await expect(page.locator("tr[aria-selected='true']")).toContainText(`Zed Walker ${stamp} 34`);
    const after = await page.evaluate(() => window.scrollY);
    expect(Math.abs(after - before)).toBeLessThan(160);
  });

  test("an answer's cite opens its source and Back restores the answer", async ({ page, request }) => {
    const evidence = (await (await request.get("__e2e/evidence")).json()) as Evidence;
    expect(evidence.enabled).toBe(true);
    const dialog = await openAsk(page);
    const cite = dialog.getByRole("button", { name: `“${evidence.quote}”` });
    await cite.click();
    const reader = page.getByRole("dialog", { name: "Where it came from" });
    await expect(reader).toBeVisible(LOADED);
    await expect(reader.getByText(evidence.quote).first()).toBeVisible(LOADED);
    await reader.getByRole("button", { name: "Close" }).click();
    await expect(reader).toHaveCount(0);
    await expect(cite).toBeFocused();
    await expect(dialog).toBeVisible();
  });
});
