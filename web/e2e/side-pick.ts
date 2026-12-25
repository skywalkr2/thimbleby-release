// Picks a side the way a person does: from the header's Filter by side, which opens the list of sides, and Done.
// On a phone the same control is a strip at the top of the page.
import { expect, type Locator, type Page } from "@playwright/test";

const LOADED = { timeout: 20_000 };

const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** The one control that chooses the side, in the header (or the strip above the page on a phone). */
export const sideFilter = (page: Page): Locator => page.getByRole("button", { name: /^Filter by side: / }).first();

/** Chooses a side (or "All") by the name the list shows. */
export async function pickSide(page: Page, name: string): Promise<void> {
  const choice = new RegExp(`^${escape(name)}(,|$)`);
  await expect(sideFilter(page)).toBeVisible(LOADED);
  await sideFilter(page).click();
  const list = page.getByRole("dialog", { name: "Choose a side" });
  // The radio is a hidden input inside its row: the person clicks the row.
  await list.locator("[data-side-option]").filter({ has: page.getByRole("radio", { name: choice }) }).click();
  await list.getByRole("button", { name: "Done" }).click();
  await expect(list).toBeHidden();
}

/** Whether the control now names this side as the pick. */
export async function expectPicked(page: Page, name: string): Promise<void> {
  await expect(page.getByRole("button", { name: `Filter by side: ${name}` }).first()).toBeVisible();
}
