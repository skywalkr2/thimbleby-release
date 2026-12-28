// A delivery with no tracking number: its page says so with "Add tracking number" beside it, a number pasted with spaces around
// it is saved and shown on the page, the carrier is worked out from it, Undo takes it back, and the page has no Preparation to
// write. The server is started with `--delivery`, which seeds the delivery from a shop's mail that gave an order number only.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";
import { laidOut } from "./overflow";

interface Seeded {
  enabled: boolean;
  id: string;
  title: string;
}

const seeded = async (page: Page): Promise<Seeded> => (await page.request.get("/__e2e/delivery")).json();

test.describe.configure({ mode: "serial" });

test("a number pasted with spaces around it is saved on the delivery's page, with its carrier worked out, and Undo takes it back", async ({ page }) => {
  const found = await seeded(page);
  expect(found.enabled).toBe(true);
  await openScreen(page, `records/event/${found.id}`);
  const details = page.getByRole("region", { name: "Details" });
  await expect(details).toContainText("No tracking number in the mail yet");
  await expect(page.getByText("Preparation")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Write it" })).toHaveCount(0);
  await details.getByRole("button", { name: "Add tracking number" }).click();
  const field = details.getByRole("textbox", { name: "Tracking number" });
  await expect(field).toBeFocused();
  for (const width of [320, 768, 1280]) {
    await page.setViewportSize({ width, height: 900 });
    await laidOut(page);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  }
  await field.fill("   1Z999AA10123456784   ");
  await field.press("Enter");
  await expect(details).toContainText("Tracking number 1Z999AA10123456784");
  await expect(details).toContainText("Carried by UPS");
  await expect(details).not.toContainText("No tracking number in the mail yet");
  await page.getByRole("button", { name: /Undo/ }).click();
  await expect(details).toContainText("No tracking number in the mail yet");
});
