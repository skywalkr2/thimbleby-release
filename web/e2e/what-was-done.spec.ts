// What the assistant did with one thing that came in (design 7.20), walked as a person does: from the line under Today's heading
// to the list, one mail's row opened in place, every fact, item, word and question that came from it found there with the words
// that came in, and one of them taken back. Nothing on the way asks for an approval. Then the same at a phone's width, with the
// keyboard alone, and in both themes.
import { expect, type Locator, type Page } from "@playwright/test";
import { test } from "./test";
import { screenReady } from "./open-screen";
import { checkAccessibility, nothingToApprove } from "./journey-helpers";

/** The test's own reads are marked as background reads, as the page marks its own: a screen's read holds the assistant's work. */
const AUTH = { Authorization: "Bearer e2e-token", "X-Thimbleby-Read": "background" };
const LOADED = { timeout: 20_000 };
/** The steps a row draws before "{n} more". */
const DRAWN = 10;

interface Case {
  id: string;
  pasted?: string;
  stub_answer?: { ops: Array<{ op: string; text?: string; title?: string }> };
}
interface Step {
  index: number;
  op: string;
  status: string;
  title: string;
  record: { kind: string; id: string } | null;
}
interface Listed {
  days: Array<{ items: Array<{ id: string; title: string; steps: number }> }>;
}

const counted = (one: Case, op: string) => (one.stub_answer?.ops ?? []).filter((o) => o.op === op).length;
const rows = async (page: Page) => ((await (await page.request.get("api/handled/work?q=", { headers: AUTH })).json()) as Listed).days.flatMap((d) => d.items);

/** Hands in the words of one case as something pasted, and gives the row it made once its work is over. */
async function comesIn(page: Page, one: Case): Promise<{ id: string; title: string; steps: number }> {
  // A line of its own makes it another message, not the same one handed in twice.
  const handed = await page.request.post("api/handin", { headers: AUTH, data: { pasted: `${one.pasted}\n\nReference ${Date.now()}`, note: "" } });
  expect(handed.ok(), await handed.text()).toBe(true);
  // Its own row, by its id: another file's checks hand things in on the same server.
  const { request } = (await handed.json()) as { request: string };
  const made = async () => (await rows(page)).filter((r) => r.id === request);
  await expect.poll(async () => (await made()).length, { timeout: 90_000, message: "what came in is one row" }).toBe(1);
  return (await made())[0];
}

/** The change a row is about, as the server keeps it: what every step on screen is checked against. */
async function stepsOf(page: Page, request: string): Promise<Step[]> {
  const all = (await (await page.request.get("api/changes", { headers: AUTH })).json()) as Array<{ id: string; changeset: { ops: Step[] } | null }>;
  return all.find((r) => r.id === request)!.changeset!.ops;
}

const rowOf = (page: Page, id: string): Locator => page.locator("[data-handled-work] [data-standing]").filter({ has: page.locator(`#handled-result-${id}`) });
const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

/** The way there a person takes: the line under Today's heading, then the list of what was done. */
async function openList(page: Page) {
  await page.getByRole("group", { name: "Which list" }).getByRole("button", { name: /^What .+ did/ }).click(LOADED);
  await expect(page.locator("[data-handled-work]")).toBeVisible(LOADED);
}

