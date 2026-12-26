// S-1423: Copy works in WebKit, the engine of the Mac app's window, on the first press. WebKit allows a clipboard write only
// during the click itself, and every Copy here first reads the server to check the words still stand, so the write must start
// inside the click and wait for the check. The project runs in WebKit with no clipboard permission granted, as the Mac app.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";
import { expectPageAndMenuInView, shortenUnderMenu } from "./page-shortens";

/** What the clipboard holds, read by pasting it into a box of the test's own: WebKit lets a page read the clipboard only on a paste. */
async function clipboard(page: Page) {
  await page.evaluate(() => {
    const box = document.createElement("textarea");
    box.id = "e2e-paste";
    document.body.append(box);
    box.focus();
  });
  await page.keyboard.press("ControlOrMeta+V");
  const box = page.locator("#e2e-paste");
  await expect(box).not.toHaveValue("");
  return box.inputValue();
}

test("Copy message in Follow-ups puts the message on the clipboard after the check, on the first press", async ({ page }) => {
  await openScreen(page, "work/followups");
  // A person's own row opens their message; a message that waits for a yes is in its own list above and is not this one.
  await page.getByRole("list", { name: "Messages to send" }).getByRole("listitem").first().getByRole("button").first().click();
  const box = page.getByRole("textbox", { name: /^Message to / });
  await expect(box).toBeVisible();
  const words = await box.inputValue();
  const message = box.locator("xpath=ancestor::div[contains(@class,'message')][1]");

  await message.getByRole("button", { name: "Copy message" }).click();
  await expect(page.getByText(/^Copied\. Nothing has been sent yet\./)).toBeVisible();
  await expect(page.getByText(/^Copying was blocked\./)).toHaveCount(0);
  await expect(message.getByRole("button", { name: "I've sent it" })).toBeVisible();
  expect(await clipboard(page)).toBe(words);
});

test("Copy in Waiting to go out puts the message on the clipboard after the yes is read back, on the first press", async ({ page }) => {
  const subject = `Copy in WebKit ${Date.now().toString(36)}`;
  await openScreen(page);
  const first = await (await page.request.get("/__e2e/delivered")).json();
  const drafted = await (await page.request.post(`/__e2e/draft-across-sides?channel=copy&subject=${encodeURIComponent(subject)}`)).json();
  expect(drafted.enabled).toBe(true);
  await page.goto("?token=e2e-token#work/followups");
  await page.getByRole("button", { name: /^To send/ }).click();
  const line = page.getByRole("list", { name: "Waiting to go out" }).getByRole("listitem").filter({ hasText: subject });
  await line.locator('[data-key="primary"]').click();
  const pane = page.getByRole("complementary", { name: `Message to ${first.name}` });
  await expect(pane).toContainText(subject);
  for (const known of await pane.getByRole("checkbox", { name: /^I know about / }).all()) await known.check();
  await pane.getByRole("checkbox", { name: /Allow information from/ }).check();

  await pane.getByRole("button", { name: "Copy", exact: true }).click();
  await expect(page.getByText("Copied exactly as shown.")).toBeVisible();
  await expect(page.getByText("Copying wasn't allowed.", { exact: false })).toHaveCount(0);
  const now = await (await page.request.get(`api/acts/${drafted.act}`)).json();
  expect(await clipboard(page)).toBe(Object.values(now.parts as Record<string, string>).join("\n\n"));
});

test("a page that gets short under an open menu stays in the Mac app's window, with the menu under its button", async ({ page }) => {
  await page.setViewportSize({ width: 1000, height: 560 });
  await openScreen(page, "work/handled");
  const button = page.locator("[data-feedback-button]").first();
  const menu = page.getByRole("menu").first();
  await shortenUnderMenu(page, button, menu);
  await expectPageAndMenuInView(page, button, menu);
  await page.keyboard.press("Escape");
  await expect(menu).toBeHidden();
});
