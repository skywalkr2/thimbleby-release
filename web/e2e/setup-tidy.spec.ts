// Setup walked once on a fresh install with everything in it that made a step untidy: a business with seven projects and a group, a job
// beside it, an AI account whose check costs under a cent, two mail accounts, people on two sides, a folder with a very long name and an
// app beside it, and the last page. Each step is looked at in every size (S-3106, S-3157), and each step's own story is checked where
// it shows, at 1440 and at 375 wide. The AI service, the mail service and the people are made up.
import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { expect, type Locator, type Page } from "@playwright/test";
import { test } from "./test";
import { choose, choicesOf, shown } from "./choose";
import { answerHowFarBack, fakeAddress, pressStart, type Info } from "./journey-helpers";
import { look, PHONE, WIDE } from "./setup-look";
import { showBars } from "./walk-faults";

const FAKE = fakeAddress("JOURNEY_SETUP_TIDY_FAKE_PORT", 8834);
const LOADED = { timeout: 60_000 };
const JOB = "Example Employer";
const BUSINESS = "Example Lanterns";
const GROUP = "Trade customers";
const PROJECTS = ["Spring catalog", "Wholesale orders", "Workshop repairs", "The long-promised lantern restoration for the harbor museum", "Shop window", "Market stall", "Website"];
const LONG_FOLDER = "Copies of everything that matters from the workshop and the office, kept since the move to the new building";
const APP = "Example Tool.app";

// The browser draws no scroll bar in a test unless it is told to, and the room one takes is what S-3106 is about.
test.use({ launchOptions: { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined, ignoreDefaultArgs: ["--hide-scrollbars"] } });
// The walk changes its server's state, so a re-run would start from a used one.
test.describe.configure({ retries: 0 });

/** Runs a check at 1440 and at 375 wide and puts the window back. */
async function atBoth(page: Page, check: (width: number) => Promise<void>): Promise<void> {
  const original = page.viewportSize();
  for (const size of [WIDE, PHONE]) {
    await page.setViewportSize(size);
    await check(size.width);
  }
  if (original) await page.setViewportSize(original);
}

const box = async (what: Locator) => {
  const found = await what.boundingBox();
  expect(found, String(what)).not.toBeNull();
  return found!;
};

const shot = async (page: Page, name: string, fullPage = true) => {
  if (!process.env.SHOT_DIR) return;
  await atBoth(page, async (width) => void (await page.screenshot({ path: `${process.env.SHOT_DIR}/${name}-${width}-light.png`, fullPage })));
};

/** The box for projects shows every line of seven, and stops growing at a dozen. */
async function growsWithItsLines(page: Page, box_: Locator) {
  // What a business does and its projects wait in a closed, optional line under its name.
  if (!(await box_.isVisible())) await page.getByText("What it does and its projects (optional, can wait)").first().click();
  await box_.fill(PROJECTS.join("\n"));
  await atBoth(page, async (width) => {
    const seen = await box_.evaluate((el: HTMLTextAreaElement) => ({ inside: el.clientHeight, lines: el.scrollHeight }));
    expect.soft(seen.lines - seen.inside, `the projects out of sight in the box at ${width}`).toBeLessThanOrEqual(0);
  });
  const seven = (await box(box_)).height;
  await box_.fill(Array.from({ length: 20 }, (_, i) => `Project ${i + 1}`).join("\n"));
  const many = (await box(box_)).height;
  const line = await box_.evaluate((el) => parseFloat(getComputedStyle(el).lineHeight));
  expect.soft(many, "the box at twenty lines").toBeGreaterThan(seven);
  expect.soft(many, "the box stops at about a dozen lines").toBeLessThanOrEqual(line * 13.5);
}

