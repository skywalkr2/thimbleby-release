// One click that takes back a step reads only what it changed (what the assistant did, design 7.20): from the click to the screen being ready again, the page saves once and
// reads again only the screens that show what was written, fewer than 11 reads (the brief is read in two forms). Each read made after an Undo shows
// something an Undo can change (the queue, the counts, the brief, the browser-notice count, Handled for you's count); a lower
// bar left some of them stale. The time the review took is recorded as its own small write, which may fall in the window or
// not; it is not a read and is left out of the count. The requests are printed.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { ASIDE, nothingInHand } from "./journey-helpers";
import { openScreen, screenReady } from "./open-screen";

// The week's goals on Today (S-0762) read the Monday form of the brief on every day: a second brief read an Undo can change.
const MOST_READS = 11;
/** Longer than the pause between two rounds of the stream's reads (`BACKGROUND_READ_WINDOW_MS`), so a late round is counted. */
const LATE_READS_MS = 7000;
/** The most a press on an open page may read again: about 14 to 16 before the table was completed, 55 when it read everything. */
const MOST_READS_OF_A_PRESS = 25;
const REVIEW_TIME = "POST /api/quality/review-time";

const AUTH = { Authorization: "Bearer e2e-token" };

test("S-1977. a field that was set shows what it was and what it is, and taking it back makes fewer than 11 reads", async ({ page, request, baseURL }) => {
  test.setTimeout(120_000);
  const cases = (await (await request.get(`${new URL(baseURL!).origin}/__e2e/cases`)).json()) as Array<{ pasted?: string; stub_answer?: { ops: Array<{ op: string }> } }>;
  const ops = (c: (typeof cases)[number]) => (c.stub_answer?.ops ?? []).map((o) => o.op);
  const pick = cases.find((c) => c.pasted && ops(c).length === 1 && ops(c)[0] === "record.set");
  expect(pick, "a case of the fixture has a mail that sets one field").toBeTruthy();
  const handed = await page.request.post("api/handin", { headers: AUTH, data: { pasted: pick!.pasted, note: "" } });
  expect(handed.ok(), await handed.text()).toBe(true);
  await openScreen(page, "work/handled");
  await page.getByRole("group", { name: "Which list" }).getByRole("button", { name: /^What .+ did/ }).click();
  const row = page.locator("[data-handled-work] [data-standing]").first();
  await expect(row).toHaveAttribute("data-standing", "done", { timeout: 60_000 });
  await row.getByRole("button", { name: /^What .+ did \(1\)/ }).click();
  const step = row.locator("[data-handled-result] [data-item]").first();
  await expect(step.locator("[data-side=before]")).toBeVisible();
  await expect(step.locator("[data-side=now]")).toBeVisible();
  const undo = step.getByRole("button", { name: /^Undo/ });
  await expect(undo).toBeVisible();
  // What the app does once as it starts (its first backup, looking for an update) is over: only the click is counted.
  await page.waitForTimeout(LATE_READS_MS);
  const made: string[] = [];
  page.on("request", (request) => {
    if (new URL(request.url()).pathname.includes("/api/")) made.push(`${request.method()} ${new URL(request.url()).pathname}`);
  });
  await undo.click();
  await expect(row).toHaveAttribute("data-standing", "undone");
  await screenReady(page);
  console.log(`requests after one click on what was done: ${made.length}\n  ${made.join("\n  ")}`);
  const posts = made.filter((r) => r.startsWith("POST") && r !== REVIEW_TIME);
  expect(posts).toHaveLength(1);
  expect(posts[0]).toMatch(/^POST \/api\/changesets\/CS-\d+\/undo$/);
  expect(made.filter((r) => r.startsWith("GET")).length).toBeLessThan(MOST_READS);
});

// ---- what is read after the page looks ready -------------------------------------------------------------------------
// The live stream's news arrives after a press has been drawn, so its reads come past the ready mark, where the count above
// does not look. A press, and the assistant's own work, read again only what they wrote (design 6.28, S-1890): never the
// settings, the sources or what the app is, which neither can change. (What an add-on offers on a to-do is read again after a
// change to a to-do, since it may depend on it; an account's Last worked line is read again after a run, S-1947.)
const NOT_FROM_A_RECORD = /\/api\/(settings|runtime-config|watch|ai\/accounts|ai\/endpoints|panels)$/;
const NOT_FROM_A_RUN = /\/api\/(settings|runtime-config|watch|ai\/endpoints|panels|plugin-actions)$/;

