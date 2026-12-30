// A Monday, walked the way a person does (design 6.32 and 7.7): Today's card opens the week's briefing itself, the goals kept there show at once and
// stay, the message is drafted, a double press of Review before sending makes one message, the person says yes to that exact message, and the
// briefing then says it was sent, with nothing to send again. The server (`--acts --monday`) starts on a Monday, with a job, someone on it the person
// reports to and an account that can send on the stand-in channel; /__e2e/monday says what the channel was handed.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen, PAGE_LOAD } from "./open-screen";
import { checkAccessibility, collectProblems, openFullBriefing } from "./journey-helpers";

interface Seeded {
  enabled: boolean;
  manager: { name: string; address: string };
  draft: string;
  delivered: Array<{ parts: Record<string, string>; to: string[] }>;
}
const seeded = async (page: Page): Promise<Seeded> => (await page.request.get("/__e2e/monday")).json();
const goals = ["Ship the proof", "Close the print order", "Plan the launch"];

test("a Monday: the goals saved on the briefing stay, the message goes once on the person's yes, and the briefing says it was sent", async ({ page }) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  const { enabled, manager, draft, delivered } = await seeded(page);
  expect(enabled).toBe(true);
  expect(delivered).toEqual([]);
  await page.setViewportSize({ width: 1366, height: 900 });

  // The card is this week's, and its menu opens the same one in full, at an address that says which.
  await openScreen(page, "today");
  const card = page.locator("[data-brief]");
  await expect(card).toHaveAttribute("data-brief", "monday", PAGE_LOAD);
  await openFullBriefing(page);
  await expect(page.getByRole("heading", { level: 1, name: "This week's briefing" })).toBeVisible(PAGE_LOAD);
  expect(new URL(page.url()).hash).toBe("#briefing/monday");

  // Three goals, kept: they are on the page at once, without a newer briefing to ask for, and nothing offers to replace them.
  const block = page.locator("[data-block=goals]");
  await block.getByRole("button", { name: "Set goals" }).click();
  for (const [n, goal] of goals.entries()) {
    if (n > 0) await block.getByRole("button", { name: "Add a goal" }).click();
    await block.getByRole("textbox", { name: `Goal ${n + 1}` }).fill(goal);
  }
  await block.getByRole("button", { name: "Confirm goals" }).click();
  await expect(block.getByRole("listitem")).toHaveText(goals);
  await expect(block).toContainText("Kept for the week.");
  await expect(page.locator("[data-update]")).toHaveCount(0);
  await expect(block.getByRole("button", { name: /^Confirm/ })).toHaveCount(0);

  // The message: asking for it shows at once; the draft arriving is a change from outside, which may wait to be shown.
  const message = page.locator("[data-block=message]");
  await message.getByRole("button", { name: "Draft the message" }).click();
  await expect(message.getByRole("button", { name: "Draft the message" })).toHaveCount(0);
  await expect(async () => {
    const newer = page.getByRole("button", { name: "Show updated briefing" });
    if (await newer.isVisible()) await newer.click();
    await expect(message.locator("[data-message=draft]")).toContainText("The proof shipped.", { timeout: 1000 });
  }).toPass(PAGE_LOAD);
  // The goals are still the person's own.
  await expect(block.getByRole("listitem")).toHaveText(goals);
  await checkAccessibility(page);

  // Pressed twice, it makes one message, waiting for the person's yes.
  await message.getByRole("button", { name: "Review before sending" }).dblclick();
  const lines = page.getByRole("list", { name: "Waiting to go out" }).getByRole("listitem");
  await expect(lines).toHaveCount(1, PAGE_LOAD);
  await expect(lines).toContainText(`Message to ${manager.name}`);

  // Back on the briefing it says so, and its button opens the one that waits.
  await openScreen(page, "briefing/monday");
  await expect(message.locator("[data-message-where=waiting]")).toContainText("Waiting to go out.");
  await message.getByRole("button", { name: "Review before sending" }).click();
  await expect(lines).toHaveCount(1, PAGE_LOAD);
  expect((await seeded(page)).delivered).toEqual([]);

  // The person's yes, on this exact message.
  const pane = page.getByRole("complementary", { name: `Message to ${manager.name}` });
  await expect(pane).toContainText("The print order closes Thursday.");
  await pane.getByRole("checkbox", { name: new RegExp(`I know about ${manager.name}`) }).check();
  await pane.getByRole("checkbox", { name: "I checked every recipient and address" }).check();
  await pane.getByRole("button", { name: "Approve and send" }).click();
  await page.getByRole("dialog", { name: `Send this message to ${manager.name} now?` }).getByRole("button", { name: "Send" }).click();
  await expect(page.getByText(`Sent the message to ${manager.name}.`)).toBeVisible(PAGE_LOAD);

  // The briefing says it was sent, and offers nothing to send again, on the page and on Today's card.
  await openScreen(page, "briefing/monday");
  await expect(message.locator("[data-message-where=sent]")).toContainText(/^Sent /);
  await expect(message.getByRole("button")).toHaveCount(0);
  await expect(block.getByRole("listitem")).toHaveText(goals);
  await checkAccessibility(page);
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/monday-sent.png`, fullPage: true });
  await openScreen(page, "today");
  await expect(card).toHaveAttribute("data-brief", "monday", PAGE_LOAD);
  // The card has the goals, and the message as one line whose words open in place, with nothing to send again.
  await expect(card.locator("[data-section=goals]").getByRole("listitem")).toHaveText(goals);
  await card.getByRole("button", { name: "Read it" }).click();
  await expect(card.locator("[data-message-where=sent]")).toContainText(/^Sent /);
  await expect(card.getByRole("button", { name: "Review before sending" })).toHaveCount(0);

  const after = (await seeded(page)).delivered;
  expect(after).toHaveLength(1);
  expect(after[0].to).toEqual([manager.address]);
  expect(after[0].parts.body.trim()).toBe(draft.trim());
  expect(problems).toEqual([]);
});
