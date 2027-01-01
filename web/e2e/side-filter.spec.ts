// The side filter changes what each screen shows (design 6.32, 7.8): with a job and a business beside Personal, choosing a side on
// Today, To-dos and questions, Follow-ups and the Schedule shows what is on that side, and what is on no side shows under every
// choice. The server (`--sides`) holds a to-do, a question and another person's promise on each side, one to-do on none, a calendar
// for the job and one for the business, and two meetings of the business calendar that clash; /__e2e/sides says what they are called.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { showEveryLine } from "./journey-helpers";
import { laidOut } from "./overflow";
import { expectPageAndMenuInView, shortenUnderMenu } from "./page-shortens";
import { pickSide, sideFilter } from "./side-pick";

const LOADED = { timeout: 20_000 };

interface Seeded {
  enabled: boolean;
  sides: Record<"personal" | "job" | "business", { id: string; name: string }>;
  todos: Record<"personal" | "job" | "business" | "none", string>;
  questions: Record<"personal" | "job" | "business", string>;
  promises: Record<"personal" | "job" | "business", string>;
  owed_by: Record<"personal" | "job" | "business", string>;
  meetings: Record<"job" | "business", string[]>;
  week: Record<"job" | "business" | "none", string>;
  views: { project: string; todo: string; only_project: string; only_todo: string; first: string; second: string };
}

type Side = "personal" | "job" | "business";
const SIDES: Side[] = ["personal", "job", "business"];

let seeded: Seeded;

const go = (page: Page, hash: string) =>
  page.evaluate((to) => {
    window.location.hash = to;
  }, hash);

/** Picks a choice in the header's Filter by side by the name it shows, once the screen has loaded. */
async function choose(page: Page, choice: "all" | Side) {
  const name = choice === "all" ? "All" : seeded.sides[choice].name;
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
  await expect(page.locator("main [data-skeleton]")).toHaveCount(0, LOADED);
  await pickSide(page, name);
  // That the control marks the pick is the control's own unit test; the screens below are read under the pick.
}

const heading = (page: Page, name: string | RegExp) => expect(page.getByRole("heading", { level: 1, name, exact: true })).toBeVisible(LOADED);

/** What a screen shows under each choice: for every choice, the words that must be there and the ones that must not. Whatever
 * is on no side is in `always`, and shows under every choice. */
async function expectUnder(page: Page, region: ReturnType<Page["locator"]>, shown: Record<"all" | Side, string[]>, hidden: Record<"all" | Side, string[]>) {
  // The sides first and All last: a side that is picked keeps the filter bar on a short list, and All takes it away.
  for (const choice of [...SIDES, "all"] as const) {
    await choose(page, choice);
    for (const text of shown[choice]) await expect(region.getByText(text).first(), `${choice} shows "${text}"`).toBeVisible(LOADED);
    for (const text of hidden[choice]) await expect(region.getByText(text), `${choice} hides "${text}"`).toHaveCount(0, LOADED);
  }
}

/** For each choice, the words on that side (and, under All, all of them) against the words on the other sides. */
function bySide(words: Record<Side, string[]>, always: string[] = []) {
  const everything = SIDES.flatMap((s) => words[s]);
  const shown: Record<"all" | Side, string[]> = { all: [...everything, ...always], personal: [], job: [], business: [] };
  const hidden: Record<"all" | Side, string[]> = { all: [], personal: [], job: [], business: [] };
  for (const side of SIDES) {
    shown[side] = [...words[side], ...always];
    hidden[side] = SIDES.filter((s) => s !== side).flatMap((s) => words[s]);
  }
  return { shown, hidden };
}