function readsOf(page: Page): string[] {
  const made: string[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (request.method() === "GET" && path.includes("/api/") && !path.endsWith("/events")) made.push(path);
  });
  return made;
}

test("Adding a to-do reads again only what a to-do changes, also after the page is ready", async ({ page }) => {
  await openScreen(page, "work/open");
  await quiet(page); // what opening the page started is over, and so is what the assistant was doing
  const made = readsOf(page);
  const box = page.getByPlaceholder(/^Add a to-do/).first();
  await box.fill("Ring the venue tomorrow");
  await box.press("Enter");
  await expect(page.getByText("Ring the venue", { exact: false }).first()).toBeVisible();
  await page.waitForTimeout(LATE_READS_MS);
  console.log(`reads after one to-do: ${made.length}\n  ${made.join("\n  ")}`);
  expect(made.filter((path) => NOT_FROM_A_RECORD.test(path))).toEqual([]);
  expect(made.length).toBeLessThan(25);
});

test("The assistant's own work never makes an open page read everything", async ({ page }) => {
  await openScreen(page, "work/open");
  await page.waitForTimeout(LATE_READS_MS);
  const made = readsOf(page);
  const handed = await page.request.post("api/handin", { data: { note: "Lunch with the venue is on Friday at noon." } });
  expect(handed.ok()).toBe(true);
  await expect.poll(() => made.length, { timeout: 20_000 }).toBeGreaterThan(0); // the page heard of it
  await page.waitForTimeout(LATE_READS_MS);
  console.log(`reads while the assistant worked: ${made.length}`);
  expect(made.filter((path) => NOT_FROM_A_RUN.test(path))).toEqual([]);
});

// ---- no tab goes on showing what a press just changed (S-1947) -------------------------------------------------------
// The auditor's own steps: a press, then every open tab says what a tab opened afterwards says. A tab reads again only the
// screens its table of kinds and screens names (`web/src/lib/live-table.json`), so a hole in it shows here as an old word.

/** The words of the screen a tab shows. */
const words = (page: Page): Promise<string> => page.locator("#main").evaluate((main) => (main as HTMLElement).innerText.replace(/\s+/g, " ").trim());

/** What a tab opened now says at this address. */
async function freshWords(page: Page, hash: string): Promise<string> {
  const fresh = await page.context().newPage();
  await openScreen(fresh, hash);
  const said = await words(fresh);
  await fresh.close();
  return said;
}

/** Another tab of the same browser, open at this address and left alone. */
async function tabAt(page: Page, hash: string): Promise<Page> {
  const tab = await page.context().newPage();
  await openScreen(tab, hash);
  return tab;
}

async function saysWhatAFreshTabSays(tab: Page, hash: string, about: string): Promise<void> {
  await tab.waitForTimeout(LATE_READS_MS); // the news, and the reads it starts, are over
  await expect.poll(() => words(tab), { message: about, timeout: 15_000 }).toBe(await freshWords(tab, hash));
}

/** Waits until the assistant has nothing in hand and the page has read nothing for a while, so what is read after a press is what the
 * press changed. */
async function quiet(page: Page): Promise<void> {
  await nothingInHand(page);
  const made = readsOf(page);
  let last = { count: made.length, at: Date.now() };
  const still = () => {
    if (made.length !== last.count) last = { count: made.length, at: Date.now() };
    return Date.now() - last.at;
  };
  await expect.poll(still, { timeout: 60_000, intervals: [250] }).toBeGreaterThan(LATE_READS_MS);
}

interface OpenItems {
  actions: { id: string; text: string; version: number; owners: { person: string; name: string }[] }[];
  questions: { id: string; state: string }[];
}
const openItems = async (page: Page): Promise<OpenItems> => (await (await page.request.get("api/open-items", { headers: ASIDE })).json()) as OpenItems;

