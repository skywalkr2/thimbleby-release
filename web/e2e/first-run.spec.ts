// The live first run (the audit's review 07, S-1796 to S-1805): a fresh install with no AI account, walked in a browser the way the
// reviewer walked it. Each test is one finding's path, in the order a person meets them; they share the workspace, so each starts
// where the one before left it.
import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { expect, type Locator, type Page } from "@playwright/test";
import { test } from "./test";
import { leaveOut, pressStart, showSteps, toToday, type Info } from "./journey-helpers";
import { choose } from "./choose";

const FAKE = `http://127.0.0.1:${process.env.JOURNEY_FIRST_RUN_FAKE_PORT ?? 8861}`;
const LOADED = { timeout: 30_000 };

async function info(): Promise<Info> {
  return (await (await fetch(`${FAKE}/__e2e/info`)).json()) as Info;
}

async function openStep(page: Page, screen: string): Promise<Locator> {
  await showSteps(page);
  await page.getByRole("navigation", { name: /steps/i }).locator(`button[data-screen="${screen}"]`).click();
  return page.getByRole("main");
}

async function start(page: Page, hash = ""): Promise<Info> {
  const found = await info();
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`?token=${found.token}${hash}`);
  return found;
}

const savedZone = async (page: Page, token: string): Promise<string> => {
  const settings = (await (await page.request.get("api/settings", { headers: { Authorization: `Bearer ${token}` } })).json()) as { items: Array<{ key: string; value: unknown }> };
  return String(settings.items.find((i) => i.key === "workspace.user.timezone")?.value ?? "");
};

test("a city typed into the time zone list, with a space, with the list open or closed, picks that city (S-1797)", async ({ page }) => {
  const { token } = await start(page);
  await expect(page.getByRole("heading", { level: 1, name: "Getting started" })).toBeVisible(LOADED);
  await pressStart(page);
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", { level: 2, name: "You" })).toBeVisible(LOADED);
  const zone = main.getByRole("combobox", { name: "Your time zone" });
  // Still a drop-down list: no box to type into.
  await expect(main.getByRole("searchbox")).toHaveCount(0);
  // The list open, a two-word city typed: the space is part of the name, never a choice of whatever is under the cursor.
  await zone.click();
  await expect(page.getByRole("listbox")).toBeVisible();
  await page.keyboard.type("los angeles");
  await page.keyboard.press("Enter");
  await expect(zone).toHaveText(/Los Angeles/);
  await zone.click();
  await expect(page.getByRole("listbox")).toBeVisible();
  await page.keyboard.type("new york");
  await page.keyboard.press("Enter");
  await expect(zone).toHaveText(/New York/);
  // The list closed, the cursor on it: the first letter opens it and is kept.
  await expect(zone).toBeFocused();
  await page.keyboard.type("paris");
  await page.keyboard.press("Enter");
  await expect(zone).toHaveText(/Paris/);
  await main.getByLabel("Your full name").fill("Robin Ashdown");
  await main.getByRole("button", { name: "Continue" }).click();
  await expect(main.getByRole("heading", { level: 2, name: "What it's for" })).toBeVisible(LOADED);
  expect(await savedZone(page, token)).toBe("Europe/Paris");
});

