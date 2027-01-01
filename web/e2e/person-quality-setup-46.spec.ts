// A person's page, "How Reginald is doing" and the setup steps built to the reviewer's 4.6 mockups (`person`, `quality`, `setup-ai`; change log 317).
// Written, not yet run. The project is `people-records`: its workspace has Personal, a job and a business made as setup makes them, people can be
// added through the API, Quality and the setup walkthrough are reachable by their addresses, and no other scenario counts its people. They check:
//   - the person page's one filled button opens the add form with them as the one who does it, and the cursor is in its first field;
//   - the contact card comes before Activity where the columns stack (1024 and 390) and beside it at 1440;
//   - Quality's changes are words (an arrow and a sentence, never a color or a bare number);
//   - the weekly table is a list at 390 and a table at 1440;
//   - a rejected key says the reason the check gave, plainly, and the line names the account only by the label the account gives;
//   - no sideways scroll at 1440, 1024 and 390 on each screen, and axe passes on each.
import AxeBuilder from "@axe-core/playwright";
import { showSteps } from "./journey-helpers";
import { expect, type APIRequestContext, type Page } from "@playwright/test";
import { test } from "./test";

const LOADED = { timeout: 20_000 };
const AUTH = { Authorization: "Bearer e2e-token" };
const WIDTHS = [1440, 1024, 390] as const;

const go = (page: Page, hash: string) =>
  page.evaluate((to) => {
    window.location.hash = to;
  }, hash);
const wider = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);

async function addPerson(request: APIRequestContext, name: string): Promise<string> {
  // A run that starts again on this server (after a failed test) finds the person already there.
  const listed = (await (await request.get("api/people", { headers: AUTH })).json()) as Array<{ id: string; name: string }>;
  const there = listed.find((p) => p.name === name);
  if (there) return there.id;
  const made = await request.post("api/people", { headers: AUTH, data: { full_name: name, how_to_reach: { email: [`${name.toLowerCase().replace(/\W+/g, ".")}@example.com`] } } });
  expect(made.ok(), await made.text()).toBe(true);
  return ((await made.json()) as { id: string }).id;
}

async function openPerson(page: Page, id: string, name: string) {
  await page.goto("?token=e2e-token");
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
  await go(page, `records/person/${id}`);
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible(LOADED);
  await expect(page.locator("[data-contact-card]")).toBeVisible(LOADED);
}

async function openQuality(page: Page) {
  await page.goto("?token=e2e-token#quality");
  await expect(page.getByRole("heading", { level: 1, name: /^.+ accuracy and costs$/ })).toBeVisible(LOADED);
  await expect(page.locator("main [data-skeleton]")).toHaveCount(0, LOADED);
}

/** The setup walkthrough, on its AI step, with the first service chosen. */
async function openAiStep(page: Page) {
  await page.goto("?token=e2e-token#setup");
  await expect(page.getByRole("heading", { level: 1, name: "Getting started" })).toBeVisible(LOADED);
  // On a phone the steps are behind a Steps button.
  await showSteps(page);
  await page.getByRole("navigation", { name: /steps/i }).locator('button[data-screen="ai"]').click();
  await expect(page.getByRole("heading", { level: 2, name: "Your AI account" })).toBeVisible(LOADED);
}

/** The AI step in the state before any account: its provider choice, "Something else" and the key's check are the guide's own form.
 * With an account the accounts lead and "Add another AI account" opens a different panel, so these states are reached with the account list empty. */
async function openAiStepWithNoAccount(page: Page) {
  await page.route("**/ai/accounts", (route) => (route.request().method() === "GET" ? route.fulfill({ json: [] }) : route.fallback()));
  await openAiStep(page);
  return page.locator("main#main");
}

let id = "";
const NAME = "Odette Marsh";

