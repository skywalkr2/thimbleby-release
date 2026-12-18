// A Copy is bound to the exact words copied (design 6.12): after Copy, an edit to the message takes "I've sent it" away as the
// primary, a "sent it" without a matching Copy asks what was actually sent, and nothing is recorded as sent until the person
// confirms. The message is Today's "Review & copy", on a demo of its own (nothing else marks its messages sent).
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen, PAGE_LOAD } from "./open-screen";

interface Section {
  person: string;
  name: string;
  is_pm: boolean;
  to_send: number;
  questions: Array<{ id: string; status: string }>;
}

const sections = async (page: Page) => (await (await page.request.get("api/followups")).json()) as Section[];

/** How many of a person's questions are marked sent, and how many are still to send. */
const counts = async (page: Page, person: string) => {
  const found = (await sections(page)).find((s) => s.person === person)!;
  return { sent: found.questions.filter((q) => q.status === "sent").length, toSend: found.to_send };
};

test("after Copy, an edit is not marked sent, and saying it was sent asks what was sent first", async ({ page }) => {
  await page.goto("?token=e2e-token");
  await expect(page.getByRole("heading", { level: 2, name: "Needs you", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Review & copy" }).first().click();

  const box = page.getByRole("textbox", { name: /^Message to / });
  await expect(box).toBeVisible();
  const label = (await page.locator(`label[for="${await box.getAttribute("id")}"]`).textContent()) ?? "";
  const name = /^Message to (.+?)\. Edit it here/.exec(label)![1];
  const person = (await sections(page)).find((s) => s.name === name)!.person;
  const before = await counts(page, person);
  expect(before.toSend).toBeGreaterThan(0);
  const original = await box.inputValue();
  const message = box.locator("xpath=ancestor::div[contains(@class,'message')][1]");

  // Copy puts the words on the clipboard, and the button under the box becomes "I've sent it".
  // Copy waits for the recipient-and-address check (S-0956).
  await page.getByRole("checkbox", { name: "I checked every recipient and address" }).first().check();
  await message.getByRole("button", { name: "Copy message" }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(original);
  await expect(message.getByRole("button", { name: "I've sent it" })).toBeVisible();

  // The words are replaced after copying: "I've sent it" is no longer the primary, Copy is again, and nothing is recorded.
  await box.fill(`${original}\n\nChanged after I copied it.`);
  await expect(message.getByRole("button", { name: "Copy message" })).toBeVisible();
  await expect(message.getByRole("button", { name: "I've sent it" })).toHaveCount(0);

  // The menu's "I've sent it" has no matching Copy, so it asks what was actually sent, prefilled with the box.
  await page.getByRole("button", { name: `More actions for ${name}` }).click();
  await page.getByRole("menuitem", { name: "I've sent it" }).click();
  const sent = page.getByRole("textbox", { name: new RegExp(`^What you actually sent to ${name}`) });
  await expect(sent).toBeVisible();
  await expect(sent).toHaveValue(`${original}\n\nChanged after I copied it.`);

  // Nothing is marked, no receipt shows and nothing is waiting on them, until the person confirms.
  await expect(page.getByText(`Marked as sent to ${name}`)).toHaveCount(0);
  expect(await counts(page, person)).toEqual(before);
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(sent).toHaveCount(0);
  expect(await counts(page, person)).toEqual(before);
});

// A line never copies by itself (S-0956): the Follow-ups line's Copy key goes through the exact-send review, so a message seen
// before with the same words is not copied once its recipient's address has changed. The check comes first, then Copy, and the
// ask stays open.
const CHECK = "I checked every recipient and address";
const AUTH = { Authorization: "Bearer e2e-token" };

test("a Follow-ups line's Copy key copies nothing until the review is checked again after an address change with the same words", async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 800 });
  await openScreen(page, "work/followups");
  const target = (await sections(page)).find((s) => !s.is_pm && s.to_send > 0)!;
  const line = page.getByRole("listitem", { name: target.name, exact: true });
  await expect(line).toBeVisible(PAGE_LOAD);

  // The message is opened and checked once, then put away.
  await line.getByRole("button", { name: new RegExp(`^${target.name}`) }).click();
  let drawer = page.getByRole("dialog", { name: target.name });
  await drawer.getByRole("checkbox", { name: CHECK }).check();
  const words = await drawer.getByRole("textbox", { name: /^Message to / }).inputValue();
  await drawer.getByRole("button", { name: "Close" }).click();
  await expect(drawer).toHaveCount(0);

  // The address changes elsewhere; the words of the message do not.
  const address = "changed.copy-key@example.com";
  const changed = await page.request.post(`api/people/${target.person}`, { headers: AUTH, data: { how_to_reach: { email: [address] } } });
  expect(changed.ok(), await changed.text()).toBe(true);
  const after = (await sections(page)).find((s) => s.person === target.person)! as Section & { message: string };
  expect(after.message).toBe(words);
  await page.evaluate(() => navigator.clipboard.writeText("nothing copied yet"));

  // The line's Copy key opens the review on the new address, unticked, with the cursor on its check, and copies nothing.
  await line.focus();
  await page.keyboard.press("c");
  drawer = page.getByRole("dialog", { name: target.name });
  const check = drawer.getByRole("checkbox", { name: CHECK });
  await expect(check).toBeFocused(PAGE_LOAD);
  await expect(check).not.toBeChecked();
  await expect(drawer.getByText(address)).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("nothing copied yet");

  // The fresh check, then Copy: the exact words are copied, and nothing is recorded, so the ask stays open.
  const before = await counts(page, target.person);
  await check.check();
  await drawer.getByRole("button", { name: "Copy message" }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(words);
  await expect(drawer.getByRole("button", { name: "I've sent it" })).toBeVisible();
  expect(await counts(page, target.person)).toEqual(before);
  expect(before.toSend).toBeGreaterThan(0);
});

// The review left open (S-0956): Copy reads the message's recipients and addresses again before the clipboard. An address
// changed elsewhere copies nothing and shows the new address unticked; when nothing changed, the words on screen are copied,
// the person's own edit included; and words edited and put back still need a fresh tick.
test("with the review left open, Copy copies nothing after an address changes elsewhere, and copies the words on screen when the review still matches", async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 800 });
  await openScreen(page, "work/followups");
  const target = (await sections(page)).find((s) => !s.is_pm && s.to_send > 0)!;
  const line = page.getByRole("listitem", { name: target.name, exact: true });
  await expect(line).toBeVisible(PAGE_LOAD);
  await line.getByRole("button", { name: new RegExp(`^${target.name}`) }).click();
  const drawer = page.getByRole("dialog", { name: target.name });
  const check = drawer.getByRole("checkbox", { name: CHECK });
  const box = drawer.getByRole("textbox", { name: /^Message to / });
  const copy = drawer.getByRole("button", { name: "Copy message" });
  const before = await counts(page, target.person);
  expect(before.toSend).toBeGreaterThan(0);

  // Words edited and put back: the tick given before the edit is gone, and Copy waits for a fresh one.
  await check.check();
  const words = await box.inputValue();
  await box.fill(`${words} and one more line`);
  await box.fill(words);
  await expect(check).not.toBeChecked();
  await expect(copy).toBeDisabled();
  await page.evaluate(() => navigator.clipboard.writeText("nothing copied yet"));

  // Ticked, then the address changes elsewhere with the review still open: Copy copies nothing and shows the new address.
  await check.check();
  const address = "changed.left-open@example.com";
  const changed = await page.request.post(`api/people/${target.person}`, { headers: AUTH, data: { how_to_reach: { email: [address] } } });
  expect(changed.ok(), await changed.text()).toBe(true);
  await expect(drawer.getByText(address)).toHaveCount(0);
  await copy.click();
  await expect(page.getByText(/^Nothing was copied: the message to .*, its recipient or its address changed/)).toBeVisible(PAGE_LOAD);
  await expect(drawer.getByText(address).first()).toBeVisible(PAGE_LOAD);
  await expect(check).not.toBeChecked();
  await expect(check).toBeFocused();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("nothing copied yet");

  // A fresh check on the new address, the person's own edit, then Copy: the words on screen are copied exactly, and nothing is
  // recorded, so the ask stays open.
  const edited = `${words}\n\nOne line of my own.`;
  await box.fill(edited);
  await expect(check).not.toBeChecked();
  await check.check();
  await copy.click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(edited);
  expect(await counts(page, target.person)).toEqual(before);
});

