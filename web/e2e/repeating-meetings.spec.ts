// A person whose calendars hold meetings that repeat, end to end in a browser (S-2240, S-2243, design 6.32): the briefing says a
// series somebody sent is new in one line and a series that moved in one line, never one line for each date; and Today has one line to
// prepare for a meeting that sits on two calendars. The server (`--repeating`) reads two real calendar files on four mornings in a row;
// /__e2e/repeating says what the meetings are called.
import { expect, type Page } from "@playwright/test";
import { checkAccessibility, collectProblems } from "./journey-helpers";
import { openScreen, PAGE_LOAD } from "./open-screen";
import { test } from "./test";
import { laidOut } from "./overflow";

interface Seeded {
  enabled: boolean;
  held: string;
  sent: string;
  moved: string;
  organizer: string;
}

const seeded = async (page: Page): Promise<Seeded> => {
  const found = await (await page.request.get("/__e2e/repeating")).json();
  expect(found.enabled).toBe(true);
  return found;
};

/** How often some words are on part of the page. */
const times = async (page: Page, part: string, words: string) => (await page.locator(part).innerText()).split(words).length - 1;

test("the briefing says a new series and a moved one in one line each, and nothing of the series that was there before", async ({ page }) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  const { held, sent, moved, organizer } = await seeded(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "today");
  const card = page.locator("[data-brief]");
  await card.getByRole("button", { name: "Read the briefing" }).click();
  const briefing = page.locator("[data-briefing]");
  await expect(briefing.getByText(`${organizer} invited you to ${sent}, which repeats, starting`).first()).toBeVisible(PAGE_LOAD);
  await expect(briefing.locator('[data-line^="invitation:"]')).toHaveCount(2);
  expect(await times(page, "[data-briefing]", "invited you")).toBe(1);
  await expect(briefing.locator('[data-line$=":moved"]')).toContainText(new RegExp(`${moved} moved from .* to .*, and later dates too`));
  await expect(briefing.locator('[data-line^="invitation:"]').filter({ hasText: held })).toHaveCount(0);
  // The meeting later today is on both calendars: one line to prepare for it.
  await expect(briefing.locator('[data-line^="prepare:"]').filter({ hasText: held })).toHaveCount(1);
  await checkAccessibility(page);
  expect(problems).toEqual([]);
});

test("Today has one line to prepare for a meeting that is on two calendars, and it opens that date's page", async ({ page }) => {
  const { held, organizer } = await seeded(page);
  await openScreen(page, "today");
  const line = page.getByRole("group", { name: `Prepare for ${held}` });
  await expect(line).toHaveCount(1, PAGE_LOAD);
  await expect(line).toContainText(`with ${organizer}`);
  await line.getByRole("button", { name: "Open prep" }).click();
  await expect(page.getByRole("heading", { level: 1, name: held })).toBeVisible(PAGE_LOAD);
  await expect(page.getByRole("region", { name: "Before the meeting" })).toContainText("Send the paper sizes");
});

test("each date of a repeating meeting has its own prep note on its page, and Edit starts from it (S-2565)", async ({ page }) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  await openScreen(page);
  const today = ((await (await page.request.get("api/schedule")).json()) as { today: string }).today;
  const title = "Morning kiln check";
  const made = await page.request.post("api/calendar/meetings", { data: { what: title, day: today, time: "16:00", until: "16:30", repeat: "day" } });
  const { entry } = (await made.json()) as { entry: string };
  const dateAfter = (days: number) => `${new Date(Date.parse(`${today}T00:00:00Z`) + days * 86_400_000).toISOString().slice(0, 10)}T16:00:00+00:00`;
  const [first, second, third] = [0, 1, 2].map(dateAfter);
  const section = page.locator(".text-section").filter({ has: page.getByRole("heading", { name: /prep/i }) });
  const visit = async (date: string) => {
    await openScreen(page, `records/event/${encodeURIComponent(`${entry}@${date}`)}`);
    await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible(PAGE_LOAD);
    await expect(section).toBeVisible(PAGE_LOAD);
  };
  const write = async (date: string, before: string, words: string) => {
    await visit(date);
    await section.getByRole("button", { name: /^(Edit|Write it)$/ }).click();
    const field = section.getByRole("textbox");
    await expect(field).toHaveValue(before);
    await field.fill(words);
    await section.getByRole("button", { name: "Save" }).click();
    await expect(section.locator(".text-body")).toHaveText(words);
  };
  await write(first, "", "Raise the budget.");
  await write(second, "", "Ask about the ink.");
  await visit(first);
  await expect(section.locator(".text-body")).toHaveText("Raise the budget.");
  await expect(section).not.toContainText("Ask about the ink.");
  await expect(section.getByText(/Shown now/)).toHaveCount(1);
  await write(first, "Raise the budget.", "Raise the budget first.");
  await visit(second);
  await expect(section.locator(".text-body")).toHaveText("Ask about the ink.");
  await visit(third);
  await expect(section.locator(".text-body")).toHaveCount(0);
  await section.getByRole("button", { name: "Edit" }).click();
  await expect(section.getByRole("textbox")).toHaveValue("");
  await section.getByRole("button", { name: "Cancel" }).click();
  // The page with the most on it fits a narrow window.
  await page.setViewportSize({ width: 390, height: 844 });
  await laidOut(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  await checkAccessibility(page);
  expect(problems).toEqual([]);
});

test("a to-do typed with its day in a capital is due on it, and a name that ends in Today stays in the title (S-2575, S-2576)", async ({ page }) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  await openScreen(page, "work/open");
  const today = ((await (await page.request.get("api/schedule")).json()) as { today: string }).today;
  const tomorrow = new Date(Date.parse(`${today}T00:00:00Z`) + 86_400_000).toISOString().slice(0, 10);
  const field = page.getByRole("textbox", { name: "Add a to-do" });
  const found = page.locator("[data-date-found]");
  const add = async (typed: string, saved: string, due: string | null) => {
    const sent = page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/api/todos"));
    await field.press("Enter");
    const body = (await sent).postDataJSON() as { text: string; when?: string };
    expect([typed, body.text, body.when ?? null]).toEqual([typed, saved, due]);
    await expect(field).toHaveValue("");
  };
  await field.fill("Call Mum Tomorrow");
  await expect(found).toContainText("The title will be “Call Mum”.");
  await add("Call Mum Tomorrow", "Call Mum", tomorrow);
  await field.fill("Pay ACME Today");
  await expect(found).toContainText("Due");
  await add("Pay ACME Today", "Pay ACME Today", today);
  // A name reads as a day too, so the row offers to drop it.
  await field.fill("Send the note to USA Today");
  await found.getByRole("button", { name: /Today/ }).click();
  await expect(found).toHaveCount(0);
  await add("Send the note to USA Today", "Send the note to USA Today", null);
  await field.fill("Renew the passport by 5 Jan");
  await expect(found).toContainText("Jan 5");
  await expect(found).not.toContainText("The time");
  // Entered right after the last letter, a day nobody can read is said in the toast.
  await field.fill("");
  await field.pressSequentially("Send the papers by mid-June");
  await field.press("Enter");
  await expect(page.getByText("No day was read from “by mid-June”.").first()).toBeVisible();
  await expect(field).toHaveValue("");
  expect(problems).toEqual([]);
});
