// Put off a follow-up (S-0966, B6b): Defer from Follow-ups holds the same item off Today's follow-up line and off Waiting on them
// until the chosen day, keeps it under Later with its first wait, and Undo brings it back at once. The server (`--waiting`) holds a
// to-do told to someone and a question sent to them, both long enough ago that a follow-up is due; /__e2e/waiting says what they are.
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
  await page.getByRole("button", { name: "Waiting on them" }).click();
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
  await page.getByRole("button", { name: "Later" }).click();
  await expect(main.getByText(seeded.action.text)).toBeVisible(LOADED);
  await expect(main.getByText(/^Put off until /)).toBeVisible(LOADED);
  await expect(main.getByText(/Waiting since/).first()).toBeVisible(LOADED);
  // Follow up now takes it back at once.
  await page.getByRole("button", { name: `More actions for ${seeded.action.text}` }).click();
  await page.getByRole("menuitem", { name: "Follow up now" }).click();
  await expect.poll(() => chased(page, seeded), LOADED).toContain(seeded.action.id);
});
