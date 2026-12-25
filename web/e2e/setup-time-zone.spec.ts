// S-2284, a person's path: a fresh install, London picked as the time zone in setup, a job added, and the job's page lists the bank
// holidays of that place, with no restart asked for on the way. The workspace's files are as the app made them.
import { expect } from "@playwright/test";
import { test } from "./test";
import { pressStart } from "./journey-helpers";

const LOADED = { timeout: 30_000 };
const TOKEN = "e2e-token";

test("London chosen in setup brings its bank holidays, and no restart is asked for (S-2284)", async ({ page }) => {
  const headers = { Authorization: `Bearer ${TOKEN}` };
  const status = async () => (await (await page.request.get("api/status", { headers })).json()) as { restart_needed: unknown; restart_for: string[] };
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`?token=${TOKEN}`);
  await expect(page.getByRole("heading", { level: 1, name: "Getting started" })).toBeVisible(LOADED);
  await pressStart(page);
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", { level: 2, name: "You", exact: true })).toBeVisible(LOADED);
  const zone = main.getByRole("combobox", { name: "Your time zone" });
  await zone.click();
  await expect(page.getByRole("listbox")).toBeVisible();
  await page.keyboard.type("london");
  await page.keyboard.press("Enter");
  await expect(zone).toHaveText(/London/);
  await main.getByLabel("Your full name").fill("Robin Ashdown");
  await main.getByRole("button", { name: "Continue" }).click();
  await expect(main.getByRole("heading", { level: 2, name: "What it's for" })).toBeVisible(LOADED);
  await main.getByRole("checkbox", { name: "A job" }).check();
  await main.getByRole("textbox", { name: "What is your employer called?" }).fill("Example Employer");
  await main.getByRole("button", { name: "Continue" }).click();
  await expect(main.getByRole("heading", { level: 2, name: "Your AI account" })).toBeVisible(LOADED);

  // The job's page: its holidays are the ones of the place the time zone is in.
  const projects = (await (await page.request.get("api/projects", { headers })).json()) as Array<{ id: string; name: string }>;
  const job = projects.find((p) => p.name === "Example Employer")!.id;
  await page.evaluate((id) => {
    window.location.hash = `#records/project/${id}`;
  }, job);
  const holidays = page.locator("[data-side-holidays]");
  await holidays.getByRole("button", { name: "Change" }).click(LOADED);
  await expect(holidays.getByText("Early May Bank Holiday", { exact: true })).toBeVisible();
  await expect(holidays.getByText("Boxing Day", { exact: true })).toBeVisible();
  await expect(holidays.getByText("Thanksgiving", { exact: true })).toHaveCount(0);

  // Nothing waits for a restart: not in the app's own state, and not on Today.
  expect(await status()).toMatchObject({ restart_needed: null, restart_for: [] });
  await page.evaluate(() => {
    window.location.hash = "#today";
  });
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
  await expect(page.getByText(/Restart (the app|needed|now|to resume)/i)).toHaveCount(0);
});
