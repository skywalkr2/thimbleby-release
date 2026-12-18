// Each side keeps its own hours (S-1119): a person with only their own life, on a Friday evening outside the working
// hours, finds what the assistant raised for them on Today at once, and the status menu says nothing waits for Monday.
// The project's server starts its clock at 7 PM on a Friday (`--clock-at`, never faketime) with one decision on Personal that
// came in ten minutes before.
import { expect } from "@playwright/test";
import { test } from "./test";
import { PAGE_LOAD } from "./open-screen";

test("on a Friday evening the Personal line is on Today at once and nothing waits for Monday", async ({ page }) => {
  await page.goto("?token=e2e-token");
  await expect(page.getByRole("heading", { level: 2, name: "Needs you", exact: true })).toBeVisible(PAGE_LOAD);
  await expect(page.getByText("Which day should the family trip start?")).toBeVisible();
  const held = await page.request.get("api/today/held");
  expect(await held.json()).toMatchObject({ count: 0, sides: [] });
  // The status menu has no section for work waiting on hours.
  await page.getByRole("banner").getByRole("button", { name: /^App status/ }).click();
  await expect(page.locator("[data-section='held']")).toHaveCount(0);
  await expect(page.getByText(/Waiting for your working hours/)).toHaveCount(0);
});
