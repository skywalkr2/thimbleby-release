// A side is a group, never a project (design 6.32; roadmap check P77): on a fresh workspace after setup with a business, the
// business's page and an empty project's page are read at a narrow, a wide and a very wide window. Neither shows a row of
// "nothing yet" parts (a part with nothing in it is left out, and a page with nothing says so in one line), neither is wider
// than the window, and the business's Edit details is a small form with a name, other names and a description, never the
// project form with a target date, a status or a role. The server (`--just-me`) is a workspace made with nothing besides
// Personal; the test adds the business through the setup route, as setup does, and a project inside it.
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { test } from "./test";

const LOADED = { timeout: 20_000 };
const WIDTHS = [700, 1440, 2000];
// What each empty part of a project's page used to say; none is shown any more.
const EMPTY_PARTS = /Nothing has come in|No facts are recorded|No terms are used|No one is named for any kind of question|Nothing is unknown right now/;
const AUTH = { Authorization: "Bearer e2e-token" };

// Made-up and plain: the business's name and its description, and one project inside it.
const SIDE = "Example Imprint";
const SUMMARY = `${SIDE} is a small independent publisher.`;
const PROJECT = "First catalog";

let side = "";
let project = "";

const go = (page: Page, hash: string) =>
  page.evaluate((to) => {
    window.location.hash = to;
  }, hash);

const wider = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);

test.describe("a business is a group, not a project", () => {
  test.beforeAll(async ({ request }) => {
    const made = await request.post("api/setup/business", { headers: AUTH, data: { name: SIDE, kind: "business", summary: SUMMARY } });
    // A worker that starts beside another, or again after a failure, finds the business there already.
    if (made.ok()) side = (await made.json()).project;
    else side = ((await (await request.get("api/projects", { headers: AUTH })).json()) as Array<{ id: string; name: string }>).find((p) => p.name === SIDE)!.id;
    // A worker that starts again after a failure finds the project there already.
    const added = await request.post("api/projects", { headers: AUTH, data: { name: PROJECT, parent: side } });
    if (added.ok()) project = (await added.json()).id;
    else project = ((await (await request.get("api/projects", { headers: AUTH })).json()) as Array<{ id: string; name: string }>).find((p) => p.name === PROJECT)!.id;
  });

  test.beforeEach(async ({ page }) => {
    await page.goto("?token=e2e-token");
    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
  });

  test("the words that mean each side leave the business page for Advanced, Filing, as chips that work from the keyboard", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await go(page, "settings/business");
    await expect(page.getByRole("heading", { level: 2, name: "Your business", exact: true })).toBeVisible(LOADED);
    await expect(page.getByLabel(/^Words that mark something as/)).toHaveCount(0);
    await go(page, "settings/advanced");
    await page.getByRole("button", { name: /Filing$/ }).click();
    const label = `Words that mark something as ${SIDE}`;
    const box = page.getByLabel(label, { exact: true });
    await expect(box).toBeVisible(LOADED);
    await box.fill("catalog");
    await box.press("Enter");
    const chips = page.getByRole("list", { name: `Words in ${label}`, exact: true });
    await expect(chips.getByText("catalog", { exact: true })).toBeVisible(LOADED);
    await expect(box).toHaveValue("");
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
    expect(results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
    expect(await wider(page)).toBeLessThanOrEqual(0);
    // Each chip is removed from the keyboard, and the word is gone from what is saved.
    const remove = page.getByRole("button", { name: "Remove catalog", exact: true });
    await remove.focus();
    await page.keyboard.press("Enter");
    await expect(chips).toHaveCount(0, LOADED);
    await expect(box).toBeFocused();
  });

  for (const width of WIDTHS) {
    test(`the business's page and an empty project's page show no row of empty parts and fit a ${width}px window`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      for (const [hash, title] of [
        [`records/project/${encodeURIComponent(side)}`, SIDE],
        [`records/project/${encodeURIComponent(project)}`, PROJECT],
      ] as const) {
        await go(page, hash);
        await expect(page.getByRole("heading", { level: 1, name: title, exact: true })).toBeVisible(LOADED);
        const knows = page.locator("[data-project-knows]");
        await expect(knows).toBeVisible(LOADED);
        await expect(knows.locator("[data-skeleton]")).toHaveCount(0, LOADED);
        // Nothing has come in yet: no part is shown empty, and the page says so once, in one line.
        await expect(knows.getByText("doesn't know anything here yet", { exact: false })).toHaveCount(1);
        await expect(knows.getByRole("heading", { level: 3 })).toHaveCount(0);
        expect(await knows.innerText()).not.toMatch(EMPTY_PARTS);
        // Who reads it is a plain line, not a card of its own.
        await expect(knows.getByText("Who reads it:", { exact: false })).toHaveCount(1);
        expect(await wider(page)).toBeLessThanOrEqual(0);
      }
    });
  }

  test("S-1009. a project's whole row on a side's page opens the project from its blank part and from the keyboard, at 1280px and at 390px", async ({ page }) => {
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await page.goto("?token=e2e-token");
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
      const open = async () => {
        await go(page, `records/project/${encodeURIComponent(side)}`);
        const region = page.getByRole("region", { name: "Projects", exact: true });
        await expect(region.getByRole("link", { name: PROJECT })).toBeVisible(LOADED);
        return region;
      };
      const opened = async () => {
        await expect(page.getByRole("heading", { level: 1, name: PROJECT, exact: true })).toBeVisible(LOADED);
        expect(page.url()).toContain(`records/project/${encodeURIComponent(project)}`);
      };

      // The click lands on the blank part of the row, well to the right of the words, not on the title.
      let region = await open();
      const row = region.locator("li", { has: page.getByRole("link", { name: PROJECT }) });
      const box = (await row.boundingBox())!;
      const words = (await region.getByRole("link", { name: PROJECT }).boundingBox())!;
      const x = Math.min(box.x + box.width - 8, words.x + words.width + 40);
      expect(x).toBeGreaterThan(words.x + words.width);
      await page.mouse.click(x, box.y + box.height - 6);
      await opened();

      // The keyboard: one link in the row, reached by Tab, opened by Enter.
      region = await open();
      await expect(region.locator("li", { has: page.getByRole("link", { name: PROJECT }) }).getByRole("link")).toHaveCount(1);
      await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
      await region.getByRole("heading", { level: 2, name: "Projects" }).evaluate((h) => (h as HTMLElement).setAttribute("tabindex", "-1"));
      await region.getByRole("heading", { level: 2, name: "Projects" }).focus();
      await page.keyboard.press("Tab");
      await expect(region.getByRole("link", { name: PROJECT })).toBeFocused();
      await page.keyboard.press("Enter");
      await opened();
    }
  });

  test("the business's page lists its projects and its Edit details has no target date, status or role", async ({ page }) => {
    await go(page, `records/project/${encodeURIComponent(side)}`);
    const inside = page.getByRole("region", { name: "Projects", exact: true });
    await expect(inside.getByRole("link", { name: PROJECT })).toBeVisible(LOADED);
    // A group: no "Edit project", and no project-only rows in its details.
    const details = page.getByRole("region", { name: "Details", exact: true });
    await expect(details.getByText(SUMMARY)).toBeVisible(LOADED);
    await expect(details.getByText(/Target|Status|Phase|Priority|Your role/)).toHaveCount(0);
    await page.getByRole("button", { name: "Edit details" }).click();
    const drawer = page.getByRole("dialog", { name: `Edit ${SIDE}` });
    await expect(drawer).toBeVisible(LOADED);
    await expect(drawer.getByRole("textbox", { name: "Name", exact: true })).toBeFocused();
    await expect(drawer.getByRole("textbox", { name: /Other names/ })).toBeVisible();
    await expect(drawer.getByRole("textbox", { name: "Description" })).toHaveValue(SUMMARY);
    for (const projectOnly of [/Target/, /Status/, /Phase/, /Priority/, /Group/, /Owner/, /Your role/, /Inside/, /AI spending limit/]) {
      await expect(drawer.getByLabel(projectOnly)).toHaveCount(0);
    }
    await expect(page.getByRole("dialog", { name: "Edit project" })).toHaveCount(0);
  });

  test("the Projects screen lists the business as a heading with its project under it, and counts only projects", async ({ page }) => {
    await go(page, "records/projects");
    await expect(page.getByRole("heading", { level: 1, name: "Projects", exact: true })).toBeVisible(LOADED);
    const group = page.getByRole("rowgroup", { name: SIDE });
    await expect(group.getByRole("link", { name: SIDE })).toBeVisible(LOADED);
    await expect(group.getByRole("link", { name: PROJECT })).toBeVisible(LOADED);
    // Only the project has a menu; the business's heading has none.
    await expect(page.getByRole("button", { name: `More actions for ${SIDE}` })).toHaveCount(0);
    await expect(page.getByRole("button", { name: `More actions for ${PROJECT}` })).toBeVisible(LOADED);
  });
});

