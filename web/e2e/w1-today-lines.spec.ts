// Today's lines and choices the owner found on their install (S-0568, S-0576, S-0579, S-0574), in a browser at a laptop and a
// phone width: What changed with set-aside mail, the side question's
// ticks, and the note box. The lists are answered here (the layout server holds none of these states), so the checks are of
// the screens. It runs with the layout project's server.
import { expect, type Page } from "@playwright/test";
import { openScreen, screenReady } from "./open-screen";
import { test } from "./test";

const LOADED = { timeout: 20_000 };
const WIDTHS = [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
];

const line = (over: Record<string, unknown>) => ({ key: "x", group: "decide", kind: "decision", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over });

const entry = (n: number, act: string) => ({
  ref: `r${n}`,
  act,
  title: act === "set_aside" ? `Sale ${n}` : "Send the floor plan",
  when: "2026-11-17T09:00:00Z",
  because: act === "set_aside" ? "sorting" : "said",
  seen: false,
  undo: null,
  quote: act === "set_aside" ? null : "it went out",
  said_by: null,
  said_by_name: "Ana Cole",
  by_you: false,
  reason: act === "set_aside" ? "it is bulk mail" : null,
  record: null,
  snapshot: act === "set_aside" ? `SNAP-${n}` : null,
  version: 1,
});