test.describe("A person's page, Quality and setup to the 4.6 mockups", () => {
  test.beforeAll(async ({ request }) => {
    id = await addPerson(request, NAME);
  });

  test("Add a to-do on a person's page opens the form with them as the owner and the cursor in its words", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openPerson(page, id, NAME);
    // The page's one filled button is writing to them (S-1356); adding a to-do for them is a plain button beside it.
    const add = page.getByRole("button", { name: "Add a to-do" }).first();
    await expect(add).toBeVisible(LOADED);
    await add.click();
    const dialog = page.getByRole("dialog", { name: "Add a to-do" });
    await expect(dialog.getByRole("textbox", { name: "What to do" })).toBeFocused(LOADED);
    // Who does it is under the form's own More options.
    await dialog.getByText("More options").click();
    await expect(dialog.getByRole("combobox", { name: "Who does it" })).toContainText(NAME);
  });

  test("the contact card is above Activity where the columns stack, at 1024 and 390, and beside it at 1440, with their initials and the address in full", async ({ page }) => {
    await openPerson(page, id, NAME);
    for (const width of [1024, 390]) {
      await page.setViewportSize({ width, height: 900 });
      const card = await page.locator("[data-contact-card]").boundingBox();
      const activity = await page.locator("#record-activity").boundingBox();
      expect(card && activity, `at ${width}px`).toBeTruthy();
      expect(card!.y, `at ${width}px the card starts above Activity`).toBeLessThan(activity!.y);
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    const card = (await page.locator("[data-contact-card]").boundingBox())!;
    const main = (await page.locator(".record-main").boundingBox())!;
    expect(card.x).toBeGreaterThan(main.x + main.width - 1);
    await expect(page.locator("[data-contact-card] [data-avatar]")).toHaveText("OM");
    // The address is there in full and is never cut off by the card.
    const email = page.locator("[data-contact-card]").getByText("odette.marsh@example.com");
    await expect(email).toBeVisible();
    const inside = await email.evaluate((node) => {
      const box = node.getBoundingClientRect();
      const host = node.closest("[data-contact-card]")!.getBoundingClientRect();
      return box.right <= host.right + 1;
    });
    expect(inside).toBe(true);
  });

  test("the box to ask is the last card of the rail, titled with their first name, and has a send button", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openPerson(page, id, NAME);
    const ask = page.locator('[data-slot="ask"]');
    await expect(ask.getByRole("heading", { name: "Ask about Odette" })).toBeVisible();
    await expect(ask.getByRole("button", { name: "Send" })).toBeVisible();
    await page.setViewportSize({ width: 390, height: 844 });
    const last = await ask.boundingBox();
    const card = await page.locator("[data-contact-card]").boundingBox();
    expect(last!.y).toBeGreaterThan(card!.y);
  });

  test("Quality's changes are words: each tile says how it changed from the week before in a sentence, never by a color or a bare number", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openQuality(page);
    const tiles = page.getByRole("region", { name: "Outcome measures" }).getByRole("article");
    await expect(tiles).toHaveCount(4);
    for (let i = 0; i < 4; i++) {
      await expect(tiles.nth(i).getByText(/^(No change from last week|.*(more|fewer) than last week)$/)).toBeVisible();
    }
    // One line says what the figures mean, before the window's dates.
    await expect(page.locator("[data-quality-sowhat]")).toBeVisible();
    await expect(page.locator("[data-quality-window]")).toBeVisible();
  });

  test("the weekly table is a list on a phone and a table in a window", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await openQuality(page);
    await expect(page.locator("[data-week-list]")).toBeVisible();
    await expect(page.locator("[data-week-table]")).toBeHidden();
    await page.setViewportSize({ width: 1440, height: 900 });
    await expect(page.locator("[data-week-table]")).toBeVisible();
    await expect(page.locator("[data-week-list]")).toBeHidden();
  });

  test("a rejected key says the reason the check gave, plainly, with its mark, and names the service only by the label the account gives", async ({ page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width: 1440, height: 900 });
    const main = await openAiStepWithNoAccount(page);
    const card = main.locator("[data-radio-card]").first();
    await expect(card).toBeVisible(LOADED);
    // The label is what the account's own kind gives; the app types none.
    const label = ((await card.locator("strong").first().innerText()) ?? "").trim();
    const reason = `${label} didn't accept this key. Check it was copied whole, or make a new one.`;
    // The app lists the service's models first, with the key; a service that refuses the key says why there.
    await page.route("**/ai/models", (route) => route.fulfill({ json: { models: [], problem: reason, problem_kind: "auth" } }));
    await card.click();
    const key = main.getByLabel("Access key");
    if ((await key.count()) === 0) test.skip(true, "this service has no key to paste");
    await key.fill("not-a-real-key");
    await key.blur();
    const rejected = main.locator('[data-key-state="rejected"]');
    await expect(rejected).toBeVisible(LOADED);
    // The reason is the check's own words, whole; the note's one action follows it.
    await expect(rejected.locator(":scope > span").first()).toHaveText(reason);
    await expect(rejected.getByRole("button", { name: "Check again" })).toBeVisible();
    await expect(rejected).toHaveAttribute("role", "alert");
    await expect(rejected.locator("svg")).toHaveCount(1);
    await expect(key).toHaveAttribute("aria-invalid", "true");
  });

  // At the larger text sizes the installed window lays setup out in one column with the list of steps above the form (S-1852):
  // the list scrolls away with the page, so every control of the step can be pressed once it is scrolled to.
  for (const room of [{ width: 640, height: 430 }, { width: 853, height: 573 }, { width: 960, height: 540 }]) {
    test(`every control of a setup step can be pressed at ${room.width} by ${room.height}, with the steps above it`, async ({ page }) => {
      await page.setViewportSize(room);
      await openAiStep(page);
      const covered: string[] = [];
      for (const [screen, title] of [["ai", "Your AI account"], ["mail", "Mail and calendar"], ["people", "People"], ["backup", "Backups"]]) {
        // On a small window the list of steps is folded behind its button.
        const steps = page.locator('button[aria-controls="walkthrough-steps"]');
        if ((await steps.count()) > 0 && (await steps.first().getAttribute("aria-expanded")) === "false") await steps.first().click();
        await page.getByRole("navigation", { name: /steps/i }).locator(`button[data-screen="${screen}"]`).click();
        await expect(page.getByRole("heading", { level: 2, name: title, exact: true })).toBeVisible(LOADED);
        const found = await page.evaluate(() =>
          Array.from(document.querySelectorAll<HTMLElement>("main#main button, main#main input, main#main select, main#main a[href]"))
            .filter((el) => el.checkVisibility() && !el.closest("[data-step-footer]"))
            .map((el) => {
              el.scrollIntoView({ block: "center" });
              const box = el.getBoundingClientRect();
              const top = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
              const rail = document.getElementById("walkthrough-steps")?.closest("nav");
              return top && rail?.contains(top) ? (el.textContent || el.getAttribute("aria-label") || el.tagName).trim() : "";
            })
            .filter(Boolean),
        );
        covered.push(...found.map((name) => `${title}: ${name}`));
      }
      expect(covered).toEqual([]);
    });
  }

  test("the setup's footer buttons stand on the edges of the step's column", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openAiStep(page);
    const column = (await page.locator("main#main").boundingBox())!;
    const footer = page.locator("[data-step-footer]");
    const back = (await footer.getByRole("button", { name: "Back" }).boundingBox())!;
    // The last thing in the row is the primary button; its reason, while it waits, is a line of its own above the buttons (G5c).
    const last = (await footer.getByRole("button").last().boundingBox())!;
    expect(Math.abs(back.x - column.x)).toBeLessThanOrEqual(2);
    expect(Math.abs(last.x + last.width - (column.x + column.width))).toBeLessThanOrEqual(2);
    // With no account yet the step shows its reason: a line of its own above the buttons.
    await openAiStepWithNoAccount(page);
    const waiting = page.locator("[data-step-footer]");
    const reason = waiting.locator("p").first();
    await expect(reason).toBeVisible(LOADED);
    const said = (await reason.boundingBox())!;
    const primary = (await waiting.getByRole("button").last().boundingBox())!;
    expect(said.y + said.height).toBeLessThanOrEqual(primary.y + 1);
  });

  test("the guide's header stands on the rail's edge, it has no way out as a whole, and the choices under Something else have no rule (G5c)", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openAiStepWithNoAccount(page);
    const title = (await page.getByRole("heading", { level: 1, name: "Getting started" }).boundingBox())!;
    const rail = (await page.getByRole("navigation", { name: /steps/i }).boundingBox())!;
    expect(Math.abs(title.x - rail.x)).toBeLessThanOrEqual(2);
    await expect(page.getByRole("button", { name: "Finish later" })).toHaveCount(0);
    await page.locator("main").getByRole("radio", { name: /Something else/ }).check();
    const list = page.locator(".else-list");
    await expect(list).toBeVisible(LOADED);
    expect(await list.evaluate((el) => getComputedStyle(el).borderLeftWidth)).toBe("0px");
  });

  test("choosing a service is step two: its key box is on the first screen, no other service's card shows, and the way back is one button (S-1333)", async ({ page }) => {
    for (const [width, height] of [[1440, 900], [1024, 768]]) {
      await page.setViewportSize({ width, height });
      await openAiStepWithNoAccount(page);
      const main = page.locator("main#main");
      await main.locator("[data-radio-card]").first().click();
      const key = main.getByLabel(/Access key|key/i).first();
      await expect(key).toBeVisible(LOADED);
      const box = (await key.boundingBox())!;
      expect(box.y + box.height, `the key box is above the fold at ${width}`).toBeLessThanOrEqual(height);
      await expect(main.locator('input[name="ai-kind"]')).toHaveCount(0);
      await main.getByRole("button", { name: "Choose a different service" }).click();
      await expect(main.locator("[data-radio-card]").first()).toBeVisible(LOADED);
    }
  });

  test("on a phone the last choice under Something else is clear of the footer bar, and the bar is two rows (G5c)", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await openAiStepWithNoAccount(page);
    await page.locator("main").getByRole("radio", { name: /Something else/ }).check();
    await page.getByRole("button", { name: /^One on this computer/ }).waitFor(LOADED);
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    const last = (await page.getByRole("button", { name: /^One on this computer/ }).boundingBox())!;
    const bar = (await page.locator("[data-step-footer]").boundingBox())!;
    expect(last.y + last.height).toBeLessThanOrEqual(bar.y);
    // The reason on a line, then Back, the later choice and the primary in one row: no more than 110px of the window.
    expect(bar.height).toBeLessThanOrEqual(110);
  });

  for (const width of WIDTHS) {
    test(`no screen scrolls sideways at ${width}px: the person's page, Quality and the setup's AI step`, async ({ page }) => {
      test.setTimeout(90_000);
      await page.setViewportSize({ width, height: 900 });
      await openPerson(page, id, NAME);
      expect(await wider(page), "the person's page").toBeLessThanOrEqual(0);
      await openQuality(page);
      expect(await wider(page), "Quality").toBeLessThanOrEqual(0);
      await openAiStep(page);
      expect(await wider(page), "the AI step").toBeLessThanOrEqual(0);
    });
  }

  test("axe finds nothing on the person's page, Quality or the setup's AI step", async ({ page }) => {
    test.setTimeout(90_000);
    await page.setViewportSize({ width: 1440, height: 900 });
    await openPerson(page, id, NAME);
    expect((await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id)).toEqual([]);
    await openQuality(page);
    expect((await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id)).toEqual([]);
    await openAiStep(page);
    expect((await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id)).toEqual([]);
  });
});
