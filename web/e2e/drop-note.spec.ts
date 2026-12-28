// Drop it and draft a note to them, then Undo, in the real app (S-0991, S-2673). The drop applies at once and drafts one note that waits
// for the person's own approval; Undo brings the to-do back and takes the unsent note with it, edited or not, from the row's menu
// and from the held line on Today. A note the person approved before the Undo is not taken back: the toast says it can still go
// out and offers Withdraw it, which stops it. The server (`--drop-note`) has the stand-in channel for a plain mailbox, a person
// with an address and three to-dos that person was told about; /__e2e/drop-note says what was seeded. The held drop answered on
// Today is the demo's own (a to-do that reached people, found in Today's queue), so its names are read, not written here. The yes is given through
// the API because the screen's only yes also sends the note, and this journey needs one that is approved and not yet sent.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";

const LOADED = { timeout: 20_000 };
const DROP = "Drop it and draft a note to them";

interface Seeded {
  enabled: boolean;
  guest: { id: string; name: string };
  row: { id: string; text: string };
  approved: { id: string; text: string };
  edited: { id: string; text: string };
}
interface Act {
  id: string;
  status: string;
  fingerprint: string;
  version: number;
  parts: Record<string, string>;
  recipients: Array<{ key: string; reasons?: string[] }>;
}

const seeded = async (page: Page): Promise<Seeded> => {
  const found = (await (await page.request.get("__e2e/drop-note")).json()) as Seeded;
  expect(found.enabled).toBe(true);
  return found;
};
const acts = async (page: Page): Promise<Act[]> => ((await (await page.request.get("api/acts")).json()) as { acts: Act[] }).acts;
/** The notes still waiting to go out: drafts and approved ones, as Waiting to go out lists them. */
const waiting = async (page: Page): Promise<Act[]> => (await acts(page)).filter((a) => ["draft", "approved", "stale", "failed", "uncertain"].includes(a.status));
const queueText = async (page: Page): Promise<string> => JSON.stringify(await (await page.request.get("api/today/queue")).json());
const toast = (page: Page) => page.locator("[data-toast]");

/** Opens Open items and the groups of it until the to-do's row menu is on screen; returns that menu's button. */
async function findRow(page: Page, text: string) {
  await openScreen(page, "work/open");
  const menu = page.getByRole("button", { name: `More actions for ${text}` });
  for (let n = 0; n < 6 && (await menu.count()) === 0; n++) {
    const more = page.getByRole("button", { name: /^Show \d+ more$/ }).first();
    if ((await more.count()) === 0) break;
    await more.click();
  }
  return menu;
}

/** Drops a to-do from its row's menu on Open items with a reason, pressing the note-drafting button. */
async function dropFromRow(page: Page, text: string): Promise<void> {
  const menu = await findRow(page, text);
  await menu.click();
  await page.getByRole("menuitem", { name: "Drop", exact: true }).click();
  const why = page.getByRole("textbox", { name: "Why isn't it needed?" });
  await expect(why).toBeFocused(LOADED);
  await why.fill("Handled another way");
  await expect(page.getByText(/goes only after you approve it separately/)).toBeVisible();
  await page.getByRole("button", { name: DROP, exact: true }).click();
  await expect(toast(page)).toContainText("is drafted, and goes only after you approve it", LOADED);
}