/** The ticks of a group stand just before the projects' names, and the group is named once, above them. */
async function groupsItsLines(page: Page, scope: Locator, box_: Locator) {
  await box_.fill(PROJECTS.join("\n"));
  const group = scope.getByRole("textbox", { name: "Group name" });
  if (!(await group.isVisible())) await scope.getByText("Put some of these under one name (optional)").click();
  await group.fill(GROUP);
  const rows = scope.locator(".group-pick, [data-group-picks] > li");
  await expect(rows).toHaveCount(PROJECTS.length);
  await rows.nth(1).getByRole("checkbox").check();
  await rows.nth(3).getByRole("checkbox").check();
  await expect.soft(scope.getByText(`Which of these are in ${GROUP}?`)).toBeVisible();
  for (const row of await rows.all()) await expect.soft(row, "the group is named once, above the list").not.toContainText(GROUP);
  await atBoth(page, async (width) => {
    for (const [i, name] of PROJECTS.entries()) {
      const tick = await box(rows.nth(i).getByRole("checkbox"));
      const words = await box(rows.nth(i).getByText(name, { exact: true }));
      const gap = words.x - (tick.x + tick.width);
      expect.soft(gap, `${name}: from its tick to its name at ${width}`).toBeGreaterThan(0);
      expect.soft(gap, `${name}: from its tick to its name at ${width}`).toBeLessThanOrEqual(16);
      const firstLine = words.y + Math.min(words.height, 22) / 2;
      expect.soft(Math.abs(tick.y + tick.height / 2 - firstLine), `${name}: its tick on the line of its name at ${width}`).toBeLessThanOrEqual(2);
    }
  });
}

/** The service's name, its line and "Connect ..." each stand clear of what is above them, as the step's other headings do. */
async function connectIsClear(page: Page, scope: Locator) {
  await atBoth(page, async (width) => {
    const connect = await box(scope.locator("#ai-key-steps"));
    const above = await scope.locator("#ai-key-steps").evaluate((el) => {
      const shownBefore = (node: Element | null): Element | null => (!node ? null : node.getClientRects().length && node.getBoundingClientRect().height ? node : shownBefore(node.previousElementSibling));
      return shownBefore(el.previousElementSibling)?.getBoundingClientRect().bottom ?? shownBefore(el.parentElement?.previousElementSibling ?? null)?.getBoundingClientRect().bottom ?? -1;
    });
    expect.soft(above, `something stands above the heading at ${width}`).toBeGreaterThan(0);
    expect.soft(connect.y - above, `the room above "Connect ..." at ${width}`).toBeGreaterThanOrEqual(16);
  });
}