test("a city the time zone list has no zone for goes to the zone it keeps, one it doesn't know changes nothing and says so, and names are today's (S-1966, S-1967)", async ({ page }) => {
  await start(page);
  await pressStart(page);
  const main = await openStep(page, "you");
  const zone = main.getByRole("combobox", { name: "Your time zone" });
  await expect(zone).toHaveText(/Paris/, LOADED);
  // Typed as the reviewer typed them, 30 ms between letters, with the list open and closed.
  for (const [typed, city] of [["seattle", "Los Angeles"], ["mumbai", "Kolkata"], ["beijing", "Shanghai"], ["san francisco", "Los Angeles"], ["washington", "New York"], ["delhi", "Kolkata"], ["calcutta", "Kolkata"], ["india", "Kolkata"], ["kiev", "Kyiv"]]) {
    for (const how of ["open", "closed"]) {
      if (how === "open") {
        await zone.click();
        await expect(page.getByRole("listbox")).toBeVisible();
      } else await zone.focus();
      await page.keyboard.type(typed, { delay: 30 });
      await page.keyboard.press("Enter");
      await expect(page.getByRole("listbox")).toHaveCount(0);
      await expect(zone).toHaveText(new RegExp(`^${city} `));
    }
  }
  // The zone's name is the one it goes by now.
  await expect(zone).toHaveText(/^Kyiv \(Eastern European time\)/);
  // A name the list doesn't know: the cursor goes back to the choice there is, the list says so, and Enter changes nothing.
  const panel = page.locator("[data-select-panel]");
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 900 });
    for (const how of ["open", "closed"]) {
      if (how === "open") await zone.click();
      else await zone.focus();
      await page.keyboard.type("atlantis", { delay: 30 });
      const said = panel.getByRole("status");
      await expect(said).toHaveText("No city in this list starts with “atlantis”, so nothing changed. Pick a city that keeps the same time as yours.");
      await page.keyboard.press("Enter");
      await expect(said).toBeVisible();
      await expect(panel.locator("[data-active]")).toHaveText(/^Kyiv/);
      await expect(panel.locator("[data-active]")).toBeInViewport();
      // The words fit the panel and the page: nothing is wider than what holds it.
      expect(await panel.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
      await page.keyboard.press("Escape");
      await expect(zone).toHaveText(/^Kyiv /);
    }
  }
});

test("arrow keys move along the AI service cards, Enter chooses and the cursor goes to the form, and Enter in the address checks it (S-1802, S-1805)", async ({ page }) => {
  const found = await start(page);
  await pressStart(page);
  const main = await openStep(page, "ai");
  await expect(main.getByRole("heading", { level: 2, name: "Your AI account" })).toBeVisible(LOADED);
  const cards = main.locator('input[type="radio"][name^="ai-kind"]');
  await cards.first().focus();
  const firstValue = await cards.first().getAttribute("value");
  await page.keyboard.press("ArrowRight");
  // Moving is not choosing: the cursor is on the next card and nothing is chosen.
  await expect(cards.nth(1)).toBeFocused();
  await expect(main.getByRole("button", { name: "Choose a different service" })).toHaveCount(0);
  for (let i = 0; i < (await cards.count()); i++) await expect(cards.nth(i)).not.toBeChecked();
  await page.keyboard.press("ArrowLeft");
  await expect(cards.first()).toBeFocused();
  await page.keyboard.press("Enter");
  // Chosen: the cursor is on the form's heading, and back on the same card when the person chooses again.
  const chosen = main.locator("h3.chosen-service-name");
  await expect(chosen).toBeFocused(LOADED);
  await main.getByRole("button", { name: "Choose a different service" }).click();
  await expect(main.locator(`input[type="radio"][name^="ai-kind"][value="${firstValue}"]`)).toBeFocused();
  // Another service: Enter in its address box checks the address, as Enter in the key box does.
  await main.getByRole("radio", { name: /Something else/ }).check();
  await main.getByRole("button", { name: /^Another service/ }).click();
  await main.getByLabel(/^Another service/).click();
  const address = main.getByLabel("Service address");
  await address.fill(found.ai_base_url);
  const asked = page.waitForRequest((r) => r.url().includes("/api/ai/") && r.method() === "POST");
  await address.press("Enter");
  await asked;
  await expect(main.getByText(/^Works\. The check passed\.$|couldn't|can't|isn't/).first()).toBeVisible(LOADED);
  await expect(address).toBeFocused();
  await main.getByRole("button", { name: "Choose a different service" }).click();
  await leaveOut(page, main);
  await expect(main.getByRole("heading", { level: 2, name: "Your AI account" })).toHaveCount(0, LOADED);
});

test("with AI and mail left out, a step the person opens again is where a reload comes back, never an empty wait for a reading (S-1798)", async ({ page }) => {
  await start(page);
  await pressStart(page);
  let main = await openStep(page, "mail");
  await expect(main.getByRole("heading", { level: 2, name: "Mail and calendar" })).toBeVisible(LOADED);
  await leaveOut(page, main);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  main = await openStep(page, "ai");
  await expect(main.getByRole("heading", { level: 2, name: "Your AI account" })).toBeVisible(LOADED);
  // Choosing a card replaces the list with its form, so it is clicked, not checked.
  await main.locator('input[type="radio"][name^="ai-kind"]').first().click();
  await expect(main.locator("h3.chosen-service-name")).toBeVisible(LOADED);
  await page.reload();
  await expect(main.getByRole("heading", { level: 2, name: "Your AI account" })).toBeVisible(LOADED);
  await expect(main.getByRole("heading", { level: 2, name: "First reading" })).toHaveCount(0);
});

test("on the AI step left out before, a filled-in form is never dropped: Continue is held with the form's own reason until it is answered or let go (S-1965)", async ({ page }) => {
  const found = await start(page);
  await pressStart(page);
  const main = await openStep(page, "ai");
  await expect(main.getByRole("heading", { level: 2, name: "Your AI account" })).toBeVisible(LOADED);
  const carry = main.getByRole("button", { name: "Continue" });
  // Untouched, the step goes on as it is.
  await expect(carry).toBeEnabled();
  await main.getByRole("radio", { name: /Something else/ }).check();
  await main.getByRole("button", { name: /^Another service/ }).click();
  await main.getByLabel(/^Another service/).click();
  await expect(carry).toBeDisabled();
  await main.locator("#ai-key").fill("a-made-up-key");
  await main.getByLabel("Service address").fill(found.ai_base_url);
  await main.getByLabel("Service address").press("Enter");
  await expect(main.getByText("Works. The check passed.")).toBeVisible(LOADED);
  // The check passed and the question about private mail is not answered: held with that reason, and nothing is lost.
  await expect(carry).toBeDisabled();
  await expect(carry).toHaveAccessibleDescription("Choose Yes or No above.");
  await expect(main.getByText("Choose Yes or No above.")).toBeVisible();
  // Letting the form go frees Continue; no account was made.
  await main.getByRole("button", { name: "Choose a different service" }).click();
  await expect(carry).toBeEnabled();
  await carry.click();
  await expect(main.getByRole("heading", { level: 2, name: "Your AI account" })).toHaveCount(0, LOADED);
  const accounts = (await (await page.request.get("api/ai/accounts", { headers: { Authorization: `Bearer ${found.token}` } })).json()) as unknown[];
  expect(accounts).toEqual([]);
});

test("a folder added on the mail step is listed there with Continue, the toast says it waits for an AI account, and an add-on the product ships names the product as maker and asks no key (S-1801, S-1804)", async ({ page }) => {
  const found = await start(page);
  await pressStart(page);
  const main = await openStep(page, "mail");
  await expect(main.getByRole("heading", { level: 2, name: "Mail and calendar" })).toBeVisible(LOADED);
  // The catalog's mail add-on is the product's own: it is named as the maker, and it asks the person for no key.
  const access = main.getByText("What it can access").first();
  await expect(access).toBeVisible(LOADED);
  await access.click();
  const details = access.locator("xpath=..");
  await expect(details).toContainText(/Made by Thimbleby/);
  await expect(details).not.toContainText(/Made by Example/);
  await expect(details).not.toContainText(/key from you|keys from you/);
  // A folder added here, as the reviewer did, through the step's own form.
  await main.getByText("Use a mailbox with an app password instead").click();
  await main.getByRole("button", { name: "Add mail, calendar or folder" }).click();
  const form = page.getByRole("form", { name: "Add mail, calendar or folder" });
  await expect(form).toBeVisible(LOADED);
  await form.getByRole("radio", { name: /^A folder/ }).click();
  if ((await form.getByRole("button", { name: "Continue" }).count()) > 0) await form.getByRole("button", { name: "Continue" }).click();
  await form.getByLabel("Folder", { exact: true }).fill(found.source_folder);
  const name = found.source_folder.split(/[\\/]/).filter(Boolean).pop() ?? "";
  await form.getByRole("button", { name: "Add connection", exact: true }).click();
  // With no AI account the toast says the folder waits for one, never that it is read within a minute.
  await expect(page.getByText(`Added ${name}. It waits until you add an AI account.`)).toBeVisible(LOADED);
  const rows = main.getByRole("list", { name: "What you connected" });
  await expect(rows.getByRole("button", { name: `Remove ${name}` })).toBeVisible(LOADED);
  await expect(main.locator("[data-besides-wait]")).toHaveText("Nothing added here is read until you add an AI account.");
  // No mail is connected, so nothing on the step says that mail keeps coming in or that accounts are being read (S-1969).
  await expect(main.getByText(/keeps coming in/)).toHaveCount(0);
  await expect(main.getByRole("list", { name: "The accounts being read" })).toHaveCount(0);
  const carry = main.getByRole("button", { name: "Continue" });
  await expect(carry).toBeEnabled();
  await carry.click();
  await expect(main.getByRole("heading", { level: 2, name: "Mail and calendar" })).toHaveCount(0, LOADED);
});

test("an email mistyped on the People step, then corrected, adds the person (S-1796)", async ({ page }) => {
  await start(page);
  await pressStart(page);
  const main = await openStep(page, "people");
  await expect(main.getByRole("heading", { level: 2, name: "People" })).toBeVisible(LOADED);
  const addRow = main.getByRole("form", { name: "Add someone" });
  await addRow.getByLabel("Name").fill("Tam Okonkwo");
  await choose(addRow.getByLabel("Who they are"), { label: "your friend" });
  await page.screenshot({ path: test.info().outputPath("who-they-are.png") });
  const email = addRow.getByLabel(/^Email/);
  await email.fill("tam@okonkwo");
  const add = addRow.getByRole("button", { name: "Add", exact: true });
  await add.click();
  await expect(addRow.getByText("That doesn't look like an email address. Check it, or leave it empty.")).toBeVisible();
  await email.fill("tam@okonkwo.example.com");
  await expect(addRow.getByText("That doesn't look like an email address. Check it, or leave it empty.")).toHaveCount(0);
  await expect(add).toBeEnabled();
  await add.click();
  await expect(main.getByRole("region", { name: "The people in your life" }).getByRole("listitem").filter({ hasText: "Tam Okonkwo" })).toBeVisible(LOADED);
});

test("the folder chooser goes up from home to This computer, and a folder on the same disk as the work is said so (S-1800)", async ({ page }) => {
  await start(page);
  await pressStart(page);
  const main = await openStep(page, "backup");
  await expect(main.getByRole("heading", { level: 2, name: "Backups" })).toBeVisible(LOADED);
  const other = main.getByRole("radio", { name: /another folder|a folder of your own|Other/i });
  if (await other.count()) await other.first().check();
  await main.getByRole("button", { name: "Choose a folder" }).click();
  const dialog = page.getByRole("dialog", { name: "Choose a folder" });
  const trail = dialog.getByRole("navigation", { name: "Where you are" });
  await expect(trail.getByText("Your home folder")).toHaveAttribute("aria-current", "location", LOADED);
  const up = dialog.getByRole("button", { name: "Go up one folder" });
  await expect(up).toBeEnabled();
  await up.click();
  const places = dialog.getByRole("list", { name: "Your home folder and other drives" });
  await expect(places).toBeVisible(LOADED);
  await expect(trail.getByText("This computer")).toHaveAttribute("aria-current", "location");
  await expect(dialog.getByRole("button", { name: "Use this folder" })).toBeDisabled();
  await places.getByRole("button", { name: "Your home folder" }).click();
  await dialog.getByRole("button", { name: "offsite", exact: true }).click();
  await expect(trail.getByText("offsite")).toHaveAttribute("aria-current", "location");
  await dialog.getByRole("button", { name: "Use this folder" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(main.getByText(/It is on the same disk as your work, so a copy there is lost if that disk fails\./)).toBeVisible(LOADED);
});

test("a folder picked inside a cloud drive is never said to be on the same disk as the work (S-1968)", async ({ page }) => {
  const found = await start(page);
  mkdirSync(join(found.home, "Dropbox", "Backups"), { recursive: true });
  await pressStart(page);
  const main = await openStep(page, "backup");
  await expect(main.getByRole("heading", { level: 2, name: "Backups" })).toBeVisible(LOADED);
  await expect(main.getByRole("radio", { name: /Dropbox/ })).toBeVisible(LOADED);
  await main.getByRole("radio", { name: /another folder/i }).check();
  await main.getByRole("button", { name: "Choose a folder" }).click();
  const dialog = page.getByRole("dialog", { name: "Choose a folder" });
  await dialog.getByRole("button", { name: "Dropbox", exact: true }).click();
  await dialog.getByRole("button", { name: "Backups", exact: true }).click();
  await dialog.getByRole("button", { name: "Use this folder" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(main.getByText(/^That folder works\./)).toBeVisible(LOADED);
  await expect(main.getByText(/same disk/)).toHaveCount(0);
});

test("what is handed in with no AI account is counted on Today with the true reason, listed with its first words, and Remove takes it off (S-1803)", async ({ page }) => {
  const found = await start(page);
  const headers = { Authorization: `Bearer ${found.token}` };
  const handed = await page.request.post("api/handin", { headers, data: { note: "Call the plumber about the boiler on Friday" } });
  expect(handed.ok(), await handed.text()).toBeTruthy();
  await toToday(page);
  const line = page.locator('[data-queue-line="no_account"]');
  await expect(line).toBeVisible(LOADED);
  await expect(line).toContainText("1 thing you handed in waits until one is added: there is no AI account to read it.");
  const list = line.getByRole("list", { name: "What you handed in, waiting" });
  await expect(list).toContainText("Call the plumber about the boiler on Friday");
  await list.getByRole("button", { name: /Remove/ }).click();
  await expect(page.getByText("Removed. It won't be read.")).toBeVisible(LOADED);
  await expect(list).toHaveCount(0, LOADED);
  const waiting = (await (await page.request.get("api/handin/waiting", { headers })).json()) as unknown[];
  expect(waiting).toEqual([]);
});

test("a step opened again from Today offers Go to Today, a step left out goes on with Continue, and Today's setup lines stay (S-1799)", async ({ page }) => {
  await start(page, "#today");
  // Before: Today says what setup still lacks, the AI account and the backup folder among it.
  const kept = [page.locator('[data-queue-line="no_account"]'), page.locator('[data-queue-line="backup"]').first()];
  for (const line of kept) await expect(line).toBeVisible(LOADED);
  const group = page.getByRole("region", { name: /^Finish setting up/ });
  await group.getByRole("button", { name: "Continue setup" }).click();
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", { level: 2 })).toBeVisible(LOADED);
  // Opened again: a way back to Today, and Continue goes on (a step left out is not held back by its empty form).
  const toTodayButton = main.locator("[data-to-today]");
  await expect(toTodayButton).toBeVisible(LOADED);
  await expect(toTodayButton).toHaveText("Go to Today");
  await expect(main.getByRole("button", { name: /^(Continue|Skip for now)$/ }).last()).toBeEnabled();
  // The AI step, left out before and with nothing chosen: Continue is there and goes on.
  const ai = await openStep(page, "ai");
  await expect(ai.getByRole("heading", { level: 2, name: "Your AI account" })).toBeVisible(LOADED);
  await expect(ai.getByRole("button", { name: "Continue" })).toBeEnabled();
  await page.getByRole("navigation", { name: /steps/i }).locator('button[data-screen="backup"]').click();
  await expect(ai.getByRole("heading", { level: 2, name: "Backups" })).toBeVisible(LOADED);
  await ai.locator("[data-to-today]").click();
  // Looking at steps, and going back along them, took nothing off Today.
  for (const line of kept) await expect(line).toBeVisible(LOADED);
});
