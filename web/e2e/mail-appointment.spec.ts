// An appointment the assistant read from a mail (S-2170, design 5.1, 6.33): it is an entry the app keeps, on no calendar, so its page
// offers what an entry the person typed does. Called off there, it leaves the Schedule's day, and Undo puts it back. The server is
// seeded as the repeating meetings' is (`--repeating`), one of its own; /__e2e/repeating says what the appointment is called.
import { expect, type Page } from "@playwright/test";
import { checkAccessibility, collectProblems } from "./journey-helpers";
import { openScreen, PAGE_LOAD } from "./open-screen";
import { test } from "./test";

const card = (page: Page, title: string) => page.locator("main ul[data-day] button[data-entry-key]").filter({ hasText: title });
const choose = async (page: Page, what: string) => {
  await page.getByRole("button", { name: /More actions for Change this event/ }).click();
  await page.getByRole("menuitem", { name: what, exact: true }).click();
};

test("an appointment read from a mail is called off or removed on its page, leaves the Schedule and comes back with Undo", async ({ page }) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  const { mailed, booking } = (await (await page.request.get("/__e2e/repeating")).json()) as { mailed: string; booking: string };
  await page.setViewportSize({ width: 1440, height: 900 });
  const undo = page.getByRole("button", { name: "Undo" });
  // Inside the app, so the change can still be undone: the message with its Undo goes on a move to another screen, and the key still undoes it.
  const toSchedule = async () => {
    await page.evaluate(() => (window.location.hash = "#schedule"));
    await expect(page.locator("main ul[data-day]").first()).toBeVisible(PAGE_LOAD);
  };
  const openPage = async () => {
    await openScreen(page, `records/event/${booking}`);
    await expect(page.getByRole("heading", { level: 1, name: mailed })).toBeVisible(PAGE_LOAD);
  };

  await openScreen(page, "schedule");
  await expect(card(page, mailed)).toHaveCount(1, PAGE_LOAD);
  await expect(card(page, mailed)).not.toContainText("called off");

  // Called off: it waits for a new date, so the Schedule shows it as paused and never as a meeting that is on.
  await openPage();
  await page.getByRole("button", { name: /More actions for Change this event/ }).click();
  expect(await page.getByRole("menuitem").allTextContents()).toEqual(expect.arrayContaining(["Move to another time…", "Call it off", "Remove this entry"]));
  await checkAccessibility(page);
  await page.keyboard.press("Escape");
  await choose(page, "Call it off");
  await expect(undo).toBeVisible();
  await toSchedule();
  await expect(card(page, mailed)).toContainText("Paused: called off", PAGE_LOAD);
  await page.keyboard.press("u");
  await expect(card(page, mailed)).not.toContainText("called off", PAGE_LOAD);

  expect(problems).toEqual([]);

  // Removed: it is gone from the Schedule, and Undo brings it back as it was.
  await openPage();
  // The page still open on the removed entry asks for it once more and is told it isn't there; nothing else may be missing.
  const missing: string[] = [];
  page.on("response", (r) => {
    if (r.status() >= 400) missing.push(`${r.status()} ${r.url()}`);
  });
  await choose(page, "Remove this entry");
  await expect(undo).toBeVisible();
  await toSchedule();
  await expect(card(page, mailed)).toHaveCount(0);
  await page.keyboard.press("u");
  await expect(card(page, mailed)).toHaveCount(1, PAGE_LOAD);
  await expect(card(page, mailed)).not.toContainText("called off");
  expect(missing.filter((x) => !(x.startsWith("404 ") && x.includes(booking)))).toEqual([]);
  expect(problems.filter((x) => !x.includes("status of 404"))).toEqual([]);
});
