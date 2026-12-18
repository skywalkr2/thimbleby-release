// A detail from mail about someone saved is its own question on Today (S-1008, design 6.34): a phone number asks "Add this
// phone to <name>?" and a sender for a friend saved with only a name asks "Is this <name>?", each line showing the value, the
// side and the quoted words, and saying what yes does. The queue is served by the test, so the check is of the screen; the
// path from a message, yes with Undo and no leaving the person untouched are proven in `tests/test_context_integrity_5a.py`.
import { expect, type Page } from "@playwright/test";
import { openScreen } from "./open-screen";
import { test } from "./test";

const line = (index: number, held: Record<string, unknown>, text: string) => ({
  key: `held:CS-7:${index}`,
  group: "decide",
  kind: "held",
  count: 1,
  text,
  untrusted: true,
  unpriced: 0,
  actions: [],
  questions: [],
  outcome: {},
  changeset: "CS-7",
  op: index,
  request: "REQ-7",
  waiting: "Only you can add a way to reach someone.",
  held: { told: [], owners: [], ...held },
});

const PHONE = line(0, { ask: "contact", item: "Pat Rowan", value: "555 0142", detail_kind: "phone", side_name: "Second Trade", quote: "Pat Rowan, mobile 555 0142" }, "phone for Pat Rowan");
const SENDER = line(1, { ask: "sender", item: "Lee Marsh", value: "lee.marsh@home.example.com", side_name: "Personal", quote: "From: Lee Marsh <lee.marsh@home.example.com>" }, "email for Lee Marsh");

async function bothQuestions(page: Page, width: number) {
  await page.setViewportSize({ width, height: 900 });
  await page.route("**/api/today/queue", (route) => route.fulfill({ json: [PHONE, SENDER] }));
  const posted: string[] = [];
  await page.route("**/api/changesets/CS-7/ops/*/release", (route) => {
    posted.push(new URL(route.request().url()).pathname);
    return route.fulfill({ json: { ok: "CS-7" } });
  });
  await page.route("**/api/changesets/CS-7/ops/*/decline", (route) => {
    posted.push(new URL(route.request().url()).pathname);
    return route.fulfill({ json: { ok: "CS-7" } });
  });
  await openScreen(page, "today");

  const phone = page.locator('[data-queue-line="held"]').filter({ hasText: "Add this phone to Pat Rowan?" });
  await expect(phone).toContainText("555 0142 is saved as Pat Rowan's phone on Second Trade.");
  await expect(phone).toContainText("Pat Rowan, mobile 555 0142");
  const sender = page.locator('[data-queue-line="held"]').filter({ hasText: "Is this Lee Marsh?" });
  await expect(sender).toContainText("lee.marsh@home.example.com is saved as Lee Marsh's email on Personal, and this message is linked to them.");
  await expect(sender).toContainText("From: Lee Marsh <lee.marsh@home.example.com>");

  await sender.getByRole("button", { name: "Save email and link this message" }).click();
  await expect.poll(() => posted).toEqual(["/api/changesets/CS-7/ops/1/release"]);
  await phone.getByRole("button", { name: "Don't add it" }).click();
  await expect.poll(() => posted).toEqual(["/api/changesets/CS-7/ops/1/release", "/api/changesets/CS-7/ops/0/decline"]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.unrouteAll({ behavior: "ignoreErrors" });
}

test("at 1280 wide, a phone number and a sender from mail are each their own question with the value, the side and the words, and each answer is sent for its own line", async ({ page }) => {
  await bothQuestions(page, 1280);
});

test("at 390 wide, the same two questions keep the value, the side and the words, and nothing scrolls sideways", async ({ page }) => {
  await bothQuestions(page, 390);
});
