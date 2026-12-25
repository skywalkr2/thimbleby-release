// The words a person writes and the days in them, two days before the year turns (S-2430, S-2455, S-2456, S-2457): the project's
// server and its pages start at December 23, 2026 (`--clock-at`), and hold one note the person wrote. The add box shows what it read
// of a title and saves just that; a day in the coming year isn't overdue and says its year; the note reads as it was typed.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { PAGE_LOAD } from "./open-screen";
import { pickPersonalIfSides } from "./journey-helpers";

const NOTE = "Invoice INV-2041 is still unpaid, see scan-2024-11-02.pdf";
const noSidewaysScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);

test("a repeat and a day typed at the end of a to-do in late December are the ones a reader takes", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("?token=e2e-token#work/open");
  await pickPersonalIfSides(page);
  const field = page.getByRole("textbox", { name: "Add a to-do" });
  const read = page.locator("[data-date-found]");
  const row = (title: string) => page.getByRole("list", { name: "Open to-dos" }).getByRole("listitem").filter({ hasText: title });

  await expect(field).toBeVisible(PAGE_LOAD);
  await field.fill("Clean the house every Friday");
  await expect(read).toContainText("Every Friday, starting December 25", PAGE_LOAD);
  await expect(read).toContainText("The title will be “Clean the house”.");
  await page.screenshot({ path: testInfo.outputPath("add-box-repeat-1280.png") });
  await field.press("Enter");
  await expect(page.getByText("Added: Clean the house. Every Friday, starting December 25.")).toBeVisible(PAGE_LOAD);
  await expect(row("Clean the house")).toContainText("Fri, Dec 25", PAGE_LOAD);
  await expect(row("Clean the house")).not.toContainText("every Friday");

  await expect(field).toHaveValue("", PAGE_LOAD);
  await field.fill("Send the papers Jan 5");
  await expect(read).toContainText("Due Tue, Jan 5, 2027", PAGE_LOAD);
  await field.press("Enter");
  // Saved, not only read back by the add box, which shows the same title and day before Enter.
  await expect(page.getByRole("button", { name: "Mark done: Send the papers" })).toBeVisible(PAGE_LOAD);
  await expect(row("Send the papers")).toContainText("Tue, Jan 5, 2027", PAGE_LOAD);
  await expect(row("Send the papers").locator('[data-due="late"]')).toHaveCount(0);
  await expect(row("Send the papers")).not.toContainText(/overdue/i);
  await page.screenshot({ path: testInfo.outputPath("todos-1280.png") });

  // The two are what the server keeps: a weekly to-do, and one due in the coming year.
  const kept = (await (await page.request.get("api/open-items")).json()) as { actions: { text: string; due: string; repeat?: unknown }[] };
  const found = (text: string) => kept.actions.find((a) => a.text === text);
  expect(found("Clean the house")?.due).toBe("2026-12-25");
  expect(JSON.stringify(found("Clean the house"))).toContain("weekly");
  expect(found("Send the papers")?.due).toBe("2027-01-05");
});

test("on a phone the add box says the day and the time it read, and that the time stays in the title", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("?token=e2e-token#work/open");
  await pickPersonalIfSides(page);
  const field = page.getByRole("textbox", { name: "Add a to-do" });
  await expect(field).toBeVisible(PAGE_LOAD);
  await field.fill("Finish the report by Jan 5 at 3");
  await expect(page.locator("[data-date-found]")).toContainText(/Due Tue, Jan 5, 2027\. The time, 3:00\sPM, stays in the title\./, PAGE_LOAD);
  expect(await noSidewaysScroll(page)).toBe(true);
  await page.screenshot({ path: testInfo.outputPath("add-box-day-390.png") });
  await field.fill("");
});

test("a note the person wrote reads as typed, its invoice number and its file name too", async ({ page }) => {
  await page.goto("?token=e2e-token#records/notes");
  const line = page.getByRole("link", { name: NOTE, exact: true });
  await expect(line).toBeVisible(PAGE_LOAD);
  await line.click();
  await expect(page.getByRole("main").getByRole("heading", { level: 1 })).toContainText("Invoice INV-2041", PAGE_LOAD);
  await expect(page.getByRole("main")).toContainText(NOTE);
});
