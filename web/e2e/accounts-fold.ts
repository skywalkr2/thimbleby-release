import type { Locator } from "@playwright/test";

/** With an account already shown as a card, the block that signs in to another is one closed line; opens it. */
export async function openAccountsFold(section: Locator): Promise<void> {
  // The block is drawn once the sign-ins have loaded; its fold is there from then.
  await section.waitFor({ timeout: 20_000 });
  const fold = section.locator("details").first();
  if ((await fold.count()) > 0 && (await fold.getAttribute("open")) === null) await fold.locator("summary").click();
}