/** Nothing about the note is left: not in the acts waiting to go out, on Waiting to go out, or on Today. */
async function expectNoNote(page: Page, guest: string): Promise<void> {
  await expect.poll(async () => (await waiting(page)).length, LOADED).toBe(0);
  await openScreen(page, "work/followups");
  await page.getByRole("button", { name: /^To send/ }).click();
  await expect(page.getByRole("list", { name: "Waiting to go out" }).getByRole("listitem")).toHaveCount(0);
  await openScreen(page, "today");
  await expect(page.getByText(`Message to ${guest}`)).toHaveCount(0);
  expect(await queueText(page)).not.toMatch(/"kind":"act/);
}

test("Undo after Drop it and draft a note to them from the row's menu: the to-do is open again and nothing about its note is left", async ({ page }) => {
  test.setTimeout(120_000);
  const s = await seeded(page);
  await dropFromRow(page, s.row.text);
  const [note] = await waiting(page);
  expect(note.status).toBe("draft");
  await toast(page).getByRole("button", { name: "Undo" }).click();
  await expect(toast(page)).toContainText("Undone.", LOADED);
  await expect(await findRow(page, s.row.text)).toBeVisible(LOADED);
  await expectNoNote(page, s.guest.name);
});

test("Undo after Drop it and draft a note to them from the held line on Today: no note and no approval for it is left", async ({ page }) => {
  test.setTimeout(120_000);
  const s = await seeded(page);
  const queue = (await (await page.request.get("api/today/queue")).json()) as Array<{ kind: string; held?: { ask?: string; item: string; told?: string[] } }>;
  const held = queue.find((l) => l.kind === "held" && l.held?.ask === "drop" && (l.held.told ?? []).length > 0)?.held;
  expect(held, "Today has a held drop of a to-do that reached people").toBeTruthy();
  await openScreen(page, "today");
  const line = page.getByRole("group", { name: `Drop '${held!.item}'?` });
  await expect(line).toBeVisible(LOADED);
  await expect(line).toContainText("goes only after you approve it separately");
  await line.getByRole("button", { name: DROP, exact: true }).click();
  await expect(toast(page)).toContainText("is drafted, and goes only after you approve it", LOADED);
  expect((await waiting(page)).length).toBe(1);
  await toast(page).getByRole("button", { name: "Undo" }).click();
  await expect(toast(page)).toContainText("Undone.", LOADED);
  await expectNoNote(page, s.guest.name);
});

test("an edited note that was never approved is taken back by Undo, edited or not", async ({ page }) => {
  test.setTimeout(120_000);
  const s = await seeded(page);
  await dropFromRow(page, s.edited.text);
  const [note] = await waiting(page);
  const edited = await page.request.post(`api/acts/${note.id}/edit`, { data: { read_version: note.version, parts: { ...note.parts, body: `${note.parts.body}\n\nOne more line the person wrote.` } } });
  expect(edited.ok()).toBe(true);
  expect((await waiting(page)).map((a) => a.status)).toEqual(["draft"]);
  await toast(page).getByRole("button", { name: "Undo" }).click();
  await expect(toast(page)).toContainText("Undone.", LOADED);
  await expectNoNote(page, s.guest.name);
});

test("an approved note stays after Undo, the toast says it can still go out, and Withdraw it stops it", async ({ page }) => {
  test.setTimeout(120_000);
  const s = await seeded(page);
  await dropFromRow(page, s.approved.text);
  await toast(page).hover(); // the message stays while the pointer is on it, however long the approval below takes
  const [note] = await waiting(page);
  const opened = (await (await page.request.get(`api/acts/${note.id}`)).json()) as Act;
  const yes = await page.request.post(`api/acts/${note.id}/approve`, {
    data: { fingerprint: opened.fingerprint, acknowledged: opened.recipients.filter((r) => (r.reasons ?? []).length > 0).map((r) => r.key) },
  });
  expect(yes.ok()).toBe(true);
  expect((await waiting(page)).map((a) => a.status)).toEqual(["approved"]);
  await toast(page).getByRole("button", { name: "Undo" }).click();
  // Not "Undone." alone: the note was approved, so it can still go out, and the toast offers to stop it.
  await expect(toast(page)).toContainText("is approved and not sent yet, so it can still go out", LOADED);
  await expect(toast(page)).not.toContainText("Withdrawn");
  await toast(page).getByRole("button", { name: "Withdraw it" }).click();
  await expect(toast(page)).toContainText("Withdrawn. The note will not go out.", LOADED);
  await expectNoNote(page, s.guest.name);
  const delivered = ((await (await page.request.get("__e2e/drop-note")).json()) as { delivered: unknown[] }).delivered;
  expect(delivered, "nothing went out").toEqual([]);
});

// From the drop to the note in one press (S-2673): the toast that says a note is drafted has the button that opens it, beside Undo.
test("the toast after a drop on Today names who gets the note and its button opens that note in Follow-ups, with Undo beside it", async ({ page }) => {
  test.setTimeout(120_000);
  const s = await seeded(page);
  const queue = (await (await page.request.get("api/today/queue")).json()) as Array<{ kind: string; held?: { ask?: string; item: string; drop_notes?: { to: string[]; no_address: string[] } | null } }>;
  const held = queue.find((l) => l.kind === "held" && l.held?.ask === "drop" && (l.held.drop_notes?.to ?? []).length > 0)?.held;
  expect(held, "Today has a held drop of a to-do that reached someone with an address").toBeTruthy();
  await openScreen(page, "today");
  const line = page.getByRole("group", { name: `Drop '${held!.item}'?` });
  await expect(line).toContainText(`A note to ${held!.drop_notes!.to.join(", ")} is drafted`, LOADED);
  await line.getByRole("button", { name: DROP, exact: true }).click();
  await expect(toast(page)).toContainText(`A note to ${held!.drop_notes!.to.join(", ")} is drafted, and goes only after you approve it.`, LOADED);
  await expect(toast(page).getByRole("button", { name: "Undo" })).toBeVisible();
  await toast(page).getByRole("button", { name: "Open the note" }).click();
  // The note itself is open where it waits: its words name the to-do that was dropped.
  await expect(page).toHaveURL(/#work\/followups/);
  await expect(page.getByRole("region", { name: "What will go" })).toContainText(held!.item, LOADED);
  // A pressed button closes its toast; the last change is still undone from the keyboard.
  await page.keyboard.press("u");
  await expect(toast(page)).toContainText("Undone.", LOADED);
  await expectNoNote(page, s.guest.name);
});

test("a drop told to someone with no address on file promises no note, before the press and after it, and says to tell them yourself", async ({ page }) => {
  test.setTimeout(120_000);
  const s = await seeded(page);
  const person = async () => ((await (await page.request.get("api/people")).json()) as Array<{ id: string; how_to_reach?: Record<string, string[]> }>).find((p) => p.id === s.guest.id);
  const kept = (await person())?.how_to_reach ?? {};
  expect((await page.request.post(`api/people/${s.guest.id}`, { data: { how_to_reach: {} } })).ok()).toBe(true);
  try {
    const menu = await findRow(page, s.row.text);
    await menu.click();
    await page.getByRole("menuitem", { name: "Drop", exact: true }).click();
    const why = page.getByRole("textbox", { name: "Why isn't it needed?" });
    await expect(why).toBeFocused(LOADED);
    await why.fill("Handled another way");
    await expect(page.getByText(`${s.guest.name} has no address on file, so tell them yourself.`)).toBeVisible();
    await expect(page.getByRole("button", { name: DROP, exact: true })).toHaveCount(0);
    await page.getByRole("button", { name: "Drop it", exact: true }).click();
    await expect(toast(page)).toContainText(`Dropped. ${s.guest.name} has no address on file, so tell them yourself.`, LOADED);
    await expect(toast(page).getByRole("button", { name: "Open the note" })).toHaveCount(0);
    expect(await waiting(page)).toEqual([]);
    await toast(page).getByRole("button", { name: "Undo" }).click();
    await expect(toast(page)).toContainText("Undone.", LOADED);
  } finally {
    await page.request.post(`api/people/${s.guest.id}`, { data: { how_to_reach: kept } });
  }
});
