// Put off a follow-up (S-0966, B6b): Defer from Follow-ups holds the same item off Today's follow-up line and off Waiting on them
// until the chosen day, keeps it under Later with its first wait, and Undo brings it back at once. The server (`--waiting`) holds a
// to-do told to someone and a question sent to them, both long enough ago that a follow-up is due; /__e2e/waiting says what they are.
// Once that person sends word about the to-do (/__e2e/waiting/news), every list stops asking to chase it (S-2125).
import { expect, type Page } from "@playwright/test";
import { test } from "./test";

const LOADED = { timeout: 20_000 };

interface Seeded {
  enabled: boolean;
  guest: { id: string; name: string };
  action: { id: string; text: string };
  question: { id: string; title: string };
}

/** The ids Today's follow-up line for the person asks the person to chase. */
async function chased(page: Page, seeded: Seeded): Promise<string[]> {
  const lines = (await (await page.request.get("api/today/queue")).json()) as Array<{ key: string; questions: string[]; actions: string[] }>;
  return lines.filter((l) => l.key === `nudge:${seeded.guest.id}`).flatMap((l) => [...l.questions, ...l.actions]);
}

/** Opens the seeded person's section: the list opens the first person's on its own, who may be someone else. */
async function openPerson(page: Page, seeded: Seeded) {
  const row = page.locator("main").getByRole("button", { name: seeded.guest.name, exact: true }).first();
  if ((await row.getAttribute("aria-expanded")) !== "true") await row.click();
  await expect(page.getByRole("complementary", { name: seeded.guest.name })).toBeVisible(LOADED);
}

async function putOff(page: Page, label: string) {
  await page.getByRole("button", { name: `More actions for ${label}` }).click();
  await page.getByRole("menuitem", { name: "Put off follow-up…" }).click();
  await expect(page.getByRole("combobox", { name: "Follow up again" })).toBeFocused();
  await page.getByRole("button", { name: "Put off", exact: true }).click();
  await expect(page.getByText(/^Put off until /)).toBeVisible(LOADED);
}

test("Put off follow-up holds a sent question and a told to-do off Today and Waiting on them until its day, and Undo brings each back", async ({ page }) => {
  test.setTimeout(120_000);
  const seeded = (await (await page.request.get("__e2e/waiting")).json()) as Seeded;
  expect(seeded.enabled).toBe(true);
  await page.goto("?token=e2e-token#work/followups");
  await expect(page.getByRole("heading", { name: "Follow-ups", level: 1 })).toBeVisible(LOADED);
  await page.getByRole("button", { name: /^Waiting on them/ }).click();
  const main = page.locator("main");
  await openPerson(page, seeded);
  await expect(main.getByText(seeded.question.title)).toBeVisible(LOADED);
  await expect(main.getByText(seeded.action.text)).toBeVisible(LOADED);
  expect(await chased(page, seeded)).toEqual(expect.arrayContaining([seeded.question.id, seeded.action.id]));

  // The question: off Waiting and off Today, under Later with its sent date kept, and back with Undo.
  await putOff(page, seeded.question.title);
  await expect(main.getByText(seeded.question.title)).toHaveCount(0, LOADED);
  expect(await chased(page, seeded)).not.toContain(seeded.question.id);
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(main.getByText(seeded.question.title)).toBeVisible(LOADED);
  expect(await chased(page, seeded)).toContain(seeded.question.id);

  // The to-do: the same, and it is the same record (Later lists it with its first wait, not a new row).
  await putOff(page, seeded.action.text);
  await expect(main.getByText(seeded.action.text)).toHaveCount(0, LOADED);
  expect(await chased(page, seeded)).not.toContain(seeded.action.id);
  await page.getByRole("button", { name: /^Put off/ }).click();
  await expect(main.getByText(seeded.action.text)).toBeVisible(LOADED);
  await expect(main.getByText(/^Put off until /)).toBeVisible(LOADED);
  await expect(main.getByText(/Waiting since/).first()).toBeVisible(LOADED);
  // Follow up now takes it back at once.
  await page.getByRole("button", { name: `More actions for ${seeded.action.text}` }).click();
  await page.getByRole("menuitem", { name: "Follow up now" }).click();
  await expect.poll(() => chased(page, seeded), LOADED).toContain(seeded.action.id);
});

// A second try starts from the same place: what the message brought is taken back.
test.afterEach(async ({ page }) => {
  await page.request.delete("__e2e/waiting/news");
});

test("once they send word, no list asks to chase that to-do: not Today, not Follow-ups, not the follow-up message", async ({ page }) => {
  test.setTimeout(120_000);
  const seeded = (await (await page.request.get("__e2e/waiting")).json()) as Seeded;
  await page.goto("?token=e2e-token#work/followups");
  await expect(page.getByRole("heading", { name: "Follow-ups", level: 1 })).toBeVisible(LOADED);
  const waiting = page.getByRole("button", { name: /^Waiting on them/ });
  await waiting.click();
  await openPerson(page, seeded);
  const main = page.locator("main");
  const row = main.getByRole("listitem").filter({ hasText: seeded.action.text }).last();
  await expect(row.getByRole("button", { name: "Followed up" })).toBeVisible(LOADED);
  expect(await chased(page, seeded)).toContain(seeded.action.id);

  // Their message comes in this morning and is read: what they said is kept on the to-do.
  expect((await page.request.post("__e2e/waiting/news")).ok()).toBe(true);

  await page.reload();
  await waiting.click();
  await openPerson(page, seeded);
  // The to-do still waits on them, with no follow-up asked for; the question they said nothing about is still due one.
  await expect(row.getByRole("button", { name: "Mark their work done" })).toBeVisible(LOADED);
  await expect(row.getByRole("button", { name: "Followed up" })).toHaveCount(0);
  await expect(row.getByText(/follow up$/)).toHaveCount(0);
  await expect(row.getByText(/^Next: Follow up on /)).toBeVisible(LOADED);
  await expect(row.getByText("Next: Follow up now.")).toHaveCount(0);
  const ids = await chased(page, seeded);
  expect(ids).not.toContain(seeded.action.id);
  expect(ids).toContain(seeded.question.id);

  await page.goto("?token=e2e-token#today");
  const line = page.locator("main").getByRole("listitem").filter({ hasText: seeded.guest.name }).first();
  await expect(line).toBeVisible(LOADED);
  // No row asks for it; the morning brief may say what they wrote, which is news and asks for nothing.
  await expect(page.locator("main").getByRole("listitem").filter({ hasText: seeded.action.text })).toHaveCount(0);
});
