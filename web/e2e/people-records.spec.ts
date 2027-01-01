// People and record pages (the UI/UX review, batch 6; design 6.32, 7.14): a person's email, phone and sides are added and changed
// after setup; a friend is never asked how the person works with them; a person's page is one panel of details beside what is open
// with them; a to-do opens its own page, has one Edit and one open editor at a time; the business is one page; and Settings has Add a
// business and Add a job. The server (`--sides --plain-stages`) is a workspace with Personal, a job and a business, made as setup
// makes them; /__e2e/sides says what they are called. Names that are typed here are plain made-up ones.
import AxeBuilder from "@axe-core/playwright";
import { expect, type APIRequestContext, type Page } from "@playwright/test";
import { test } from "./test";
import { openAddPerson } from "./journey-helpers";
import { actFixture } from "../src/lib/acts-fixtures";

const LOADED = { timeout: 20_000 };

interface Seeded {
  sides: Record<"personal" | "job" | "business", { id: string; name: string }>;
  todos: Record<"personal" | "job" | "business" | "none", string>;
}
let seeded: Seeded;

const go = (page: Page, hash: string) =>
  page.evaluate((to) => {
    window.location.hash = to;
  }, hash);
const heading = (page: Page, name: string | RegExp) => expect(page.getByRole("heading", { level: 1, name }).first()).toBeVisible(LOADED);
const wider = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);