test("every step of setup is tidy at every size, and says what is so", async ({ page, request, baseURL }) => {
  test.setTimeout(420_000);
  page.setDefaultTimeout(20_000);
  const info = (await (await fetch(`${FAKE}/__e2e/info`)).json()) as Info;
  const addresses = ((await (await fetch(`${FAKE}/__e2e/accounts`)).json()) as { accounts: Array<{ address: string }> }).accounts.map((a) => a.address);
  const tidy = async (name: string, opts: Parameters<typeof look>[2] = {}) => expect.soft(await look(page, name, opts), name).toEqual([]);
  await showBars(page, 16);
  await page.setViewportSize(WIDE);
  await page.goto(`?token=${info.token}`);
  const main = page.locator("main#main");
  const title = (name: string) => main.getByRole("heading", { level: 2, name, exact: true });
  const next = main.locator("[data-step-footer]").getByRole("button", { name: "Continue" });
  await expect(title("You")).toBeVisible(LOADED);
  await pressStart(page);
  await tidy("1-you");
  // S-3157: below the desk's width the steps are one line that opens and closes again.
  await page.setViewportSize({ width: 920, height: 680 });
  const steps = page.getByRole("button", { name: "Steps", exact: true });
  const list = page.getByRole("navigation", { name: "Setup steps" }).getByRole("listitem");
  await expect.soft(steps).toHaveAttribute("aria-expanded", "false");
  await expect.soft(list.first()).toBeHidden();
  if (await steps.isVisible()) {
    await steps.click();
    await expect(list.first()).toBeVisible();
    await steps.click();
    await expect(list.first()).toBeHidden();
  }
  await page.setViewportSize(WIDE);
  await main.getByLabel("Your full name").fill(info.people[0]);
  await next.click();

  // ---- what it is for: the projects' box and the group's ticks (S-3107) ----
  await expect(title("What it's for")).toBeVisible(LOADED);
  await main.getByRole("checkbox", { name: "A job" }).check();
  await main.getByRole("textbox", { name: "What is your employer called?" }).fill(JOB);
  await main.getByRole("checkbox", { name: "My own business" }).check();
  await main.getByRole("textbox", { name: "What is your business called?" }).fill(BUSINESS);
  const projects = main.getByRole("textbox", { name: `Which projects does ${BUSINESS} have?`, includeHidden: true });
  await growsWithItsLines(page, projects);
  await groupsItsLines(page, main, projects);
  await tidy("2-work");
  await next.click();

  // ---- the AI account (S-3108) ----
  await expect(title("Your AI account")).toBeVisible(LOADED);
  // Back on the step before, the box that adds more projects to a saved business grows the same way.
  await main.locator("[data-step-footer]").getByRole("button", { name: "Back" }).click();
  const more = main.getByRole("textbox", { name: `Add more projects to ${BUSINESS}`, includeHidden: true });
  await expect(more).toBeAttached(LOADED);
  await growsWithItsLines(page, more);
  await more.fill("");
  await next.click();
  await expect(title("Your AI account")).toBeVisible(LOADED);
  await expect(main.locator(".cards-three [data-radio-card]").first()).toBeVisible(LOADED);
  await tidy("3-ai");
  await main.locator(".cards-three [data-radio-card]").first().click();
  await expect(main.locator("#ai-key-steps")).toBeVisible(LOADED);
  await connectIsClear(page, main);
  await atBoth(page, async (width) => {
    for (const words of await main.locator(".numbered-step .step-text").all()) expect.soft((await box(words)).width, `a step's words have the width beside its number at ${width}`).toBeGreaterThan(width === WIDE.width ? 400 : 240);
  });
  await tidy("3-ai-service", { underWay: true });
  await main.getByRole("button", { name: "Choose a different service" }).click();
  await main.getByRole("radio", { name: /Something else/ }).check();
  await main.getByRole("button", { name: /^Another service/ }).click();
  await main.getByLabel(/^Another service/).click();
  await main.locator("#ai-key").fill("a-made-up-key");
  const service = main.getByRole("textbox", { name: "Service address" });
  await service.fill(info.ai_base_url);
  await service.blur();
  await expect(main.getByText("Works. The check passed.").first()).toBeVisible(LOADED);
  await expect.soft(main).not.toContainText("until you add the account");
  await expect.soft(main).not.toContainText("before adding the account");
  await expect.soft(main).toContainText("until you press Continue");
  await expect.soft(main).toContainText("Each check costs less than a cent");
  await main.getByRole("radio", { name: /^Yes/ }).check();
  await tidy("3-ai-checked", { underWay: true });
  await next.click();
  const turnOn = main.getByRole("button", { name: "Turn on" });
  await expect(turnOn).toBeVisible(LOADED);
  await expect.soft(main, "the account is saved by now").not.toContainText("Nothing is saved until");
  // The form goes once the saved account has answered for each kind of work.
  await expect(main.locator("#ai-key")).toHaveCount(0, LOADED);
  await expect.soft(main.getByText("In use", { exact: true }), "nothing is in use before the assistant is on").toHaveCount(0);
  await expect.soft(main.getByRole("button", { name: "See the rate for each kind of work" })).toHaveCount(1);
  // A message about what was saved stands beside the step on a wide window, never over the button to press next (S-3111).
  const said = page.getByRole("region", { name: "Notifications" }).locator("> *").first();
  if (await said.isVisible()) {
    const told = await box(said);
    const press = await box(turnOn);
    expect.soft(told.x + told.width, "the message ends before the button to press next begins").toBeLessThanOrEqual(press.x);
  }
  await tidy("3-ai-saved");
  await turnOn.click();
  await expect(main.getByText(/ is on\.$/)).toBeVisible(LOADED);
  await expect.soft(main.getByText("In use", { exact: true })).toHaveCount(1);
  await expect.soft(main.getByRole("button", { name: "See the rate for each kind of work" })).toHaveCount(1);
  await tidy("3-ai-on");
  await expect(next).not.toHaveAttribute("aria-busy", "true", LOADED);
  await next.click();

  // ---- mail and calendar, two accounts (S-3114) ----
  await expect(title("Mail and calendar")).toBeVisible(LOADED);
  await expect(main.locator("[data-service] button").first()).toBeVisible(LOADED);
  await tidy("4-mail-none", { first: "[data-service] button" });
  // S-3111: what is under the tick is clear of the button, and the service is never called by the add-on's name.
  await atBoth(page, async (width) => {
    const service = main.locator('[data-service="journey-mail"]');
    const under = await box(service.getByText(/^Left off, it only reads/));
    const button = await box(service.getByRole("button", { name: /^Sign in to/ }));
    expect.soft(button.y - (under.y + under.height), `between the words and the button at ${width}`).toBeGreaterThanOrEqual(8);
  });
  await expect.soft(main.getByText("What it can access", { exact: true })).toHaveCount(await main.locator("[data-service]").count());
  const signIn = async (press: Locator, address: string) => {
    const [popup] = await Promise.all([page.waitForEvent("popup"), press.click()]);
    await popup.getByRole("link", { name: address, exact: true }).click();
    await popup.waitForEvent("close", { timeout: 30_000 }).catch(() => undefined);
  };
  await signIn(main.locator('[data-service="journey-mail"]').getByRole("button", { name: "Sign in to Example mail", exact: true }), addresses[0]);
  await expect(main.locator(`[data-account-row="${addresses[0]}"]`)).toBeVisible(LOADED);
  // With an account connected the choice about older mail says that new mail is read already.
  const older = main.locator("[data-full-read]").first();
  if (await older.isVisible()) await expect.soft(main).toContainText("New mail is read from now on. Older mail waits for this choice.");
  await shot(page, "4-mail-one");
  await main.getByRole("button", { name: "Connect another account" }).click();
  const panel = page.getByRole("dialog", { name: "Connect another account" });
  await expect(panel.locator("[data-service]").first()).toBeVisible(LOADED);
  await shot(page, "4-mail-panel", false);
  await atBoth(page, async (width) => {
    // Each service has one button of one kind, in one place, and what follows the last card stands clear of it.
    const services = await panel.locator("[data-service]").evaluateAll(
      (cards, wide) => cards.map((card) => {
        const buttons = Array.from(card.querySelectorAll("button")).filter((b) => b.getClientRects().length > 0);
        const r = card.getBoundingClientRect();
        // Its place is the card's right edge where it stands beside the name, and the edge of the words on a phone, where it stands under them.
        return buttons.map((b) => {
          const at = b.getBoundingClientRect();
          return { kind: b.getAttribute("data-weight"), side: Math.round(wide ? r.right - at.right : at.left - r.left), top: Math.round(at.top - r.top) };
        });
      }),
      width === WIDE.width,
    );
    expect.soft(services.length, `services in the panel at ${width}`).toBeGreaterThan(0);
    for (const buttons of services) {
      expect.soft(buttons, `one button for a service at ${width}`).toHaveLength(1);
      expect.soft(buttons[0], `the same button in the same place at ${width}: ${JSON.stringify(services)}`).toEqual(services[0][0]);
      if (width === WIDE.width) expect.soft(buttons[0]?.top, "the button stands beside the service's name").toBeLessThanOrEqual(24);
    }
    const last = await box(panel.locator("[data-service]").last());
    const password = await box(panel.locator(".mail-service"));
    expect.soft(password.y - (last.y + last.height), `the app password part clear of the card above it at ${width}`).toBeGreaterThanOrEqual(16);
  });
  await signIn(panel.locator('[data-service="journey-mail"]').getByRole("button", { name: /to Example mail$/ }), addresses[1]);
  await expect(panel).toHaveCount(0, LOADED);
  const second = main.locator(`[data-account-row="${addresses[1]}"]`);
  await expect(second).toBeVisible(LOADED);
  const added = main.locator("[data-account-added]");
  await expect(added).toContainText(`${addresses[1]} is connected.`, LOADED);
  const asks = second.getByRole("group", { name: "What is this account for?" });
  await expect(asks).toBeVisible(LOADED);
  const later = main.getByRole("button", { name: "I'll say later" });
  await atBoth(page, async (width) => {
    const row = await box(second);
    const line = await box(added);
    const question = await box(asks);
    const put = await box(later);
    expect.soft(line.y >= row.y && line.y + line.height <= question.y + 1, `the line stands with its account, above the question, at ${width}: ${JSON.stringify({ row, line, question })}`).toBe(true);
    const ends = question.y + question.height;
    expect.soft(put.y - ends, `"I'll say later" stands under the question at ${width}`).toBeLessThanOrEqual(24);
    expect.soft(put.y, `"I'll say later" stands under the question at ${width}`).toBeGreaterThanOrEqual(ends - put.height);
  });
  for (const word of ["Private to you", "Confidential"]) await expect.soft(main.locator("[data-mail-result]"), "no mark the step doesn't explain").not.toContainText(word);
  await tidy("4-mail-two");
  await asks.getByRole("radio", { name: JOB }).check();
  await main.locator(`[data-account-row="${addresses[0]}"]`).getByRole("group", { name: "What is this account for?" }).getByRole("radio", { name: "Personal" }).check();
  await answerHowFarBack(main);
  await tidy("4-mail-answered");
  await next.click();

  // ---- people on two sides (S-3115) ----
  await expect(title("People")).toBeVisible({ timeout: 120_000 });
  const add = async (who: object) => {
    const made = await request.post(new URL("/api/setup/people-add", baseURL!).toString(), { headers: { Authorization: `Bearer ${info.token}` }, data: who });
    expect(made.ok(), await made.text()).toBe(true);
  };
  // As the assistant's look at a personal mailbox leaves them: on Personal, with nothing said about who they are.
  await add({ full_name: "Olive Oakden", address: "olive@example.com", side: "personal" });
  await add({ full_name: "Perry Tansel", address: "perry@example.com", side: "personal" });
  await page.reload();
  await expect(main.getByRole("button", { name: "Remove Olive Oakden" })).toBeVisible(LOADED);
  await tidy("5-people");
  const mine = main.getByRole("region", { name: "The people in your life" });
  const theirs = main.getByRole("region", { name: `The people at ${BUSINESS}` });
  await atBoth(page, async (width) => {
    const heading = await box(mine.getByRole("heading", { level: 3 }));
    const card = await box(mine.getByRole("list"));
    expect.soft(card.y - (heading.y + heading.height), `the heading clear of the card under it at ${width}`).toBeGreaterThanOrEqual(8);
    const how = mine.getByRole("combobox", { name: "How Olive Oakden relates to you" }).or(mine.getByRole("button", { name: /How Olive Oakden relates to you/ })).first();
    const cut = await how.evaluate((el) => {
      const inner = [el, ...Array.from(el.querySelectorAll("*"))] as HTMLElement[];
      return Math.max(...inner.map((e) => e.scrollWidth - e.clientWidth).filter((n, i) => inner[i].clientWidth > 0 && n > 0), 0);
    });
    expect.soft(cut, `the words of "Who they are to you" cut off at ${width}`).toBe(0);
  });
  const side = main.getByLabel("Where Olive Oakden belongs");
  expect(await shown(side)).toBe("Personal");
  expect((await choicesOf(side)).map((c) => c.label)).toEqual(["Personal", JOB, BUSINESS]);
  await choose(side, { label: BUSINESS });
  await expect(theirs.getByRole("button", { name: "Remove Olive Oakden" })).toBeVisible(LOADED);
  await expect(mine.getByRole("button", { name: "Remove Olive Oakden" })).toHaveCount(0);
  await tidy("5-people-moved");
  await page.getByRole("button", { name: "Undo" }).first().click();
  await expect(mine.getByRole("button", { name: "Remove Olive Oakden" })).toBeVisible(LOADED);
  await expect(theirs).toHaveCount(0);
  await next.click();

  // ---- backups: the chooser, a long folder and the key (S-3116) ----
  await expect(title("Backups")).toBeVisible(LOADED);
  mkdirSync(join(info.home, LONG_FOLDER), { recursive: true });
  mkdirSync(join(info.home, APP, "Contents"), { recursive: true });
  await tidy("6-backup");
  await expect.soft(main.getByText("a USB drive or a network folder")).toHaveCount(0);
  await main.getByRole("button", { name: "Choose a folder" }).click();
  const chooser = page.getByRole("dialog", { name: "Choose a folder" });
  const folder = chooser.getByRole("button", { name: LONG_FOLDER, exact: true });
  await expect(folder).toBeVisible(LOADED);
  await shot(page, "6-backup-chooser", false);
  await expect.soft(chooser.getByText(APP), "an app is no folder").toHaveCount(0);
  await atBoth(page, async (width) => {
    const seen = await folder.evaluate((el) => {
      const words = Array.from(el.querySelectorAll("span")).find((s) => s.textContent) ?? el;
      const style = getComputedStyle(words);
      return { mark: !!el.querySelector("svg"), line: style.textDecorationLine, height: words.getBoundingClientRect().height, one: parseFloat(style.lineHeight), row: el.getBoundingClientRect().height };
    });
    expect.soft(seen.mark, `a folder's mark at ${width}`).toBe(true);
    expect.soft(seen.line, `a row, not a link, at ${width}`).toBe("none");
    expect.soft(seen.height, `the long name on one line at ${width}`).toBeLessThanOrEqual(seen.one * 1.5);
  });
  // The whole name is there for the pointer and for the keyboard.
  await folder.hover();
  await expect.soft(page.locator('[role="tooltip"]').filter({ hasText: LONG_FOLDER })).toBeVisible();
  await folder.click();
  await chooser.getByRole("button", { name: "Use this folder" }).click();
  const path = main.locator("#backup-path");
  await expect(path).toHaveValue(new RegExp("new building$"), LOADED);
  await atBoth(page, async (width) => {
    const end = await path.evaluate((el: HTMLInputElement) => el.scrollWidth - el.clientWidth - el.scrollLeft);
    expect.soft(end, `the end of the long path out of sight at ${width}`).toBeLessThanOrEqual(1);
  });
  await tidy("6-backup-chosen");
  await next.click();
  const saved = main.getByRole("button", { name: "I've saved it" });
  await expect(saved).toBeVisible(LOADED);
  await expect.soft(main.locator("[data-radio-card]"), "the places no longer stand under the key").toHaveCount(0);
  await expect.soft(main.getByRole("button", { name: "Choose a folder" })).toHaveCount(0);
  await atBoth(page, async (width) => {
    const line = main.locator("[data-made-key]").filter({ has: page.getByRole("button", { name: "Copy key" }) });
    const [key, copy] = await line.evaluate((el) => ["input", "button"].map((part) => el.querySelector(part)!.getBoundingClientRect().toJSON() as DOMRect));
    expect.soft(copy.x, `"Copy key" beside the key at ${width}`).toBeGreaterThanOrEqual(key.x + key.width);
    expect.soft(Math.abs(copy.y + copy.height / 2 - (key.y + key.height / 2)), `"Copy key" on the key's line at ${width}`).toBeLessThanOrEqual(4);
  });
  await tidy("6-backup-key");
  await saved.click();

  // ---- the last page (S-3117) ----
  await expect(title("You're set.")).toBeVisible(LOADED);
  const recap = main.getByRole("list", { name: "What was set up" });
  for (const words of [info.people[0], JOB, BUSINESS, addresses[0], addresses[1], "2 people", LONG_FOLDER]) await expect.soft(recap).toContainText(words);
  const reminders = main.locator("[data-window-only]");
  await expect.soft(reminders).toHaveText(/^Thimbleby /);
  await expect.soft(reminders).not.toContainText("It tells you");
  await tidy("7-done");

  // ---- the same service and its words in Settings, where the button is another one (S-3108) ----
  await main.getByRole("button", { name: "Go to Today" }).click();
  await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeVisible(LOADED);
  await page.goto("#settings/ai");
  const settings = page.locator("main#main");
  await expect(settings.getByText("In use", { exact: true }).first()).toBeVisible(LOADED);
  await settings.getByRole("button", { name: "Add an account" }).first().click();
  const drawer = page.getByRole("dialog");
  await drawer.locator("[data-radio-card]").first().click();
  await expect(drawer.locator("#ai-key-steps")).toBeVisible(LOADED);
  await connectIsClear(page, drawer);
  await expect.soft(drawer).toContainText("before adding the account");
  await expect.soft(drawer).not.toContainText("Continue");
  await shot(page, "8-settings-ai-service", false);
});
