// What stands on screen once setup is finished, and the two ways a to-do leaves the list, at a laptop and a phone width. With a step of
// setup left, Help, the phone's More sheet and Settings, You, lead back to it; once every step is settled none of them does, what needs a
// look opens where it is kept, and a list of people is pasted on People (S-3250, S-3251). A to-do's circle and its Drop say what each means,
// and the message after the press says which of the two it was (S-3248). The server has nothing but setup and the to-dos the test puts there.
import { expect, type Locator, type Page } from "@playwright/test";
import { checkAccessibility, collectProblems } from "./journey-helpers";
import { openScreen, PAGE_LOAD, screenReady } from "./open-screen";
import { laidOut, overflow, tooWide } from "./overflow";
import { test } from "./test";

const LAPTOP = 1440;
const PHONE = 390;
const PRESS = "Mark done: it's finished, and it counts";
const KEPT = "No longer needed: kept in history, but doesn't count";
const TODO = "Return the library books";
const LONG = "Send Osric Pell the corrected seating plan for the winter supper with the two tables by the window swapped and the list of who can't eat nuts";

const shot = async (page: Page, name: string) => {
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/${name}.png` });
};

async function fits(page: Page, where: string): Promise<void> {
  await laidOut(page);
  const found = await overflow(page);
  expect(tooWide(found), `${where}: ${JSON.stringify(found)}`).toBe(false);
}

/** Settle every counted step of setup, or leave the one for mail to do (none is connected here), and look at the app afresh. */
async function setup(page: Page, mail: "left" | "settled"): Promise<void> {
  const { steps } = (await (await page.request.get("api/setup")).json()) as { steps: Array<{ id: string; counted: boolean; done: boolean }> };
  for (const step of steps.filter((s) => s.counted && !s.done)) {
    const way = step.id === "mail" && mail === "left" ? "reopen" : "skip";
    expect((await page.request.post(`api/setup/${step.id}/${way}`)).ok(), `${way} ${step.id}`).toBe(true);
  }
  await page.reload();
  await screenReady(page);
}

/** The entries of Help: the header's menu, or the phone's More sheet. */
async function help(page: Page, width: number): Promise<{ words: string; way: Locator; close: () => Promise<void> }> {
  const phone = width === PHONE;
  await page.getByRole("button", { name: phone ? "More" : "Help", exact: true }).click();
  const holder = phone ? page.getByRole("dialog", { name: "More" }) : page.getByRole("menu");
  await expect(holder).toContainText("User guide", PAGE_LOAD);
  await holder.getByText("Send feedback", { exact: true }).scrollIntoViewIfNeeded();
  return { words: await holder.innerText(), way: holder.getByText("Setup guide", { exact: true }), close: () => page.keyboard.press("Escape") };
}

/** The app's status popover, opened from the header. */
async function openStatus(page: Page): Promise<Locator> {
  await page.getByRole("button", { name: /^App status: / }).click();
  const status = page.getByRole("dialog", { name: "Status" });
  await expect(status).toBeVisible(PAGE_LOAD);
  return status;
}

/** The hint stands in the window, above or below the to-do's words and never over them. */
async function clear(hint: Locator, title: Locator): Promise<void> {
  await expect(hint).toBeVisible(PAGE_LOAD);
  const [said, words] = [(await hint.boundingBox())!, (await title.boundingBox())!];
  console.log(`hint ${JSON.stringify(said)} words ${JSON.stringify(words)}`);
  expect(said.y + said.height <= words.y || said.y >= words.y + words.height, "the hint is clear of the to-do's words").toBe(true);
  expect(said.x).toBeGreaterThanOrEqual(0);
}

const toast = (page: Page) => page.locator("[data-toast]").last();

for (const width of [LAPTOP, PHONE]) {
  test.describe(`at ${width}px`, () => {
    test.use({ viewport: { width, height: 900 }, hasTouch: width === PHONE });

    test(`with setup finished nothing leads back to it, and with a step left the ways back stay (S-3250, S-3251), at ${width}px`, async ({ page }) => {
      test.setTimeout(180_000);
      const problems: string[] = [];
      collectProblems(page, problems);
      await openScreen(page, "settings/you");
      await setup(page, "left");
      const again = page.getByRole("button", { name: "Run setup again (keeps what you have)" });
      await expect(again).toBeVisible(PAGE_LOAD);
      let menu = await help(page, width);
      await expect(menu.way).toBeVisible();
      expect(menu.words).not.toContain("doesn't do yet");
      await shot(page, `help-step-left-${width}`);
      await menu.close();

      await setup(page, "settled");
      await expect(page.locator("summary", { hasText: "Optional extras" })).toBeVisible(PAGE_LOAD);
      await expect(again).toHaveCount(0);
      await fits(page, "Settings, You");
      await shot(page, `settings-you-finished-${width}`);
      menu = await help(page, width);
      await expect(menu.way).toHaveCount(0);
      expect(menu.words).not.toContain("doesn't do yet");
      await shot(page, `help-finished-${width}`);
      await menu.close();

      // What the status says of the AI opens the accounts, with the form that adds one, and no page has a way back to setup.
      const status = await openStatus(page);
      expect(await status.innerText()).not.toMatch(/setup/i);
      await shot(page, `status-finished-${width}`);
      await status.getByRole("button", { name: "Add an AI account" }).click();
      await expect(page).toHaveURL(/#settings\/ai$/);
      const adding = page.getByRole("dialog", { name: "Add an account" });
      await expect(adding).toBeVisible(PAGE_LOAD);
      await shot(page, `add-account-finished-${width}`);
      await adding.getByRole("button", { name: "Close" }).click();
      for (const screen of ["today", "records/people", "settings/connections", "settings/addons"]) {
        await openScreen(page, screen);
        await expect(page.getByRole("button", { name: /Back to setup|Continue setup|Set up$/ }), screen).toHaveCount(0);
        await expect(page.getByRole("heading", { name: /^Finish setting up/ }), screen).toHaveCount(0);
        if (screen === "today") await shot(page, `today-finished-${width}`);
      }
      expect(problems).toEqual([]);
    });

    test(`a list of people is pasted on People, with who will be added shown first (S-3251), at ${width}px`, async ({ page }) => {
      const problems: string[] = [];
      collectProblems(page, problems);
      await openScreen(page, "records/people");
      const paste = page.getByRole("button", { name: "Paste a list of people" });
      const add = page.getByRole("button", { name: "Add", exact: true });
      await expect(paste.or(add).first()).toBeVisible(PAGE_LOAD);
      await fits(page, "People");
      await shot(page, `people-${width}`);
      if (await paste.isVisible()) await paste.click();
      else {
        await add.click();
        await page.getByRole("menuitem", { name: "Paste a list of people" }).click();
      }
      const drawer = page.getByRole("dialog", { name: "Paste a list of people" });
      const who = width === LAPTOP ? ["Maud Orrin", "Gideon Hale"] : ["Wren Harrow", "Riley Quinn"];
      await drawer.getByLabel(/^One name per line/).fill(`${who[0]}, my neighbor\n\n${who[1]}\n12 High Street`);
      await drawer.getByRole("button", { name: "Show who will be added" }).click();
      await expect(drawer.getByRole("button", { name: "Add 2 people" })).toBeVisible(PAGE_LOAD);
      const added = drawer.getByRole("region", { name: "These will be added" });
      for (const name of who) await expect(added).toContainText(name);
      await shot(page, `paste-people-${width}`);
      await checkAccessibility(page);
      await drawer.getByRole("button", { name: "Add 2 people" }).click();
      await expect(drawer).toContainText("Added 2 people.", PAGE_LOAD);
      await drawer.getByRole("button", { name: "Close" }).click();
      for (const name of who) await expect(page.locator("main").getByText(name).first()).toBeVisible(PAGE_LOAD);
      expect(problems).toEqual([]);
    });

    test(`a to-do's circle and its Drop say what each means, and the message after says which it was (S-3248), at ${width}px`, async ({ page }) => {
      test.setTimeout(180_000);
      const problems: string[] = [];
      collectProblems(page, problems);
      expect((await page.request.post("/__e2e/for-today", { data: [{ text: TODO }, { text: LONG }] })).ok()).toBe(true);
      await openScreen(page, "work/open");
      const row = page.getByRole("row").or(page.getByRole("listitem")).filter({ hasText: TODO }).first();
      const circle = row.getByRole("button", { name: `Mark done: ${TODO}` });
      await expect(circle).toBeVisible(PAGE_LOAD);
      if (width === LAPTOP) {
        // The pointer on the circle says it, and the hint covers neither the to-do's words nor leaves the window.
        await row.getByText(TODO).first().hover();
        await circle.hover();
        const hint = page.getByRole("tooltip");
        await expect(hint).toHaveText(PRESS, PAGE_LOAD);
        await clear(hint, row.getByText(TODO).first());
        await shot(page, `todo-circle-pointer-${width}`);
        await page.mouse.move(700, 890);
        await expect(hint).toHaveCount(0);
      }
      // The keyboard reaching it says the same, as the button's description.
      await circle.focus();
      await page.keyboard.press("Shift+Tab");
      await page.keyboard.press("Tab");
      await expect(circle).toBeFocused();
      await expect(circle).toHaveAccessibleDescription(PRESS);
      await shot(page, `todo-circle-keyboard-${width}`);
      await fits(page, "To-dos");
      // The menu has both, one under the other.
      const more = row.getByRole("button", { name: /^More actions/ });
      await more.click();
      const menu = page.getByRole("menu");
      await expect(menu.getByRole("menuitem", { name: "Drop", exact: true })).toHaveAccessibleDescription(KEPT);
      await shot(page, `todo-menu-${width}`);
      await menu.getByRole("menuitem", { name: "Drop", exact: true }).click();
      await page.getByRole("textbox", { name: "Why isn't it needed?" }).fill("The library closed");
      await page.getByRole("button", { name: "Drop it", exact: true }).click();
      await expect(toast(page)).toContainText("Dropped as no longer needed.", PAGE_LOAD);
      await shot(page, `todo-dropped-${width}`);
      await toast(page).getByRole("button", { name: "Undo" }).click();
      await expect(circle).toBeVisible(PAGE_LOAD);
      // A press, or a finger on a touch screen, and the message that follows.
      if (width === PHONE) await circle.tap();
      else await circle.click();
      await expect(toast(page)).toContainText("Marked done", PAGE_LOAD);
      await shot(page, `todo-done-${width}`);
      // The row keeps its own Undo while it is still there.
      await row.getByRole("button", { name: /^Undo/ }).click();
      await expect(circle).toBeVisible(PAGE_LOAD);
      // Today's line and the to-do's own page say it in the same words.
      await openScreen(page, "today");
      const line = page.locator('[data-queue-line="todo_now"]').filter({ hasText: TODO });
      const done = line.getByRole("button", { name: "Done", exact: true });
      await done.focus();
      await page.keyboard.press("Shift+Tab");
      await page.keyboard.press("Tab");
      await expect(done).toHaveAccessibleDescription(new RegExp(PRESS));
      await clear(page.getByRole("tooltip"), line.getByText(TODO).first());
      await shot(page, `today-done-${width}`);
      await openScreen(page, "work/open");
      await row.getByText(TODO).first().click();
      const own = page.getByRole("button", { name: "Mark done", exact: true }).first();
      await expect(own).toBeVisible(PAGE_LOAD);
      await own.focus();
      await page.keyboard.press("Shift+Tab");
      await page.keyboard.press("Tab");
      await expect(own).toHaveAccessibleDescription(new RegExp(PRESS));
      await shot(page, `todo-page-${width}`);
      expect(problems).toEqual([]);
    });
  });
}