test.describe("People and record pages", () => {
  test.beforeAll(async ({ request }) => {
    seeded = await (await request.get("__e2e/sides")).json();
  });

  test.beforeEach(async ({ page }) => {
    // An address that names Today is the person asking for Today: the setup walkthrough never takes the page from it once its
    // own read arrives (App.tsx), which it does on a loaded machine when the address names nothing.
    await page.goto("?token=e2e-token#today");
    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
  });

  test("a person is added with an email, a phone and a side, and changed later; a friend is never asked how you work with them", async ({ page }) => {
    test.setTimeout(120_000);
    await go(page, "records/people");
    await heading(page, "People");
    await openAddPerson(page);
    const dialog = page.getByRole("dialog", { name: "Add a person" });
    await expect(dialog.getByRole("textbox", { name: "Full name" })).toBeFocused(LOADED);
    await dialog.getByLabel("Full name").fill("Hattie Fenn");
    // The sides are ticked from the list, and a new person starts with Personal; nothing else is asked.
    const group = dialog.getByRole("group", { name: "Which sides do you know them from?" });
    await expect(group.getByRole("checkbox", { name: "Personal" })).toBeChecked();
    await expect(dialog.getByText("More details")).toHaveCount(0);
    await expect(dialog.getByLabel("Email")).toHaveCount(0);
    await dialog.getByRole("button", { name: "Add a person" }).click();
    await expect(dialog).toHaveCount(0, LOADED);
    await page.getByRole("link", { name: "Hattie Fenn" }).first().click();
    await heading(page, "Hattie Fenn");
    // With no address the page's one primary action asks for one, and the box opens in the contact card.
    await page.getByRole("button", { name: "Add an email to write to Hattie" }).click();
    await page.getByRole("textbox", { name: /^New email for/ }).fill("hattie.fenn@example.com");
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await expect(page.getByRole("button", { name: "Remove hattie.fenn@example.com" })).toBeVisible(LOADED);
    // The card's one Add… menu offers what is still missing.
    await page.getByRole("button", { name: "Add…" }).click();
    await page.getByRole("menuitem", { name: "Phone" }).click();
    await page.getByRole("textbox", { name: /^New phone for/ }).fill("555 0142");
    await page.getByRole("button", { name: "Add", exact: true }).click();
    // Who they are to you is changed on the person's own form.
    await page.getByRole("button", { name: "Edit", exact: true }).first().click();
    const first = page.getByRole("dialog", { name: "Edit person" });
    await first.getByText("More details").click();
    await first.getByRole("combobox", { name: /^Who they are to you/ }).click();
    await page.getByRole("option", { name: "Other…", exact: true }).click();
    await first.getByRole("textbox", { name: "Who they are to you, in your words" }).fill("my cousin");
    await first.getByRole("button", { name: "Save" }).click();
    await expect(first).toHaveCount(0, LOADED);

    // Her page is one panel of details: her email and phone, who she is, her sides, and no work question for a cousin.
    const details = page.getByRole("region", { name: "Details", exact: true });
    await expect(details.getByText("hattie.fenn@example.com")).toBeVisible(LOADED);
    await expect(details.getByText("555 0142")).toBeVisible(LOADED);
    // Who they are is said once, under the name.
    await expect(page.getByText("your cousin")).toBeVisible(LOADED);
    await expect(page.getByText("How you work with them")).toHaveCount(0);
    await expect(page.getByText(/I manage them|I report to them/)).toHaveCount(0);
    // Nothing is said twice: no separate "how to reach" block, no "Name checked", no "Side" beside "Sides".
    await expect(page.getByText("How to reach them")).toHaveCount(0);
    await expect(page.getByText("Name checked")).toHaveCount(0);
    expect(await wider(page)).toBeLessThanOrEqual(0);

    // Later, she is put on the business side too: the work question appears, and a person from work can be marked as left.
    await page.getByRole("button", { name: "Edit", exact: true }).first().click();
    const edit = page.getByRole("dialog", { name: "Edit person" });
    await expect(edit.getByLabel("Email")).toHaveValue("hattie.fenn@example.com");
    await edit.getByRole("group", { name: "Which sides do you know them from?" }).getByRole("checkbox", { name: seeded.sides.business.name }).check();
    await edit.getByLabel("Phone").fill("555 0199");
    await edit.getByRole("button", { name: "Save" }).click();
    await expect(edit).toHaveCount(0, LOADED);
    await expect(details.getByText("555 0199")).toBeVisible(LOADED);
    await expect(page.getByText("How you work with them")).toBeVisible(LOADED);
    await page.getByRole("button", { name: "More actions for Hattie Fenn" }).click();
    await expect(page.getByRole("menuitem", { name: "Mark as left" })).toBeVisible(LOADED);
    await page.keyboard.press("Escape");
  });

  test("People has one Add button: its menu offers Person and Organization, and the organizations list has no button of its own", async ({ page }) => {
    await go(page, "records/people");
    await heading(page, "People");
    const add = page.getByRole("button", { name: "Add", exact: true });
    await add.click();
    await expect(page.getByRole("menuitem")).toHaveText(["Person", "Paste a list of people", "Organization"]);
    await page.getByRole("menuitem", { name: "Organization", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Add an organization" });
    await expect(dialog.getByLabel("Organization name")).toBeFocused(LOADED);
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(page.getByRole("region", { name: "Organizations" }).getByRole("button", { name: /^Add/ })).toHaveCount(0);
    expect(await wider(page)).toBeLessThanOrEqual(0);
  });

  test("a person's name opens their page in one click, Back returns to People with that row selected, and Preview opens the pane", async ({ page, request }) => {
    const name = `Nell Orchard ${Date.now().toString(36)}`;
    expect((await request.post("api/people", { headers: { Authorization: "Bearer e2e-token" }, data: { full_name: name } })).ok()).toBeTruthy();
    await go(page, "records/people");
    await heading(page, "People");
    // One click on the name opens the page, with no pane step between.
    const link = page.getByRole("link", { name, exact: true });
    await link.click();
    await heading(page, name);
    await page.goBack();
    await heading(page, "People");
    await expect(page.locator("tr[aria-selected='true']")).toContainText(name, LOADED);
    await expect(link).toBeFocused(LOADED);
    // Preview is its own action, reached from the keyboard: it selects the row and shows the pane with Edit.
    const row = page.locator("tr[data-row]", { hasText: name });
    await page.goto("?token=e2e-token#records/people");
    await heading(page, "People");
    await row.getByRole("button", { name: `Preview ${name}` }).focus();
    await page.keyboard.press("Enter");
    await expect(page.locator("tr[aria-selected='true']")).toContainText(name, LOADED);
    await expect(page.getByRole("button", { name: "Edit" }).first()).toBeVisible(LOADED);
    expect(await wider(page)).toBeLessThanOrEqual(0);
  });

  // S-1316 and S-1326: a long name and a long title are read whole on their own page and in the lists, and a record's page reads in
  // one order (facts, what is open, history, the box to ask) whether it is a to-do or a person, at both widths.
  const longRecords = async (page: Page, request: APIRequestContext, width: number) => {
    {
      await page.setViewportSize({ width, height: 900 });
      const auth = { Authorization: "Bearer e2e-token" };
      const name = `Bartholomew Featherstonehaugh-Wintringham-Cholmondeley ${Date.now().toString(36)}`;
      const person = (await (await request.post("api/people", { headers: auth, data: { full_name: name } })).json()) as { id: string };
      const title = "Confirm the arrangements for the extraordinary general meeting of the shareholders including catering transport accommodation interpreters";
      const made = await request.post("api/todos", { headers: auth, data: { text: title, owners: [person.id] } });
      expect(made.ok()).toBeTruthy();
      const todoId = ((await made.json()) as { action: string }).action;
      // The table: the name wraps inside its cell, never ends in an ellipsis, and nothing is wider than the window.
      await go(page, "records/people");
      await heading(page, "People");
      const link = page.getByRole("link", { name, exact: true }).first();
      await expect(link).toBeVisible(LOADED);
      const cell = await link.evaluate((el) => {
        const style = getComputedStyle(el);
        return { whiteSpace: style.whiteSpace, textOverflow: style.textOverflow, cut: el.scrollHeight > el.clientHeight + 1 || el.scrollWidth > el.clientWidth + 1 };
      });
      expect(cell.whiteSpace).toBe("normal");
      expect(cell.textOverflow).not.toBe("ellipsis");
      expect(cell.cut).toBe(false);
      expect(await wider(page)).toBeLessThanOrEqual(0);
      // The person's page: the whole name is the heading, and the ask box has its own heading and is last.
      await link.click();
      await heading(page, name);
      const h1 = page.getByRole("heading", { level: 1, name });
      expect(await h1.evaluate((el) => el.scrollHeight <= el.clientHeight + 1)).toBe(true);
      expect(await page.locator("[data-clamped]").count()).toBe(0);
      await expect(page.getByRole("heading", { level: 2, name: /^Ask (about |.* about )/ }).first()).toBeVisible(LOADED);
      expect(await wider(page)).toBeLessThanOrEqual(0);
      // The to-do's page: the whole title, and where the columns stack the facts come before the open lines and the ask box is last.
      await go(page, `records/action/${todoId}`);
      const h1todo = page.getByRole("heading", { level: 1, name: title });
      await expect(h1todo).toBeVisible(LOADED);
      expect(await h1todo.evaluate((el) => el.scrollHeight <= el.clientHeight + 1)).toBe(true);
      const ask = page.getByRole("heading", { level: 2, name: /^Ask .* about this to-do$/ });
      await expect(ask).toBeVisible(LOADED);
      const facts = page.locator("[data-todo-page] .record-side").first();
      await expect(facts).toBeVisible(LOADED);
      const [f, a] = await Promise.all([facts.boundingBox(), ask.boundingBox()]);
      // Side by side, both columns start at the same height: an empty part over the ask box takes no room.
      expect(a!.y, "the ask box is never above the facts").toBeGreaterThanOrEqual(f!.y);
      if (width < 1100) {
        // Stacked: the facts come first, the page's own lines after them, the ask box last.
        expect(a!.y, "the ask box is below the facts").toBeGreaterThanOrEqual(f!.y + f!.height);
        const main = await page.locator("[data-todo-page] .record-main").first().boundingBox();
        expect(f!.y).toBeLessThan(main!.y);
      }
      expect(await wider(page)).toBeLessThanOrEqual(0);
    }
  };
  test("at 1024px a long name and a long to-do title wrap in full, and the page reads facts first and the ask box last", async ({ page, request }) => {
    test.setTimeout(120_000);
    await longRecords(page, request, 1024);
  });
  test("at 1440px a long name and a long to-do title wrap in full, and the page reads facts first and the ask box last", async ({ page, request }) => {
    test.setTimeout(120_000);
    await longRecords(page, request, 1440);
  });

  test("a person's page has one way back, named for where it was opened from, and a missing page is the one not-found page (S-1391)", async ({ page, request }) => {
    const name = `Wynn Orchard ${Date.now().toString(36)}`;
    expect((await request.post("api/people", { headers: { Authorization: "Bearer e2e-token" }, data: { full_name: name } })).ok()).toBeTruthy();
    await go(page, "records/people");
    await heading(page, "People");
    await page.getByRole("link", { name, exact: true }).click();
    await heading(page, name);
    // One back link, a real link, named for People; the older "People ›" crumb and a bare "Back" are gone.
    const back = page.locator("[data-back-link] a");
    await expect(back).toHaveCount(1, LOADED);
    await expect(back).toHaveAccessibleName("Back to People");
    await expect(back).toHaveAttribute("href", /#records\/people$/);
    await expect(page.getByRole("button", { name: "Back", exact: true })).toHaveCount(0);
    await back.click();
    await heading(page, "People");
    // A page that is not there says one sentence under the one way back, at 1440 and 1024.
    for (const width of [1440, 1024]) {
      await page.setViewportSize({ width, height: 900 });
      await go(page, "records/person/PER-9999");
      await heading(page, "This page isn't here any more: it was removed or its link is old.");
      await expect(page.locator("[data-back-link] a")).toHaveAccessibleName("Back to People");
      expect(await wider(page), `at ${width}px`).toBeLessThanOrEqual(0);
    }
  });

  test("a person who was removed has a page that says so and when, and Restore brings the page back", async ({ page }) => {
    test.setTimeout(120_000);
    await go(page, "records/people");
    await heading(page, "People");
    await openAddPerson(page);
    const dialog = page.getByRole("dialog", { name: "Add a person" });
    await expect(dialog.getByRole("textbox", { name: "Full name" })).toBeFocused(LOADED);
    await dialog.getByLabel("Full name").fill("Wren Tallis");
    await dialog.getByRole("button", { name: "Add a person" }).click();
    await expect(dialog).toHaveCount(0, LOADED);
    // The new person is selected and the list has settled before the name is clicked, so the click never lands on a row about to be replaced.
    await expect(page.locator("tr[aria-selected='true']")).toContainText("Wren Tallis", LOADED);
    await page.getByRole("link", { name: "Wren Tallis" }).first().click();
    await heading(page, "Wren Tallis");
    const address = await page.evaluate(() => window.location.hash);

    // Removing them from their page leaves a card that says they were removed, not a dead end.
    await page.getByRole("button", { name: "More actions for Wren Tallis" }).click();
    await page.getByRole("menuitem", { name: "Remove" }).click();
    await expect(page.getByText("Wren Tallis was removed")).toBeVisible(LOADED);
    // Their page, opened again later, says the same, with when; nothing was lost.
    await go(page, "records/people");
    await heading(page, "People");
    await go(page, address.replace(/^#/, ""));
    await expect(page.getByText("Wren Tallis was removed")).toBeVisible(LOADED);
    await expect(page.getByText(/^Removed .*Their record is kept/)).toBeVisible(LOADED);
    await page.getByRole("button", { name: "Restore" }).click();
    await heading(page, "Wren Tallis");
    await expect(page.getByText("Restored Wren Tallis.")).toBeVisible(LOADED);
    await expect(page.getByText("Wren Tallis was removed")).toHaveCount(0);
  });

  test("a name already on the list is said while it is typed, and the person's page has tabs, a timeline and one line to ask in", async ({ page }) => {
    test.setTimeout(120_000);
    await go(page, "records/people");
    await heading(page, "People");
    await openAddPerson(page);
    const dialog = page.getByRole("dialog", { name: "Add a person" });
    // Someone from the list: the first person other than the person the app is for.
    const links = page.locator('main a[href*="#records/person/"]');
    await expect(links.nth(1)).toBeVisible(LOADED);
    const existing = ((await links.nth(1).textContent()) ?? "").trim();
    await dialog.getByLabel("Full name").fill(existing.toLowerCase());
    await expect(dialog.getByText(/ is saved already\. Is that them\?$/)).toContainText(existing, LOADED);
    await expect(dialog.getByRole("button", { name: "That's them" })).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Add a person" })).toBeDisabled();
    await dialog.getByRole("button", { name: "Cancel" }).click();

    await go(page, ((await links.nth(1).getAttribute("href")) ?? "").replace(/^.*#/, ""));
    await heading(page, existing);
    await expect(page.getByRole("button", { name: "Overview" })).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("button", { name: /^Open items/ })).toBeVisible(LOADED);
    // One line to ask in, with no "nothing has been said" sentence over it.
    await expect(page.getByRole("textbox", { name: "What do you want to know, or have done?" })).toBeVisible(LOADED);
    await expect(page.getByText("Nothing has been said about this yet.")).toHaveCount(0);
    await page.getByRole("button", { name: "Activity", exact: true }).click();
    await expect(page.getByRole("region", { name: "Activity" })).toBeVisible(LOADED);
    const results = await new AxeBuilder({ page }).analyze();
    expect(results.violations.map((v) => v.id)).toEqual([]);
    for (const width of [390, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      // The page as it is drawn at its new width.
      await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
      expect(await wider(page), `at ${width}px`).toBeLessThanOrEqual(0);
    }
  });

  test("a to-do's title opens its page, which has Mark done; its menu has one Edit, one editor is open at a time and Escape closes it", async ({ page }) => {
    test.setTimeout(120_000);
    await go(page, "work/open");
    await heading(page, "To-dos and questions");
    const row = page.getByRole("listitem").filter({ hasText: seeded.todos.job }).first();
    await expect(row).toBeVisible(LOADED);
    await row.getByRole("button", { name: /^More actions for/ }).click();
    await expect(page.getByRole("menuitem", { name: "Reassign…" })).toHaveCount(0);
    await expect(page.getByRole("menuitem", { name: /^Correct / })).toHaveCount(0);
    await page.getByRole("menuitem", { name: "Edit" }).click();
    // Edit has every field: the words, the day, who does it and the project.
    await expect(row.getByRole("textbox", { name: "Title" })).toBeFocused(LOADED);
    await expect(row.getByRole("combobox", { name: "Owner" })).toBeVisible(LOADED);
    // The words are as the list shows them: nothing in them is a date written as numbers.
    await expect(row.getByRole("textbox", { name: "Title" })).toHaveValue(seeded.todos.job);
    // A second editor on the same row closes the first.
    await row.getByRole("button", { name: /^More actions for/ }).click();
    await page.getByRole("menuitem", { name: "Add a note" }).click();
    await expect(row.getByRole("textbox", { name: "Title" })).toHaveCount(0);
    await expect(row.getByRole("textbox", { name: "Your note" })).toBeVisible(LOADED);
    await row.getByRole("textbox", { name: "Your note" }).press("Escape");
    await expect(row.getByRole("textbox", { name: "Your note" })).toHaveCount(0);

    // Beside the list (a wide window) the title shows the to-do in the pane, whose own title is the link to its page.
    await row.getByRole("link", { name: seeded.todos.job }).click();
    await page.locator("[data-detail-pane]").getByRole("link", { name: seeded.todos.job }).click();
    await heading(page, seeded.todos.job);
    await expect(page.getByRole("button", { name: "Mark done" })).toBeVisible(LOADED);
    // Each fact once, in words, and no draft heading with developer help over an empty box.
    await expect(page.getByText("Wording", { exact: true })).toHaveCount(0);
    await expect(page.getByText(/It is long text/)).toHaveCount(0);
    await expect(page.getByText("Where it came from")).toHaveCount(0);
    const results = await new AxeBuilder({ page }).analyze();
    expect(results.violations.map((v) => v.id)).toEqual([]);
  });

  test("a to-do that is too long says so beside the field before it is sent", async ({ page }) => {
    await go(page, "work/open");
    await heading(page, "To-dos and questions");
    await page.getByRole("textbox", { name: "Add a to-do" }).fill("Call the printer");
    const words = page.getByRole("textbox", { name: "Add a to-do" });
    await words.fill("w".repeat(312));
    await expect(page.getByText(/12 characters too long/)).toBeVisible(LOADED);
    await words.press("Enter");
    await expect(page.getByRole("region", { name: "Notifications" }).getByText(/^Added:/)).toHaveCount(0);
    await words.fill("Water the ferns");
    await expect(page.getByText(/characters too long/)).toHaveCount(0);
  });

  // Y05: Remove and Add another are never under the 24px floor a control may be, at a desktop and at a phone width.
  for (const width of [1440, 390]) {
    test(`Remove and Add another on a person's contact details are at least 24px high at ${width}px`, async ({ page, request }) => {
      test.setTimeout(120_000);
      const made = await request.post("api/people", { headers: { Authorization: "Bearer e2e-token" }, data: { full_name: `Ivo Rennick ${width}`, how_to_reach: { email: [`ivo.rennick${width}@example.com`] } } });
      const person = (await made.json()) as { id: string };
      await page.setViewportSize({ width, height: 900 });
      await go(page, `records/person/${encodeURIComponent(person.id)}`);
      await expect(page.getByText(`ivo.rennick${width}@example.com`).first()).toBeVisible(LOADED);
      const remove = page.getByRole("button", { name: new RegExp(`^Remove ivo\\.rennick${width}@example\\.com`) }).first();
      const another = page.getByRole("button", { name: /^Add another/ }).first();
      for (const control of [remove, another]) {
        await expect(control).toBeVisible(LOADED);
        const box = (await control.boundingBox())!;
        expect(box.height, await control.innerText()).toBeGreaterThanOrEqual(23.5);
        expect(box.width).toBeGreaterThanOrEqual(23.5);
      }
    });
  }

  // The page and the hand-in are real; what the assistant wrote is given here, since what is measured is where it shows.
  for (const width of [1440, 390]) {
    test(`at ${width}px Draft a message asks what to say in one box on the person's page and shows the draft there to copy, with no mail connected and nothing sent (S-2841)`, async ({ page, request }, info) => {
      await page.setViewportSize({ width, height: 900 });
      const name = `Wren Aldous ${Date.now().toString(36)}`;
      const auth = { headers: { Authorization: "Bearer e2e-token" } };
      const made = await request.post("api/people", { ...auth, data: { full_name: name, how_to_reach: { email: [`wren.${Date.now()}@example.com`] }, sides: [seeded.sides.business.id] } });
      expect(made.ok()).toBeTruthy();
      const { id } = (await made.json()) as { id: string };
      let handed = "";
      await page.route(/\/api\/changes\/REQ-\d+$/, async (route) => {
        if (!handed || !route.request().url().endsWith(handed)) return route.continue();
        const real = (await (await route.fetch()).json()) as Record<string, unknown>;
        const written = [{ kind: "message", id: "XACT-900", label: "The proofs", record: { kind: "act", id: "XACT-900" } }];
        await route.fulfill({ json: { ...real, state: "review", changeset: { id: "CS-900", summary: "", status: "applied", reviewed: false, trust: "trusted", ops: [], made: written } } });
      });
      await page.route(/\/api\/acts\?/, (route) => route.fulfill({ json: { acts: handed ? [actFixture({ id: "XACT-900", channel: "copy" })] : [] } }));
      await go(page, `records/person/${id}`);
      await heading(page, name);
      const address = page.url();
      await page.getByRole("button", { name: "Draft a message" }).click();
      const form = page.getByRole("region", { name: "Draft a message" });
      const box = form.getByRole("textbox", { name: `What do you want to say to ${name}?` });
      await expect(box).toBeFocused();
      await box.fill("the proofs ship on Monday");
      expect(await wider(page)).toBeLessThanOrEqual(0);
      await page.screenshot({ path: info.outputPath(`draft-box-${width}.png`) });
      const sent = page.waitForResponse((r) => r.url().endsWith("/api/handin/sheet"));
      await form.getByRole("button", { name: "Draft it" }).click();
      handed = ((await (await sent).json()) as { request: string }).request;
      await expect(form.getByText("The proofs ship on Monday.")).toBeVisible(LOADED);
      await expect(form.getByRole("button", { name: "Copy", exact: true })).toBeVisible();
      await expect(form.getByRole("button", { name: "Edit draft" })).toBeVisible();
      expect(page.url()).toBe(address);
      expect(await wider(page)).toBeLessThanOrEqual(0);
      await form.scrollIntoViewIfNeeded();
      await page.screenshot({ path: info.outputPath(`draft-shown-${width}.png`) });
    });
  }

  test("Notes is a screen of its own, reached from the side menu", async ({ page }) => {
    await page.getByRole("navigation", { name: "Views" }).getByRole("link", { name: "Notes", exact: true }).click();
    await heading(page, "Notes");
    await expect(page.getByText(/^No notes yet\./)).toBeVisible(LOADED);
    expect(await wider(page)).toBeLessThanOrEqual(0);
  });

  test("Settings adds a job and a business, and removing one asks about its organization; the business has one page", async ({ page }) => {
    test.setTimeout(180_000);
    // Each attempt adds its own business: an automatic re-run shares the server with the attempt before it, which may
    // have left its business behind.
    const business = test.info().retry ? `Quarry Studio ${test.info().retry + 1}` : "Quarry Studio";
    const employer = test.info().retry ? `Cedar Works ${test.info().retry + 1}` : "Cedar Works";
    await go(page, "settings/business");
    await expect(page.getByRole("heading", { level: 2, name: "Your business", exact: true })).toBeVisible(LOADED);
    await page.getByRole("button", { name: "Add a job or business" }).click();
    const dialog = page.getByRole("dialog", { name: "Add a job or business" });
    await dialog.getByLabel(/^Business name/).fill(business);
    await dialog.getByLabel(/^What it is/).fill("Prints and binds small books.");
    await dialog.getByRole("button", { name: "Add" }).click();
    // Waited for by what the add does (the row in the list), not by its toast, which goes away on its own and can be gone before a busy
    // machine looks for it.
    const row = page.getByRole("listitem", { name: business, exact: true });
    await expect(row).toBeVisible(LOADED);

    // Its organization is the same thing: People › Organizations opens its own page, not a second one.
    await go(page, "records/people");
    const organizations = page.getByRole("region", { name: "Organizations", exact: true });
    await organizations.getByRole("link", { name: business, exact: true }).click();
    await expect(page).toHaveURL(/#records\/project\//, LOADED);
    await heading(page, business);

    // Removing it asks what happens to what is in it and whether its organization goes too; Undo brings both back.
    await go(page, "settings/business");
    await row.getByRole("button", { name: `More actions for ${business}`, exact: true }).click();
    await page.getByRole("menuitem", { name: "Remove" }).click();
    const ask = row.getByRole("group", { name: new RegExp(`What happens to the projects and to-dos in ${business}\\b`) });
    await ask.getByRole("checkbox", { name: new RegExp(`Also take ${business} off your list of organizations`) }).check();
    await ask.getByRole("button", { name: "Move them to Personal" }).click();
    // Waited for by what the removal does, not by its toast; the row leaves when the removal is answered.
    await expect(row).toHaveCount(0, LOADED);
    await go(page, "records/people");
    await expect(page.getByRole("region", { name: "Organizations", exact: true }).getByText(business, { exact: true })).toHaveCount(0, LOADED);
    expect(await wider(page)).toBeLessThanOrEqual(0);

    // A job is added the same way, with only the employer's name to give.
    await go(page, "settings/business");
    await page.getByRole("button", { name: "Add a job or business" }).click();
    const job = page.getByRole("dialog", { name: "Add a job or business" });
    await job.getByRole("radio", { name: "Job" }).click();
    await expect(job.getByLabel(/^What it is/)).toHaveCount(0);
    await job.getByLabel(/^Employer/).fill(employer);
    await job.getByRole("button", { name: "Add" }).click();
    await expect(page.getByRole("listitem", { name: employer, exact: true })).toBeVisible(LOADED);
  });

  test("someone the assistant added is New with who added them, why and Undo, counted in the menu, until the entry is opened (S-2803)", async ({ page, request }, info) => {
    test.setTimeout(120_000);
    // A run again on the same server adds two others.
    const run = info.repeatEachIndex * 10 + info.retry;
    const again = run ? ` ${run}` : "";
    const [first, second] = [`Imre Vasko${again}`, `Liesel Marchetti-Oosterhout${again}`];
    await request.post("__e2e/add-people", { data: { [first]: 3, [second]: 1 } });
    await go(page, "records/people");
    await heading(page, "People");
    const imre = page.getByRole("row").filter({ has: page.getByRole("link", { name: first, exact: true }) });
    const liesel = page.getByRole("row").filter({ has: page.getByRole("link", { name: second, exact: true }) });
    await expect(imre).toContainText(/New\s*Added by .+: you wrote to them 3 times/, LOADED);
    await expect(liesel).toContainText(/you wrote to them once/);
    const entry = page.getByRole("navigation", { name: "Views" }).locator("a[data-view='records/people']");
    await expect(entry).toBeVisible();
    await expect(entry.locator("[data-nav-count]")).toHaveCount(0);
    const found = await new AxeBuilder({ page }).include("main").withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
    expect(found.violations.flatMap((v) => v.nodes.map((n) => `${v.id}: ${n.html} ${n.any.map((c) => c.message).join("; ")}`))).toEqual([]);
    for (const width of [1440, 1024, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await expect(liesel).toBeVisible(LOADED);
      await expect.poll(() => wider(page), { message: `wider than ${width}` }).toBeLessThanOrEqual(0);
      // The words stand under the name and take none of its room: a short name stays on one line. Read in one go, as the page is
      // still laying itself out right after the window changed.
      await expect
        .poll(() =>
          imre.evaluate((row) => {
            const name = row.querySelector<HTMLElement>("a[href*='person']")!;
            const text = document.createRange();
            text.selectNodeContents(name);
            const words = row.querySelector("[data-added-by]")!.getBoundingClientRect();
            return { under: words.top >= name.getBoundingClientRect().bottom - 1, lines: new Set([...text.getClientRects()].map((r) => Math.round(r.top))).size };
          }), { message: `the name and the words at ${width}` })
        .toEqual({ under: true, lines: 1 });
      await imre.scrollIntoViewIfNeeded();
      await page.screenshot({ path: info.outputPath(`people-new-${width}.png`) });
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await liesel.getByRole("button", { name: `Undo adding ${second}`, exact: true }).click();
    await expect(liesel).toHaveCount(0, LOADED);
    await expect(page.getByText(`Took ${second} out of People. They won't be added again.`)).toBeVisible();

    await page.getByRole("link", { name: first, exact: true }).first().click();
    await heading(page, first);
    await expect(page.getByText(/Added by .+: you wrote to them 3 times/)).toBeVisible(LOADED);
    await page.screenshot({ path: info.outputPath("person-added-1440.png") });
    await go(page, "records/people");
    await expect(imre).toBeVisible(LOADED);
    await expect(imre.getByText("New", { exact: true })).toHaveCount(0, LOADED);
  });
});
