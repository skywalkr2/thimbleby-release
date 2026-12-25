// What the assistant learned reads in plain words (S-0580, S-0581), at a wide window and a phone's: every row of What it has
// learned says what it is, where it applies and where it came from, is in use, and has one way to say it is wrong; none of the
// old internal words are on screen; and nothing scrolls sideways. The list and the people found in mail are served by the test,
// so the check is of the screen and not of the demo's data.
import { expect, type Page } from "@playwright/test";
import { daytimeAt } from "./clock";
import { openScreen } from "./open-screen";
import { test } from "./test";

const AUTH = { Authorization: "Bearer e2e-token" };
const INTERNAL = /Keep for|Filing notes|filing notes|selected kinds|incoming material|not instructions|Expires |task_kinds|applies_to/;

/** Learned a few days ago, whatever today is: what has not been used in a month is behind a fold. */
const LEARNED = new Date(Date.parse(daytimeAt) - 3 * 86_400_000).toISOString();

const entry = (over: Record<string, unknown>) => ({
  id: "LES-1",
  kind: "lesson",
  version: 3,
  text: "Alerts like this about the website are work: make each one a to-do.",
  status: "active",
  activated: "correction",
  learned_from: "assistant",
  trust: "trusted",
  learned_at: LEARNED,
  kept_at: LEARNED,
  applies_to: { scope: "workspace", task_kinds: [], projects: [], except: [], people: [], records: [] },
  evidence: null,
  came_from: "correction",
  id_patterns: [],
  messages: 0,
  asks: false,
  used: 0,
  given: 0,
  ...over,
});

async function projectId(page: Page): Promise<string> {
  const projects = (await (await page.request.get("api/projects", { headers: AUTH })).json()) as { id: string; side: boolean }[];
  return projects.find((p) => !p.side)!.id;
}

for (const size of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
  test(`every row of what was learned is in plain words at ${size.width}px, none asks to be kept, and nothing scrolls sideways`, async ({ page }) => {
    await page.setViewportSize(size);
    const project = await projectId(page);
    const learned = [
      entry({
        id: "LES-1",
        applies_to: { scope: "projects", projects: [project], task_kinds: ["sort-mail"], except: [], people: [], records: [] },
        evidence: { quote: "12 pages now return an error when a search service visits them", source: "SRC-1" },
        activated: "input",
        learned_from: "input",
        trust: "untrusted",
        messages: 1,
      }),
      entry({ id: "LES-2", text: "Make each website alert a to-do for a fix.", evidence: { quote: "should be created as to-dos for fixes" } }),
      entry({
        id: "ROU-1",
        kind: "routing_entry",
        text: "Photos go to the designer.",
        applies_to: { scope: "workspace", task_kinds: ["notes"], projects: [], except: [], people: [], records: [] },
      }),
    ];
    await page.route("**/api/knowledge", (route) => route.fulfill({ json: learned }));
    await openScreen(page, "records/knowledge");
    const rows = page.getByRole("main").getByRole("listitem").filter({ has: page.getByRole("button", { name: /^That's wrong: / }) });
    await expect(rows).toHaveCount(3);
    const texts = await rows.allTextContents();
    for (const text of texts) expect(text).not.toMatch(INTERNAL);
    await expect(page.getByRole("main").getByRole("button", { name: /^(Keep|Looks good)/ })).toHaveCount(0);
    await expect(page.getByText(/waiting for your OK/i)).toHaveCount(0);
    // Only the one from outside says so, on its own row: the mark never stands over the person's own words.
    expect(texts.filter((text) => text.includes("From outside"))).toHaveLength(1);
    expect(texts.find((text) => text.includes("From outside"))).toContain("Alerts like this about the website are work");
    // A row's words are on screen whole, never cut.
    const cut = await rows.first().evaluate((li) => [...li.querySelectorAll("*")].filter((el) => el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).overflowX !== "visible").length);
    expect(cut).toBe(0);
    const sideways = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(sideways).toBeLessThanOrEqual(0);
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });
}

// A person the assistant offered is a row of the people found in mail: it says how they would be added, Keep adds them in one
// change that Undo takes back, and "Not this one" leaves them out (S-0534).
async function offeredPersonRow(page: Page, size: { width: number; height: number }) {
  {
    await page.setViewportSize(size);
    const people = [
      { id: "POFR-1", version: 1, name: "Dana Sample", address: "dana@example.com", why: "Writes to you every week and you reply: likely your accountant.", relation: "your accountant", sides: ["Work"], count: 12, offered: true, hold: null, copies: 0, messages: [], group: null, business: false },
      { id: "POFR-2", version: 1, name: "Robin Sample", address: "robin@example.com", why: "You write to them often.", relation: null, sides: [], count: 4, offered: true, hold: null, copies: 0, messages: [], group: null, business: false },
    ];
    const posted: string[] = [];
    await page.route("**/api/today/queue", (route) =>
      route.fulfill({
        json: [{ key: "people_offers", group: "review", kind: "people_offers", count: 2, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} }],
      }),
    );
    await page.route("**/api/knowledge/people", (route) => route.fulfill({ json: { people } }));
    await page.route("**/api/knowledge/people/*/*", (route) => {
      posted.push(new URL(route.request().url()).pathname.split("/api/")[1]);
      return route.fulfill({ json: { changeset: "CS-900" } });
    });
    await openScreen(page, "today");
    // People found in mail are a Today line of their own, not part of what was learned (H5-78).
    await expect(page.locator('[data-queue-line="people_offers"]')).toContainText("Pick which of the 2 people found in your mail to add");
    await page.locator('[data-queue-line="people_offers"]').getByRole("button", { name: "Pick", exact: true }).click();
    const drawer = page.getByRole("dialog");
    const rows = drawer.getByRole("listitem");
    await expect(rows).toHaveCount(2);
    const texts = await rows.allTextContents();
    expect(texts[0]).toContain("Dana Sample");
    expect(texts[0]).toContain("Added as your accountant");
    expect(texts[0]).toContain("On Work");
    expect(texts[1]).not.toContain("Added as");
    for (const text of texts) expect(text).not.toMatch(INTERNAL);
    await rows.first().getByRole("button", { name: "Add to People" }).click();
    await expect.poll(() => posted).toContain("knowledge/people/POFR-1/keep");
    await expect(page.getByRole("region", { name: "Notifications" }).getByText("Added Dana Sample to People.")).toBeVisible();
    await rows.nth(1).getByRole("button", { name: "More actions for Robin Sample" }).click();
    await page.getByRole("menuitem", { name: "Not this one" }).click();
    await expect.poll(() => posted).toContain("knowledge/people/POFR-2/not-this-one");
    const sideways = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(sideways).toBeLessThanOrEqual(0);
    await page.unrouteAll({ behavior: "ignoreErrors" });
  }
}

test("an offered person is a row of the review at 1440px, kept or left out from it, and nothing scrolls sideways (S-0534)", async ({ page }) => {
  await offeredPersonRow(page, { width: 1440, height: 900 });
});

test("an offered person is a row of the review at 390px, kept or left out from it, and nothing scrolls sideways (S-0534)", async ({ page }) => {
  await offeredPersonRow(page, { width: 390, height: 844 });
});