async function check2(page: Page, size: { width: number; height: number }) {
    await page.setViewportSize(size);
    await page.route(/\/api\/since-yesterday$/, (route) =>
      route.fulfill({
        json: {
          as_of: "2026-11-17T16:00:00Z",
          since: "2026-11-16T00:00:00Z",
          unseen: 25,
          entries: [entry(0, "closed"), ...Array.from({ length: 24 }, (_, n) => entry(n + 1, "set_aside"))],
          rows_shown: 25,
        },
      }),
    );
    await openScreen(page, "work/since");
    await expect(page.getByRole("heading", { level: 2, name: "Since yesterday" })).toBeVisible(LOADED);
    const list = page.getByRole("group", { name: "What changed since yesterday" });
    await expect(list.getByRole("listitem")).toHaveCount(1);
    const summary = page.locator("[data-since-set-aside]");
    await expect(summary).toContainText("24 messages set aside since yesterday");
    await expect(page.locator("[data-since-count]")).toContainText("1 change");
    await summary.getByRole("link", { name: "See what was taken care of" }).click();
    await expect(page).toHaveURL(/#work\/handled/);
}

test("What changed since yesterday: one change and 24 set-aside messages are one row and one summary row that opens Handled for you, at 1440px", async ({ page }) => {
  await check2(page, WIDTHS[0]);
});

test("What changed since yesterday: one change and 24 set-aside messages are one row and one summary row that opens Handled for you, at 390px", async ({ page }) => {
  await check2(page, WIDTHS[1]);
});

const five = ["Printer prefers PDF/X files.", "Send the proof to the printer", "Which week suits the printer?", "Ask about the paper weight", "The printer closes at five"].map((text, n) => ({
  kind: n === 1 || n === 3 ? "action" : n === 2 ? "question" : "note",
  id: `ITEM-${n}`,
  version: 1,
  text,
}));

async function serveSideQuestion(page: Page, moves: unknown[]) {
  await page.route("**/api/today/queue", (route) =>
    route.fulfill({ json: [line({ key: "unfiled", group: "review", kind: "unfiled", state: "which_side", subject: "Orchard Press", count: 5 })] }),
  );
  await page.route("**/api/unfiled", (route) => route.fulfill({ json: { count: 5, items: five } }));
  await page.route("**/api/filing/questions", (route) =>
    route.fulfill({ json: { questions: moves.length > 0 ? [] : [{ side: "PRJ-first", name: "Orchard Press", sides: [{ side: "PRJ-first", name: "Orchard Press" }], items: five }] } }),
  );
  await page.route("**/api/filing/move", (route) => {
    moves.push(route.request().postDataJSON());
    return route.fulfill({ json: { changeset: "CS-9", count: 3, kept: 2, rule: null } });
  });
  await page.route("**/api/changesets/CS-9/undo", (route) => {
    moves.push("undo");
    return route.fulfill({ json: { restored: [0, 1, 2], skipped: [] } });
  });
}

async function check3(page: Page, size: { width: number; height: number }) {
    await page.setViewportSize(size);
    const moves: unknown[] = [];
    await serveSideQuestion(page, moves);
    await openScreen(page);
    const asked = "These 5 items might be Orchard Press's. Move them there?";
    await page.getByRole("group", { name: asked }).getByRole("button", { name: "Look" }).click();
    const question = page.locator("[data-filing-question]");
    await expect(question).toBeVisible(LOADED);
    await expect(question.getByRole("checkbox")).toHaveCount(5);
    for (const box of await question.getByRole("checkbox").all()) await expect(box).toBeChecked();
    await question.getByRole("checkbox", { name: "Ask about the paper weight" }).uncheck();
    await question.getByRole("checkbox", { name: "The printer closes at five" }).uncheck();
    // It says what Move changes before it is pressed.
    await expect(question).toContainText("These 3 items will be visible with Orchard Press's work. The other 2 stay under Personal.");
    await question.getByRole("button", { name: "Move 3" }).click();
    await expect.poll(() => moves.length, LOADED).toBe(1);
    const body = moves[0] as { side: string; items: Array<{ id: string }>; keep: Array<{ id: string }> };
    expect(body.items.map((i) => i.id)).toEqual(["ITEM-0", "ITEM-1", "ITEM-2"]);
    expect(body.keep.map((i) => i.id)).toEqual(["ITEM-3", "ITEM-4"]);
    await expect(page.getByText(/Moved 3 items to Orchard Press\..*2 items stay under Personal\./)).toBeVisible(LOADED);
    await page.getByRole("button", { name: "Undo" }).click();
    await expect.poll(() => moves.filter((m) => m === "undo").length, LOADED).toBe(1);
    // Not wider than the window.
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
}

test("the side question: unticking two of five moves three and keeps two, and one Undo covers the step, at 1440px", async ({ page }) => {
  await check3(page, WIDTHS[0]);
});

test("the side question: unticking two of five moves three and keeps two, and one Undo covers the step, at 390px", async ({ page }) => {
  await check3(page, WIDTHS[1]);
});

async function openFirstPerson(page: Page) {
  await openScreen(page);
  const people = (await (await page.request.get("api/people")).json()) as Array<{ id: string }>;
  await page.evaluate((id) => {
    window.location.hash = `records/person/${id}`;
  }, people[0].id);
  await screenReady(page);
}

// The Mac app's web view cannot size a box by its content (S-0574), so the page sizes the note box itself. Here the CSS
// feature is read back as off (the box no longer asks for it), so what is measured is what that web view gets.
async function check4(page: Page, size: { width: number; height: number }) {
    await page.setViewportSize(size);
    await openFirstPerson(page);
    const box = page.locator("[data-composer] textarea");
    await expect(box).toBeVisible(LOADED);
    const measure = () =>
      box.evaluate((el) => {
        const t = el as HTMLTextAreaElement;
        const typed = t.value;
        t.value = t.placeholder;
        const example = t.scrollHeight;
        t.value = typed;
        return {
          sizing: getComputedStyle(t).getPropertyValue("field-sizing") || "fixed",
          client: t.clientHeight,
          scroll: t.scrollHeight,
          example,
          bar: t.offsetWidth - t.clientWidth,
          overflowY: getComputedStyle(t).overflowY,
        };
      });
    const empty = await measure();
    expect(empty.sizing).not.toBe("content");
    expect(empty.client).toBeGreaterThanOrEqual(empty.example);
    expect(empty.bar).toBe(0);
    expect(empty.overflowY).toBe("hidden");
    await box.click();
    await box.fill("one\ntwo\nthree");
    const typed = await measure();
    expect(typed.client).toBeGreaterThan(empty.client - 1);
    expect(typed.scroll).toBeLessThanOrEqual(typed.client);
    await box.fill(Array.from({ length: 30 }, (_, n) => `line ${n}`).join("\n"));
    const long = await measure();
    expect(long.overflowY).toBe("auto");
    expect(long.client).toBeLessThanOrEqual(161);
}

test("the note box opens tall enough for its example with no scroll bar and grows as you type, at 1440px", async ({ page }) => {
  await check4(page, WIDTHS[0]);
});

test("the note box opens tall enough for its example with no scroll bar and grows as you type, at 390px", async ({ page }) => {
  await check4(page, WIDTHS[1]);
});

// A new version of the app (S-0152, the check): one row with what changed and its three choices, never wider than the window.
const RELEASE_PAGE = "https" + "://releases.example.com/tag/v0.2.0";

async function check5(page: Page, size: { width: number; height: number }) {
  await page.setViewportSize(size);
  let offered = true;
  let later = 0;
  await page.route("**/api/today/queue", (route) =>
    route.fulfill({
      json: offered
        ? [
            line({
              key: "update:0.2.0",
              kind: "update",
              subject: "0.2.0",
              at: "2026-11-16T10:00:00Z",
              names: ["Faster start", "Fewer prompts", "A calmer Today", "Mail reads sooner", "Fixes for the menu"],
              text: RELEASE_PAGE,
            }),
          ]
        : [],
    }),
  );
  await page.route("**/api/update/0.2.0/later", (route) => {
    later += 1;
    offered = false;
    return route.fulfill({ json: { ok: "0.2.0" } });
  });
  await openScreen(page);
  const row = page.getByRole("region", { name: "New version" });
  await expect(row).toBeVisible(LOADED);
  await expect(row).toContainText("Thimbleby 0.2.0 is ready");
  await expect(row).toContainText("Fixes for the menu");
  await expect(row.getByRole("button", { name: /^Update Thimbleby to 0.2.0 and restart/ })).toBeVisible();
  const link = row.getByRole("link", { name: /Everything that changed in 0.2.0/ });
  await expect(link).toHaveAttribute("href", RELEASE_PAGE);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  await row.getByRole("button", { name: /^Put off 0.2.0/ }).click();
  await expect(row).toHaveCount(0, LOADED);
  expect(later).toBe(1);
}

test("a new version is one row with what changed, Update and restart, Later and Everything that changed, at 1440px", async ({ page }) => {
  await check5(page, WIDTHS[0]);
});

test("a new version is one row with what changed, Update and restart, Later and Everything that changed, at 390px", async ({ page }) => {
  await check5(page, WIDTHS[1]);
});

/** The person's own path: the line on Today, its button, and a day set there. */
async function giveDates(page: Page, size: { width: number; height: number }, attempt: string) {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "work/open");
  const titles = ["Ask for the hall key", "Book the van", "Count the chairs"].map((text) => `${text} (${size.width}, try ${attempt})`);
  const field = page.getByRole("textbox", { name: "Add a to-do" });
  for (const title of titles) {
    await field.fill(title);
    await field.press("Enter");
    await expect(field).toHaveValue("", LOADED);
  }
  const stored = async () => ((await (await page.request.get("api/open-items")).json()) as { actions: Array<{ id: string; text: string; due: string | null }> }).actions.filter((a) => titles.includes(a.text));
  await expect.poll(async () => (await stored()).length, LOADED).toBe(3);
  const ids = (await stored()).map((a) => a.id);
  await page.route("**/api/today/queue", (route) => route.fulfill({ json: [line({ key: "needs_date", group: "decide", kind: "needs_date", count: 3, actions: ids })] }));
  await page.setViewportSize(size);
  await openScreen(page);
  const row = page.locator("[data-queue-line='needs_date']");
  await row.getByRole("button", { name: "Give them dates", exact: true }).click();
  // The boxes stand on Today itself, in the window, and the page is still Today.
  const boxes = page.getByRole("textbox", { name: /^Date for / });
  await expect(boxes).toHaveCount(3, LOADED);
  await expect(boxes.first()).toBeInViewport();
  expect(page.url()).not.toContain("work/open");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/dates-${size.width}.png` });
  await page.getByRole("textbox", { name: `Date for ${titles[1]}` }).fill("2027-03-04");
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await stored()).find((a) => a.text === titles[1])?.due, LOADED).toBe("2027-03-04");
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/dates-after-${size.width}.png` });
}

test("the to-dos with no date open with their date boxes under the line on Today, and a day set there is saved, at 1440px (S-3182)", async ({ page }, info) => {
  await giveDates(page, WIDTHS[0], `${info.retry + 1}.${info.repeatEachIndex + 1}`);
});

test("the to-dos with no date open with their date boxes under the line on Today, and a day set there is saved, at 390px (S-3182)", async ({ page }, info) => {
  await giveDates(page, WIDTHS[1], `${info.retry + 1}.${info.repeatEachIndex + 1}`);
});
