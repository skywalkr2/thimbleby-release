// A Copy is bound to the exact words copied (design 6.12): after Copy, an edit to the message takes "I've sent it" away as the
// primary, a "sent it" without a matching Copy asks what was actually sent, and nothing is recorded as sent until the person
// confirms. The message is Today's "Review & copy", on a demo of its own (nothing else marks its messages sent).
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen, PAGE_LOAD } from "./open-screen";
import { showEveryLine } from "./journey-helpers";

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
  await showEveryLine(page);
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
  // Copy needs no tick: the person sends the copy themselves (S-1380).
  await expect(page.getByRole("checkbox", { name: "I checked every recipient and address" })).toHaveCount(0);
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

// A line never copies a message the person has not been shown (S-0956, S-1380): the Follow-ups line's Copy key shows the message in
// the detail with its address as it stands now, and copies those words. There is no tick, and the ask stays open.
const CHECK = "I checked every recipient and address";
const AUTH = { Authorization: "Bearer e2e-token" };

test("a Follow-ups line's Copy key shows the new address after a change with the same words and copies the words, with no tick", async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 800 });
  await openScreen(page, "work/followups");
  const target = (await sections(page)).find((s) => !s.is_pm && s.to_send > 0)!;
  const line = page.getByRole("listitem", { name: target.name, exact: true });
  await expect(line).toBeVisible(PAGE_LOAD);

  // The message is opened once, then put away.
  await line.getByRole("button", { name: new RegExp(`^${target.name}`) }).click();
  let drawer = page.getByRole("dialog", { name: target.name });
  await expect(drawer.getByRole("checkbox", { name: CHECK })).toHaveCount(0);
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

  // The line's Copy key opens the message on the new address, with the cursor in it, and copies nothing yet.
  await line.focus();
  await page.keyboard.press("c");
  drawer = page.getByRole("dialog", { name: target.name });
  await expect(drawer.getByRole("textbox", { name: /^Message to / })).toBeFocused(PAGE_LOAD);
  await expect(drawer.getByText(address)).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("nothing copied yet");

  // Copy: the exact words are copied, and nothing is recorded, so the ask stays open.
  const before = await counts(page, target.person);
  await drawer.getByRole("button", { name: "Copy message" }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(words);
  await expect(drawer.getByRole("button", { name: "I've sent it" })).toBeVisible();
  expect(await counts(page, target.person)).toEqual(before);
  expect(before.toSend).toBeGreaterThan(0);
});

// The message left open (S-0956, S-1380): Copy reads the message's recipients and addresses again before the clipboard. An address
// changed elsewhere copies nothing and shows the new address; when nothing changed, the words on screen are copied, the
// person's own edit included. There is no tick.
test("with the message left open, Copy copies nothing after an address changes elsewhere, and copies the words on screen when it still matches", async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 800 });
  await openScreen(page, "work/followups");
  const target = (await sections(page)).find((s) => !s.is_pm && s.to_send > 0)!;
  const line = page.getByRole("listitem", { name: target.name, exact: true });
  await expect(line).toBeVisible(PAGE_LOAD);
  await line.getByRole("button", { name: new RegExp(`^${target.name}`) }).click();
  const drawer = page.getByRole("dialog", { name: target.name });
  const box = drawer.getByRole("textbox", { name: /^Message to / });
  const copy = drawer.getByRole("button", { name: "Copy message" });
  const before = await counts(page, target.person);
  expect(before.toSend).toBeGreaterThan(0);
  await expect(drawer.getByRole("checkbox", { name: CHECK })).toHaveCount(0);
  await expect(copy).toBeEnabled();
  const words = await box.inputValue();
  await page.evaluate(() => navigator.clipboard.writeText("nothing copied yet"));

  // The address changes elsewhere with the message still open: Copy copies nothing and shows the new address.
  const address = "changed.left-open@example.com";
  const changed = await page.request.post(`api/people/${target.person}`, { headers: AUTH, data: { how_to_reach: { email: [address] } } });
  expect(changed.ok(), await changed.text()).toBe(true);
  // The screen may refresh by itself before Copy is pressed, or not yet: either way the new address is never copied under the old
  // one. A press on a stale screen copies nothing and says so; a press on a refreshed screen copies the words shown with it.
  await copy.click();
  await expect(drawer.getByText(address).first()).toBeVisible(PAGE_LOAD);
  const stale = page.getByText(/^Nothing was copied: the message to .*, its recipient or its address changed/);
  await expect
    .poll(async () => (await stale.count()) > 0 || (await page.evaluate(() => navigator.clipboard.readText())) === words, PAGE_LOAD)
    .toBe(true);

  // The person's own edit, then Copy: the words on screen are copied exactly, and nothing is recorded, so the ask stays open.
  const edited = `${words}\n\nOne line of my own.`;
  await box.fill(edited);
  await copy.click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(edited);
  expect(await counts(page, target.person)).toEqual(before);
});
