// The one control that refreshes the screen and checks the mail and calendars is in the status menu (S-1386): the status chip opens it.
import { expect, type Page } from "@playwright/test";

/** Opens the status menu, presses its refresh control and closes the menu again. With `checked`, waits for the check of the connections to answer. */
export async function pressRefresh(page: Page, options: { checked?: boolean } = {}): Promise<void> {
  await page.locator("header [data-status]").first().click();
  const answered = options.checked ? page.waitForResponse((r) => r.url().includes("/api/today/arrived/check") && r.request().method() === "POST", { timeout: 60_000 }) : null;
  const button = page.locator('[data-state="updates"] [data-refresh]');
  if (options.checked) await expect(button).toHaveText(/Check mail and calendars now/, { timeout: 30_000 });
  await button.click();
  await answered;
  await page.keyboard.press("Escape");
}
