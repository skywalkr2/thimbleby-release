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

// A step the assistant isn't sure of is a question about its one item (S-1974): the value now and the new one on the two
// buttons, the words and the input it came from under it, and a third way that opens the item. A rule that isn't what the
// person typed is a question with its own answers. The steps themselves are proven in `tests/test_held_steps.py`.
const LONG = "Walk through the hall with the caretaker and the two people who carry the instruments on the day";
const CUT = "Walk through the hall with the caretaker and the two people who…"; // a long name is cut where a word ends
const MOVE = line(2, { ask: "step", step: "event_move", item: LONG, value: "2026-10-23", from_value: "2026-10-22", quote: "could we do Friday instead", record: "EVT-1", record_kind: "event" }, "Move an entry");
const TYPED = line(3, { ask: "typed_rule", item: "Send the proof without me", typed: "Never send the proof without me", added: [], left_out: ["Never"], applies: { everywhere: true, targets: [], filter: [], projects: [], except: [], people: [], task_kinds: [] }, pauses: { kind: "action", id: "ACT-2", title: "Send the board pack", until: "the printer writes back" } }, "New rule");

for (const width of [1280, 390])
  test(`at ${width} wide, a step that waits and a rule in other words are each one question whose buttons name the results, and nothing scrolls sideways`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.route("**/api/today/queue", (route) => route.fulfill({ json: [MOVE, TYPED] }));
    const posted: Array<[string, unknown]> = [];
    await page.route("**/api/changesets/CS-7/ops/*/*", (route) => {
      posted.push([new URL(route.request().url()).pathname, route.request().postDataJSON()]);
      return route.fulfill({ json: { ok: "CS-7" } });
    });
    await openScreen(page, "today");
    const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);

    const move = page.locator('[data-queue-line="held"]').filter({ hasText: "caretaker" });
    await expect(move).toContainText(`Move '${LONG}' to Fri, Oct 23?`); // the question has the whole title, the line under it a shorter one
    await expect(move).toContainText(`'${CUT}' moves from`);
    await expect(move).toContainText("could we do Friday instead");
    await expect(move.getByRole("button", { name: "Leave it on Thu, Oct 22" })).toBeVisible();
    await expect(move.getByRole("button", { name: "Move it to Fri, Oct 23" })).toBeVisible();
    // Every button is whole: inside its row, and no words cut off.
    const cut = await move.getByRole("button").evaluateAll((all) => all.filter((b) => b.scrollWidth > b.clientWidth + 1 || b.getBoundingClientRect().right > window.innerWidth).map((b) => b.textContent));
    expect(cut).toEqual([]);
    expect(await fits()).toBe(true);
    await move.getByRole("button", { name: /^More actions/ }).click();
    await expect(page.getByRole("menuitem", { name: "Open it to change it" })).toBeVisible();
    await page.keyboard.press("Escape");

    const rule = page.locator('[data-queue-line="held"]').filter({ hasText: "Save this rule" });
    await expect(rule).toContainText("Save this rule: 'Send the proof without me'?");
    await expect(rule).toContainText("It applies everywhere it fits, not only here. It stops questions about 'Send the board pack' until the printer writes back.");
    await expect(rule.getByRole("button", { name: "Don't save" })).toBeVisible();
    await rule.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(() => posted.map(([path]) => path)).toEqual(["/api/changesets/CS-7/ops/3/release"]);
    expect(await fits()).toBe(true);
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });
