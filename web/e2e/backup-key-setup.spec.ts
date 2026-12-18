// S-1110, a person's path: a fresh install, the Backups step, a cloud drive found on the computer, Continue. The key is made and
// shown once with words to save it; nothing is written to the drive until the person says it is saved; the first copy is then
// made, locked, and Settings says so. A made-up cloud drive folder is put in the app's home folder, where the app looks for one.
import { mkdirSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { expect } from "@playwright/test";
import { test } from "./test";
import { fakeAddress, pressStart, showSteps, type Info } from "./journey-helpers";

const FAKE = fakeAddress("JOURNEY_BACKUP_KEY_FAKE_PORT", 8831);
const LOADED = { timeout: 30_000 };

test("a cloud drive chosen on the Backups step makes a key shown once, and the first copy waits for it and is locked (S-1110)", async ({ page }) => {
  const info = (await (await fetch(`${FAKE}/__e2e/info`)).json()) as Info;
  const drive = join(info.home, "Dropbox");
  mkdirSync(drive, { recursive: true });
  const headers = { Authorization: `Bearer ${info.token}` };
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`?token=${info.token}`);
  await expect(page.getByRole("heading", { level: 1, name: "Getting started" })).toBeVisible(LOADED);
  await pressStart(page);
  await showSteps(page);
  await page.getByRole("navigation", { name: /steps/i }).locator('button[data-screen="backup"]').click();
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", { level: 2, name: "Backups" })).toBeVisible(LOADED);
  // The drive found is the one chosen; Continue saves it.
  await expect(main.getByRole("radio", { name: /Dropbox/ })).toBeChecked(LOADED);
  await main.getByRole("button", { name: "Continue" }).click();

  // The key is shown once, with plain words, and the step does not go on until the person says it is saved.
  const made = main.locator("[data-made-key]");
  await expect(made).toBeVisible(LOADED);
  await expect(made).toContainText(/password manager/);
  const key = await made.locator("input").inputValue();
  expect(key.length).toBeGreaterThanOrEqual(16);
  await expect(main.getByRole("heading", { level: 2, name: "Backups" })).toBeVisible();
  // Nothing has been written to the drive: no copy before the person has the key.
  const copiesIn = (folder: string): string[] => {
    try {
      return readdirSync(folder, { recursive: true, encoding: "utf8" }).filter((name) => /\d{8}-\d{6}/.test(name));
    } catch {
      return [];
    }
  };
  expect(copiesIn(drive)).toEqual([]);
  const before = (await (await page.request.get("api/backups", { headers })).json()) as { copies: Array<{ local?: boolean }> };
  expect(before.copies.filter((c) => !c.local)).toEqual([]);

  await main.getByRole("button", { name: "I've saved it" }).click();
  await expect(main.getByRole("heading", { level: 2, name: "Where things stand" })).toBeVisible(LOADED);
  // The key is never shown again: not on this page, nor in what the app sends back.
  await expect(page.locator("body")).not.toContainText(key);
  expect(await (await page.request.get("api/backup-key", { headers })).text()).not.toContain(key);
  expect(await (await page.request.get("api/settings", { headers })).text()).not.toContain(key);

  // The first copy was made after that, and it is locked.
  const after = (await (await page.request.get("api/backups", { headers })).json()) as { copies: Array<{ local?: boolean; encrypted: boolean }> };
  const off = after.copies.filter((c) => !c.local);
  expect(off.length).toBe(1);
  expect(off[0].encrypted).toBe(true);
  expect(copiesIn(drive).length).toBeGreaterThan(0);
});

// S-1120: a workspace whose backups already go to a folder with no key is asked once. The folder is put in the settings the way an
// older install had it; Today says "Lock your backups", the line opens Settings, Backups, "Make one for me" makes the key and shows it
// once, and the line is gone. (Runs after the test above, which takes the walkthrough past its Backups step.)
test("a folder with no key is one Today line that opens Settings, Backups, and a made key removes it (S-1120)", async ({ page }) => {
  test.setTimeout(120_000);
  const info = (await (await fetch(`${FAKE}/__e2e/info`)).json()) as Info;
  const headers = { Authorization: `Bearer ${info.token}` };
  const folder = join(info.home, "UnlockedBackups");
  mkdirSync(folder, { recursive: true });
  const fingerprint = async () => ((await (await page.request.get("api/settings", { headers })).json()) as { fingerprint: string }).fingerprint;
  const saved = await page.request.post("api/settings", {
    headers,
    data: { changes: { "storage.backups.targets": [{ path: folder, label: "Plain folder" }] }, reset: ["storage.backups.encrypt"], fingerprint: await fingerprint() },
  });
  expect(saved.ok(), await saved.text()).toBeTruthy();
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`?token=${info.token}#today`);
  const line = page.locator('[data-queue-line="backup"][data-line-key="backup_lock"]');
  await expect(line).toBeVisible(LOADED);
  await expect(line).toContainText("Lock your backups");
  await line.getByRole("button", { name: "Lock them" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible(LOADED);
  const main = page.getByRole("main");
  await main.getByRole("button", { name: "Make one for me" }).click();
  const made = main.locator("[data-made-key]");
  await expect(made).toBeVisible(LOADED);
  const key = await made.locator("input").inputValue();
  expect(key.length).toBeGreaterThanOrEqual(16);
  expect(await (await page.request.get("api/settings", { headers })).text()).not.toContain(key);
  // With a key set the line is gone, and it does not come back.
  await page.goto(`?token=${info.token}#today`);
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
  await expect(line).toHaveCount(0, LOADED);
});