test.describe("The side filter changes what the screens show", () => {
  test.beforeAll(async ({ request }) => {
    seeded = await (await request.get("__e2e/sides")).json();
    expect(seeded.enabled).toBe(true);
  });

  test.beforeEach(async ({ page }) => {
    await page.goto("?token=e2e-token");
    await expect(sideFilter(page)).toBeVisible(LOADED);
  });

  test("Today: a clash of one calendar, that calendar's meetings and the promises owed show only under their side; a line on no side shows under every choice", async ({ page }) => {
    test.setTimeout(120_000);
    await go(page, "today");
    await heading(page, /^Good (morning|afternoon|evening)/);
    const main = page.locator("main");
    // The backup line is the app's own: on no side, so under every choice. The clash is between two meetings of the business
    // calendar: on the business side alone. The meetings are tomorrow, so the card lists them under Tomorrow.
    await expect(main.locator("[data-queue-line='backup']")).toBeVisible(LOADED);
    const { shown, hidden } = bySide({ personal: [], job: [], business: ["overlap"] }, []);
    await expectUnder(page, main, shown, hidden);
    // Under Tomorrow the card has only the chosen side's meetings.
    const tomorrow: Record<"all" | Side, number> = { all: 3, personal: 0, job: 1, business: 2 };
    for (const choice of ["all", ...SIDES] as const) {
      await choose(page, choice);
      await expect(main.locator("[data-tomorrow] [data-agenda]"), `${choice}, tomorrow`).toHaveCount(tomorrow[choice], LOADED);
    }
    for (const choice of ["all", ...SIDES] as const) {
      await choose(page, choice);
      await expect(main.locator("[data-queue-line='backup']"), `${choice} shows the backup line`).toBeVisible(LOADED);
    }
    // The evening wrap-up lists the promises owed; it is there at some hours only, and where it is, each is under its side.
    await choose(page, "all");
    if ((await main.getByText(seeded.promises.business).count()) > 0) {
      const promises = bySide({ personal: [seeded.promises.personal], job: [seeded.promises.job], business: [seeded.promises.business] });
      await expectUnder(page, main, promises.shown, promises.hidden);
    }
  });

  test("with a side picked, the menu's number beside Today is the number of lines on Today, and the control's label is whole (S-2986)", async ({ page }) => {
    test.setTimeout(120_000);
    await go(page, "today");
    await heading(page, /^Good (morning|afternoon|evening)/);
    for (const choice of ["all", ...SIDES] as const) {
      await choose(page, choice);
      await showEveryLine(page);
      const list = page.locator("main [data-queue-list='needs']");
      // Several questions stand under one row that says how many they are: opened, each is a line of its own.
      const questions = list.locator("[data-row-fold='questions'] [data-key='primary'][aria-expanded='false'], [data-clashes-fold]");
      while ((await questions.count()) > 0) await questions.first().click();
      const drawn = list.locator("[data-line-key]");
      await expect
        .poll(
          async () => {
            const said = page.locator("nav a[data-view='today'] [data-nav-count]");
            return [(await said.count()) > 0 ? Number(await said.textContent()) : 0, await drawn.count()];
          },
          { message: `${choice}: what the menu says and what Today draws`, ...LOADED },
        )
        .toEqual([await drawn.count(), await drawn.count()]);
      const label = sideFilter(page).locator("span").filter({ hasText: "Filter by side" }).first();
      expect(await label.evaluate((el) => el.scrollWidth - el.clientWidth), `${choice}: the label is whole`).toBeLessThanOrEqual(1);
    }
  });

  test("To-dos and questions: each to-do and each question is under its side, and a to-do on no side is under every choice", async ({ page }) => {
    test.setTimeout(120_000);
    await go(page, "work/open");
    await heading(page, "To-dos and questions");
    // The list's column: a wide window also shows the chosen to-do's page beside it, which names the same to-do.
    const main = page.locator("[data-todo-column]");
    await expect(main.getByText(seeded.todos.personal)).toBeVisible(LOADED);
    // The to-dos of the person and the promises others made to them, by side; the one on no side shows in all four.
    const todos = bySide(
      {
        personal: [seeded.todos.personal, seeded.promises.personal],
        job: [seeded.todos.job, seeded.promises.job],
        business: [seeded.todos.business, seeded.promises.business],
      },
      [seeded.todos.none],
    );
    await expectUnder(page, main, todos.shown, todos.hidden);
    // All took the filter bar away (a short list); a side is picked again, where the bar is always drawn, before the other tab opens.
    await choose(page, "personal");
    await page.locator("main").getByRole("button", { name: /^Questions/ }).click();
    const questions = bySide({ personal: [seeded.questions.personal], job: [seeded.questions.job], business: [seeded.questions.business] });
    await expectUnder(page, main, questions.shown, questions.hidden);
  });

  test("Follow-ups: only other people are listed, and the promises they made are under their side", async ({ page }) => {
    test.setTimeout(120_000);
    // The pick is the app's one and is made where the bar is always drawn (Today): a side that is picked keeps the bar on a short list,
    // so the tab chosen below is not lost to a trip back to Today.
    await choose(page, "personal");
    await go(page, "work/followups");
    await heading(page, "Follow-ups");
    const main = page.locator("main");
    // The person's own questions and to-dos are never listed here, and no line points at them (S-1440).
    for (const side of SIDES) await expect(main.getByText(seeded.questions[side])).toHaveCount(0);
    await page.getByRole("button", { name: /^Waiting on them/ }).click();
    await expect(main.getByRole("link", { name: "See your own to-dos" })).toHaveCount(0);
    // The list is by person, each with the promises waiting on them: under a side, only the people who owe something on it.
    await expect(main.getByText(seeded.owed_by.personal).first()).toBeVisible(LOADED);
    const owing = bySide({ personal: [seeded.owed_by.personal], job: [seeded.owed_by.job], business: [seeded.owed_by.business] });
    await expectUnder(page, main, owing.shown, owing.hidden);
  });

  test("the Schedule: each calendar's meetings are under the side it serves", async ({ page }) => {
    test.setTimeout(120_000);
    await go(page, "schedule");
    await heading(page, "Schedule");
    const main = page.locator("main");
    // The meetings are tomorrow: the day view moves one day on.
    await page.getByRole("tab", { name: "Day", exact: true }).click();
    await page.getByRole("button", { name: /^Next/ }).first().click();
    await expect(main.getByText(seeded.meetings.job[0]).first()).toBeVisible(LOADED);
    const meetings = bySide({ personal: [], job: [seeded.meetings.job[0]], business: [seeded.meetings.business[0], seeded.meetings.business[1]] });
    await expectUnder(page, main, meetings.shown, meetings.hidden);
  });

  test("the week ahead card on the Schedule: under one side's filter only that side's rows and those on no side (saying Every side) show, with no sentence", async ({ page }) => {
    test.setTimeout(120_000);
    await go(page, "schedule");
    await heading(page, "Schedule");
    await page.getByRole("tab", { name: "Week", exact: true }).click();
    const card = page.locator("main [data-week-ahead]");
    await expect(card).toBeVisible(LOADED);
    const week = seeded.week;
    await choose(page, "job");
    // The week's line opens in place to its rows.
    const toggle = card.locator("[data-week-ahead-toggle]");
    if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
    await expect(card.getByText(week.job)).toBeVisible(LOADED);
    await expect(card.getByText(week.none)).toBeVisible(LOADED);
    await expect(card.getByText(week.business)).toHaveCount(0, LOADED);
    await expect(card.locator(`[data-week-ahead-row] [data-every-side]`)).toHaveCount(1);
    await expect(card.locator("[data-week-ahead-sentence]")).toHaveCount(0);
    await choose(page, "business");
    await expect(card.getByText(week.business)).toBeVisible(LOADED);
    await expect(card.getByText(week.job)).toHaveCount(0, LOADED);
    await choose(page, "all");
    for (const title of Object.values(week)) await expect(card.getByText(title)).toBeVisible(LOADED);
    await expect(card.locator("[data-every-side]")).toHaveCount(0);
  });

  test("Views: a project in two views shows its to-do under each, one in a single view only under that view, and nothing drops on the switch", async ({ page }) => {
    test.setTimeout(120_000);
    await go(page, "work/open");
    await heading(page, "To-dos and questions");
    const main = page.locator("main");
    const { views, todos, sides } = seeded;
    await expect(main.getByText(views.todo)).toBeVisible(LOADED);
    // Each side's views are in the header's list, a step in under their side, named with it.
    const pickView = (view: string) => pickSide(page, `${sides.job.name}: ${view}`);
    // Under All the shared project's to-do carries a tag for each view it is in.
    await expect(main.getByRole("listitem").filter({ hasText: views.todo }).locator('[data-tag="view"]')).toHaveCount(2);
    await pickView(views.first);
    await expect(main.getByText(views.todo).first(), "the first view shows the shared project").toBeVisible(LOADED);
    await expect(main.getByText(views.only_todo).first(), "the first view shows its own project").toBeVisible(LOADED);
    await expect(main.getByText(todos.none).first(), "a to-do on no side shows under a view").toBeVisible(LOADED);
    await expect(main.getByText(todos.job).first(), "a to-do filed on the side itself shows under its views").toBeVisible(LOADED);
    await expect(main.getByText(todos.personal), "another side's to-do is hidden").toHaveCount(0, LOADED);
    await expect(main.getByText(todos.business), "another side's to-do is hidden").toHaveCount(0, LOADED);
    // The other view still shows the shared project, and not the project only the first view holds.
    await pickView(views.second);
    await expect(main.getByText(views.todo).first(), "the second view still shows the shared project").toBeVisible(LOADED);
    await expect(main.getByText(views.only_todo), "the second view hides what only the first holds").toHaveCount(0, LOADED);
    await expect(main.getByText(todos.none).first()).toBeVisible(LOADED);
  });

  test("a long list that a side makes short leaves the page in the window, with the menu still under its button", async ({ page }) => {
    await page.setViewportSize({ width: 1000, height: 560 });
    await go(page, "work/handled");
    await expect(page.locator("main h1").first()).toBeVisible(LOADED);
    await expect(page.locator("main [data-skeleton]")).toHaveCount(0, LOADED);
    const button = page.locator("[data-side-select]").first();
    const menu = page.getByRole("dialog", { name: "Choose a side" });
    await shortenUnderMenu(page, button, menu);
    await expectPageAndMenuInView(page, button, menu);
    await menu.locator("[data-side-option]").nth(1).click();
    await expectPageAndMenuInView(page, button, menu);
    await menu.getByRole("button", { name: "Done" }).click();
    await expect(menu).toBeHidden();
    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
  });

  test("a page that grows past the window keeps its width, with scroll bars always drawn", async ({ page, baseURL }) => {
    const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined;
    const browser = await page.context().browser()!.browserType().launch({ executablePath, ignoreDefaultArgs: ["--hide-scrollbars"] });
    try {
      const own = await browser.newPage({ baseURL, viewport: { width: 1000, height: 5000 } });
      await own.goto("?token=e2e-token");
      await expect(sideFilter(own)).toBeVisible(LOADED);
      // The page's own right edge, and where the parts of the header stand; the header's color goes on to the window's edge (S-2804).
      const widths = () =>
        own.evaluate(() => [document.querySelector("main")!, ...Array.from(document.querySelectorAll("header:has([data-header-status]) > *"))].map((el) => Math.round(el.getBoundingClientRect().right)));
      await expect.poll(() => own.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight)).toBe(true);
      const short = await widths();
      await own.evaluate(() => {
        document.getElementById("root")!.style.minHeight = "9000px";
      });
      await expect.poll(() => own.evaluate(() => document.documentElement.scrollHeight > window.innerHeight)).toBe(true);
      await laidOut(own);
      expect(short[0], "the scroll bar has a width here").toBeLessThan(1000);
      expect(await widths()).toEqual(short);
    } finally {
      await browser.close();
    }
  });
});