test("S-1977. a mail's row opens into every fact, item, word and question that came from it, and one fact is taken back there", async ({ page, request, baseURL }) => {
  test.setTimeout(180_000);
  const cases = (await (await request.get(`${new URL(baseURL!).origin}/__e2e/cases`)).json()) as Case[];
  const pick = cases.find((c) => c.pasted && counted(c, "fact") >= 2 && counted(c, "action.add") >= 2 && counted(c, "glossary.add") >= 1 && (c.stub_answer?.ops.length ?? 0) > DRAWN);
  expect(pick, "a case of the fixture has a mail with facts, items and words, more than a row draws at first").toBeTruthy();

  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("?token=e2e-token");
  await screenReady(page);
  const mail = await comesIn(page, pick!);

  // Today asks for no approval of it, and leads to it from one place, with how much is new.
  const way = page.locator("[data-what-was-done]").getByRole("link");
  await expect(way).toHaveText(/^\d+ taken care of$/, LOADED);
  // The menu's "What the assistant did" is another count, of what waits to be looked at: it says so, and no two links of one name
  // stand with two numbers.
  const menu = page.getByRole("navigation", { name: "Views" }).getByRole("link", { name: /^What .+ did/ });
  const waits = (await (await page.request.get("api/waiting", { headers: AUTH })).json()) as { changed: { total: number }; handled: { total: number } };
  const looks = waits.changed.total + waits.handled.total;
  await expect(menu).toHaveAccessibleName(looks > 0 ? new RegExp(`${looks} things? to look at$`) : /^What .+ did$/);
  await expect(page.getByRole("link", { name: /^What .+ did/ })).toHaveCount(1);
  await nothingToApprove(page);
  await way.click();
  await expect(page).toHaveURL(/#work\/handled$/);
  await openList(page);

  const row = rowOf(page, mail.id);
  await expect(row).toBeVisible(LOADED);
  await row.getByRole("button", { name: /^What .+ did \(\d+\)/ }).click();
  const detail = row.getByRole("region", { name: `What was done: ${mail.title}` });
  await expect(detail).toBeVisible(LOADED);
  await expect(page, "it opens in place").toHaveURL(/#work\/handled$/);

  // The words that came in are one press away.
  await expect(detail.getByText("What came in")).toBeVisible();
  await detail.getByRole("button", { name: "Show it", exact: true }).click();
  await expect(detail.locator("[data-handled-source]")).toContainText(pick!.pasted!.split("\n").filter((l) => l.trim().length > 20)[0].replace(/^[-\s]+/, "").slice(0, 40), LOADED);
  await detail.getByRole("button", { name: "Hide it", exact: true }).click();

  // The first steps, then the rest behind "{n} more": nothing is left out because the row is long.
  const steps = detail.locator("[data-item]");
  const kept = await stepsOf(page, mail.id);
  expect(kept.length).toBeGreaterThan(DRAWN);
  await expect(steps).toHaveCount(DRAWN);
  await detail.getByRole("button", { name: `${kept.length - DRAWN} more`, exact: true }).click();
  await expect(steps).toHaveCount(kept.length);
  for (const kind of ["fact", "action.add", "glossary.add"]) {
    expect(kept.filter((s) => s.op === kind).length, `${kind} steps`).toBeGreaterThanOrEqual(1);
  }
  const shown = (await steps.allInnerTexts()).map((text) => text.replace(/\s+/g, " ").toLowerCase());
  for (const step of kept) {
    // The start of its words: a day in them is drawn the way the person writes days.
    const words = step.title.toLowerCase().split(/\s+/).slice(0, 4).join(" ").replace(/[.,:]$/, "");
    expect(shown.some((text) => text.includes(words)), `“${step.title}” (${step.op}) is one of the steps`).toBe(true);
  }
  // Everything that was done has a way back of its own, and none of it asks for an approval.
  const done = kept.filter((s) => s.status === "applied");
  await expect(steps.getByRole("button", { name: /^(Undo|That's wrong): / })).toHaveCount(done.length);
  await nothingToApprove(page);
  expect(await sideways(page)).toBeLessThanOrEqual(0);

  // One fact is taken back; the others stay as they were, and the row says so.
  const fact = steps.filter({ hasText: new RegExp(kept.find((s) => s.op === "fact")!.title.split(" ").slice(-3).join("\\s+").replace(/[.]/g, "\\."), "i") }).first();
  await fact.getByRole("button", { name: /^Undo: / }).click();
  await expect(row).toHaveAttribute("data-standing", /part_undone|asks/, LOADED);
  await expect.poll(async () => (await stepsOf(page, mail.id)).filter((s) => s.status === "undone").map((s) => s.op)).toEqual(["fact"]);
  await expect(fact.getByRole("button", { name: /^Undo: / })).toHaveCount(0);
  await expect(steps).toHaveCount(kept.length);

  // A word it learned is said to be wrong in the same place: it is out of use at once, and can be used again.
  const word = steps.filter({ has: page.getByRole("button", { name: /^That's wrong: / }) }).first();
  const named = (await word.locator(".title").innerText()).trim();
  await word.getByRole("button", { name: /^That's wrong: / }).click();
  const same = steps.filter({ hasText: named });
  await expect(same.getByText("No longer used.")).toBeVisible(LOADED);
  await expect(same.getByRole("button", { name: /^Use again: / })).toBeVisible();

  // Looking is all it took: back on Today nothing is counted as new.
  await page.getByRole("navigation").getByRole("link", { name: /^Today/ }).first().click();
  await screenReady(page);
  await expect(page.locator("[data-what-was-done]").getByRole("link")).toHaveText(/^Taken care of$/, LOADED);
});

for (const scheme of ["light", "dark"] as const) {
  test(`S-1977. at a phone's width the row opens with the keyboard, fits the window and reads well in the ${scheme} theme`, async ({ page, request, baseURL }) => {
    test.setTimeout(180_000);
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("?token=e2e-token#work/handled");
    await openList(page);
    if ((await rows(page)).length === 0) {
      const cases = (await (await request.get(`${new URL(baseURL!).origin}/__e2e/cases`)).json()) as Case[];
      await comesIn(page, cases.find((c) => c.pasted && counted(c, "fact") >= 2)!);
    }
    const row = page.locator("[data-handled-work] [data-standing]").first();
    const open = row.getByRole("button", { name: /^What .+ did \(\d+\)/ });
    await expect(open).toBeVisible(LOADED);
    await open.focus();
    await page.keyboard.press("Enter");
    const steps = row.locator("[data-handled-result] [data-item]");
    await expect(steps.first()).toBeVisible(LOADED);
    // The cursor stays on the control that opened it, and the next stops are inside what it opened.
    await expect(row.getByRole("button", { name: /^Hide what .+ did/ })).toBeFocused();
    let inside = false;
    for (let i = 0; i < 4 && !inside; i += 1) {
      await page.keyboard.press("Tab");
      inside = await page.evaluate(() => !!document.activeElement?.closest("[data-handled-result]"));
    }
    expect(inside, "Tab goes into the steps").toBe(true);
    expect(await sideways(page)).toBeLessThanOrEqual(0);
    // Every step's words are whole and no narrower than a line of text needs.
    for (const box of await steps.locator(".title").all()) {
      const drawn = await box.evaluate((e) => ({ over: e.scrollWidth - e.clientWidth, width: Math.round(e.getBoundingClientRect().width) }));
      expect(drawn.over).toBeLessThanOrEqual(1);
      expect(drawn.width).toBeGreaterThanOrEqual(150);
    }
    await checkAccessibility(page);
  });
}