test.describe("a business is also an organization", () => {
  test.beforeAll(async ({ request }) => {
    // A worker that starts again finds the business there already; saying it again changes nothing.
    const made = await request.post("api/setup/business", { headers: AUTH, data: { name: SIDE, kind: "business", summary: SUMMARY } });
    expect(made.ok()).toBe(true);
    side = (await made.json()).project;
  });

  test.beforeEach(async ({ page }) => {
    await page.goto("?token=e2e-token");
    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
  });

  test("People › Organizations lists the business once, as the person's own, and its page and the business's page name each other", async ({ page }) => {
    await go(page, "records/people");
    const organizations = page.getByRole("region", { name: "Organizations", exact: true });
    const rows = organizations.getByRole("row").filter({ hasText: SIDE });
    await expect(rows).toHaveCount(1, LOADED);
    await expect(rows).toContainText("Your business");
    // It is the one the person works for, and it can't be removed while it is one of their sides.
    await rows.getByRole("button", { name: /^More actions for/ }).click();
    await expect(page.getByRole("menuitem", { name: "Remove" })).toBeDisabled();
    await page.keyboard.press("Escape");
    // The business and its organization are one page: the organization's name opens the business's own page.
    // A plain click on the name opens the page itself.
    await rows.getByRole("link", { name: SIDE }).click();
    await expect(page.getByRole("heading", { level: 1, name: SIDE, exact: true })).toBeVisible(LOADED);
    await expect(page).toHaveURL(/#records\/project\//);
    await expect(page.getByRole("region", { name: "Details", exact: true }).getByText("Organization", { exact: true })).toHaveCount(0);
    expect(await wider(page)).toBeLessThanOrEqual(0);
  });
});