test("Mark done on a to-do's own page shows it done there, and lowers the counts in tabs left open on People, Projects and To-dos", async ({ page }) => {
  test.setTimeout(180_000);
  const screens = ["records/people", "records/projects", "work/open"];
  const made = await page.request.post("api/todos", { data: { text: "Fold the paper samples", owners: [(await openItems(page)).actions[0].owners[0].person] } });
  expect(made.ok()).toBe(true);
  const { action } = (await made.json()) as { action: string };
  const own = `records/action/${action}`;
  await openScreen(page, own);
  const beside: Page[] = [];
  for (const screen of screens) beside.push(await tabAt(page, screen));
  // The assistant reads each week once, by itself, at a quiet moment: asked for here, so it isn't counted with the press.
  await nothingInHand(page); // it may be reading it just now, and a second reading is refused while it is
  expect((await page.request.post("api/week-ahead/read")).ok()).toBe(true);
  await quiet(page);
  const reads = readsOf(page);
  const besides = beside.map(readsOf);
  await page.bringToFront();
  await page.getByRole("button", { name: "Mark done", exact: true }).first().click();
  await expect(page.locator("#main")).toContainText("Done by", { timeout: 15_000 });
  await expect(page.locator("#main").getByRole("button", { name: "Mark done", exact: true })).toHaveCount(0);
  await saysWhatAFreshTabSays(page, own, "the to-do's own page, where Mark done was pressed");
  console.log(`reads after Mark done on a to-do's own page: ${reads.length}\n  ${reads.join("\n  ")}`);
  console.log(`reads in the tabs left open:\n  ${screens.map((screen, at) => `${screen} ${besides[at].length}: ${besides[at].join(" ")}`).join("\n  ")}`);
  for (const made of [reads, ...besides]) expect(made.length).toBeLessThanOrEqual(MOST_READS_OF_A_PRESS);
  for (const [at, screen] of screens.entries()) await saysWhatAFreshTabSays(beside[at], screen, `the tab left open on ${screen}`);
});

test("A new name for a person who owns a to-do shows in a tab left open on To-dos", async ({ page }) => {
  test.setTimeout(120_000);
  await openScreen(page, "work/open");
  await page.waitForTimeout(LATE_READS_MS);
  const owner = (await openItems(page)).actions[0].owners[0].person;
  await quiet(page);
  const reads = readsOf(page);
  const renamed = await page.request.post(`api/people/${owner}`, { data: { full_name: "Wilhelmina Oxley" } });
  expect(renamed.ok(), await renamed.text()).toBe(true);
  await saysWhatAFreshTabSays(page, "work/open", "To-dos after its owner was renamed");
  console.log(`reads of To-dos after a new name: ${reads.length}\n  ${reads.join("\n  ")}`);
  // A name is on more screens than a to-do is, so more is read than after Mark done, but nothing twice.
  expect(reads.length).toBe(new Set(reads).size);
  await expect(page.locator("#main")).toContainText("Wilhelmina Oxley");
});

test("A question answered elsewhere leaves the tab left open on To-dos once the assistant has filed the answer", async ({ page }) => {
  test.setTimeout(120_000);
  await openScreen(page, "work/open");
  await page.waitForTimeout(LATE_READS_MS);
  const before = (await openItems(page)).questions.length;
  const question = (await openItems(page)).questions.find((one) => one.state === "yours")!.id;
  const reads = readsOf(page);
  const answered = await page.request.post(`api/questions/${question}/answer`, { data: { text: "Matte, as agreed with the printer." } });
  expect(answered.ok(), await answered.text()).toBe(true);
  await expect.poll(async () => (await openItems(page)).questions.length, { timeout: 40_000 }).toBeLessThan(before);
  await saysWhatAFreshTabSays(page, "work/open", "To-dos after the answer was filed");
  console.log(`reads of To-dos while an answer was given and filed: ${reads.length}`);
});

// ---- every tab opens like the first (S-1950) -------------------------------------------------------------------------
// A browser keeps six connections to one address, and each tab held one for its live news: the sixth tab never loaded. The
// tabs share one now, so all of them load, and each hears of a press.
test("Eight tabs of the app in one browser each load, and hear of a press in the first, also once the tab that listens has closed", async ({ page }) => {
  test.setTimeout(180_000);
  const screens = ["work/open", "records/people", "records/projects", "work/handled", "schedule", "work/followups", "work/open"];
  await openScreen(page, "today");
  const tabs: Page[] = [];
  for (const screen of screens) tabs.push(await tabAt(page, screen)); // each is given the ordinary time to load
  const last = tabs.at(-1)!;
  const owner = (await openItems(last)).actions[0].owners[0].person;
  const add = async (text: string) => expect((await last.request.post("api/todos", { data: { text, owners: [owner] } })).ok()).toBe(true);
  await add("Count the eighth tab");
  await expect(last.locator("#main")).toContainText("Count the eighth tab", { timeout: 20_000 });
  // The first tab opened is the one that holds the connection; another takes it up when it goes, and nothing is missed.
  await page.close();
  await add("Listen after the first is gone");
  await expect(last.locator("#main")).toContainText("Listen after the first is gone", { timeout: 20_000 });
  await expect(tabs[0].locator("#main")).toContainText("Listen after the first is gone", { timeout: 20_000 });
});
