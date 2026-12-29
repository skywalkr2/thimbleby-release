// Tables beside the detail pane (design 7.13, 7.14; finding 3.3, check C49): with the pane open at 1440px no header or cell
// breaks inside a word, rows carry no filled button, and the priority columns stay.
import { expect, type Page } from "@playwright/test";
import { serverNow, test } from "./test";
import { openScreen, screenReady } from "./open-screen";

async function open(page: Page, hash: string) {
  await openScreen(page);
  await page.evaluate((h) => {
    window.location.hash = h;
  }, hash);
  await screenReady(page);
  await expect(page.locator("main [data-skeleton]")).toHaveCount(0, { timeout: 15_000 });
}

/** Every word in the page's tables that a line break splits in two: a word whose own boxes are not all on one line. */
async function brokenWords(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const broken: string[] = [];
    for (const table of Array.from(document.querySelectorAll("main table"))) {
      const walker = document.createTreeWalker(table, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const text = node.textContent ?? "";
        for (const match of text.matchAll(/\S+/g)) {
          const range = document.createRange();
          range.setStart(node, match.index ?? 0);
          range.setEnd(node, (match.index ?? 0) + match[0].length);
          const tops = new Set(Array.from(range.getClientRects()).map((r) => Math.round(r.top / 4)));
          if (tops.size > 1) broken.push(match[0]);
        }
      }
    }
    return broken;
  });
}

for (const [name, hash] of [
  ["Projects", "records/projects"],
] as const) {
  test(`${name} with the pane open at 1440px: no header or cell breaks inside a word, and rows have no filled button`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page, hash);
    expect(await brokenWords(page)).toEqual([]);
    const table = page.getByRole("main").getByRole("table").first();
    // No row has a filled (primary) button: its menu and its own Preview are the only buttons, and a project whose status disagrees with its
    // data has Update status before them (S-0735), drawn as an outline.
    const rows = table.locator("tbody tr[data-row]");
    await expect(rows.first()).toBeVisible();
    for (const row of await rows.all()) {
      // Preview is the row's own labeled control for its pane.
      await expect(row.getByRole("button", { name: /^Preview / })).toHaveCount(1);
      const buttons = row.locator("button:not([data-preview])");
      const count = await buttons.count();
      expect(count === 1 || (count === 2 && /^Update status/.test((await buttons.first().getAttribute("aria-label")) ?? ""))).toBe(true);
    }
    await expect(table.locator("tbody button[data-weight='filled']")).toHaveCount(0);
    await expect(table.locator("tbody button[data-key='primary']")).toHaveCount(0);
    // A click on the first row opens the pane beside the table.
    await rows.first().locator("td").nth(1).click();
    const pane = page.getByRole("complementary").filter({ has: page.getByRole("link", { name: /^Open .*'s page$/ }) });
    await expect(pane).toBeVisible();
    expect(await brokenWords(page)).toEqual([]);
    // The table keeps its priority columns and is not wider than the space it has.
    const headings = (await table.locator("thead th").allInnerTexts()).map((h) => h.trim());
    expect(headings.length).toBeLessThanOrEqual(7);
    const box = (await table.boundingBox())!;
    const paneBox = (await pane.boundingBox())!;
    expect(box.x + box.width).toBeLessThanOrEqual(paneBox.x + 1);
    // No header takes more than one line.
    for (const th of await table.locator("thead th").all()) {
      const height = await th.evaluate((el) => el.getBoundingClientRect().height);
      expect(height).toBeLessThan(48);
    }
    // Nothing scrolls sideways.
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  });
}

test("at 1280px the pane overlays the Projects table instead of squeezing it", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await open(page, "records/projects");
  const table = page.getByRole("main").getByRole("table").first();
  const before = (await table.boundingBox())!.width;
  await table.locator("tbody tr[data-row]").first().locator("td").nth(1).click();
  await expect(page.locator("[data-split]")).toHaveAttribute("data-pane", /beside|overlay/);
  const after = (await table.boundingBox())!.width;
  if ((await page.locator("[data-split]").getAttribute("data-pane")) === "overlay") expect(after).toBeGreaterThanOrEqual(before - 1);
  expect(await brokenWords(page)).toEqual([]);
});

// Beside a pane in a middle window a row is as tall as its words: its two buttons stay on one line, and no value is cut (S-2811, S-2824).
test("People beside its pane at 1024px has rows as tall as their words, with the row's buttons on one line", async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 860 });
  await open(page, "records/people");
  const table = page.getByRole("main").getByRole("table").first();
  await table.locator("tbody tr[data-row]").nth(1).locator("td").nth(1).click();
  await expect(page.locator("[data-split]").first()).toHaveAttribute("data-pane", "beside");
  const rows = await table.locator("tbody tr[data-row]").evaluateAll((all) =>
    all.map((row) => {
      const cells = Array.from(row.querySelectorAll("td"));
      const range = document.createRange();
      const words = cells.slice(0, -1).map((cell) => (range.selectNodeContents(cell), range.getBoundingClientRect().height));
      const tops = Array.from(cells[cells.length - 1].querySelectorAll("button")).map((b) => b.getBoundingClientRect()).map((b) => Math.round(b.top + b.height / 2));
      return { name: cells[0].textContent, spare: Math.round(row.getBoundingClientRect().height - Math.max(...words)), lines: new Set(tops).size };
    }),
  );
  expect(rows.length).toBeGreaterThan(1);
  expect(rows.filter((r) => r.spare > 24 || r.lines > 1)).toEqual([]);
});

// S-1139: at 724x750 with the side menu open, a person's name is shown whole before any optional column takes room.
test("People at 724px wide shows every full name, none cut to an ellipsis", async ({ page }) => {
  await page.setViewportSize({ width: 724, height: 750 });
  await open(page, "records/people");
  // The menu is closed by default below 1280px, so it is opened as the person does and checked open before anything is measured.
  const menu = page.getByRole("navigation", { name: "Views" });
  await expect.poll(async () => (await menu.boundingBox())!.width).toBeLessThan(80);
  await menu.getByRole("button", { name: "Keep the side menu open" }).click();
  await expect(menu.getByRole("button", { name: "Hide the side menu" })).toBeVisible();
  await expect.poll(async () => (await menu.boundingBox())!.width).toBeGreaterThan(200);
  const names = page.getByRole("main").getByRole("table").first().locator("tbody tr[data-row] td:first-child a");
  const count = await names.count();
  expect(count).toBeGreaterThan(0);
  const cut: string[] = [];
  for (const link of await names.all()) {
    const m = await link.evaluate((el) => ({ text: el.textContent ?? "", scroll: el.scrollWidth, client: el.clientWidth }));
    if (m.scroll > m.client) cut.push(m.text);
  }
  expect(cut).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
});

/** A picture for a review of the change, only when a folder for them is named. */
async function shot(page: Page, name: string): Promise<void> {
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/${name}.png` });
}

// S-1895: beside a long name, a short date and a person's name are read whole: the name column gives way for them.
for (const [name, hash, api, headings, change] of [
  [
    "Projects",
    "records/projects",
    "**/api/projects",
    ["Target", "Last updated", "Group", "Owner"],
    (row: Record<string, unknown>, n: number) => ({ ...row, target: `2027-1${n % 3}-2${n % 10}`, group: n % 2 ? "Studio work" : "Home", owner_name: n % 2 ? "Morgan Sample" : "Dev Example" }),
  ],
  ["People", "records/people", "**/api/people", ["Last contact"], (row: Record<string, unknown>, n: number, now: number) => ({ ...row, last_contact: new Date(now - (n * 9 + 1) * 86_400_000).toISOString() })],
] as const) {
  test(`${name} at 1280px shows each date and short name whole, and the table is no wider than its room`, async ({ page, baseURL }) => {
    const now = await serverNow(baseURL!);
    await page.route(api, async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      const response = await route.fetch();
      const rows = (await response.json()) as Record<string, unknown>[];
      await route.fulfill({ response, json: rows.map((row, n) => change(row, n, now)) });
    });
    for (const width of [1280, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await open(page, hash);
      const table = page.getByRole("main").getByRole("table").first();
      await expect(table.locator("tbody tr[data-row]").first()).toBeVisible();
      const cells = await table.evaluate((el) =>
        Array.from(el.querySelectorAll<HTMLElement>("tbody td[data-label]")).map((td) => {
          const box = td.firstElementChild as HTMLElement | null;
          return { column: td.dataset.label ?? "", text: td.textContent ?? "", needs: box?.scrollWidth ?? 0, has: box?.clientWidth ?? 0 };
        }),
      );
      for (const heading of headings) {
        const column = cells.filter((c) => c.column === heading && c.text);
        console.log(`WHOLE ${name} ${width} ${heading}: ${column.slice(0, 4).map((c) => `${c.text} ${c.needs}/${c.has}`).join(", ")}`);
        expect(column.length, `${heading} has values`).toBeGreaterThan(0);
        expect(column.filter((c) => c.needs > c.has), `${heading} at ${width}px`).toEqual([]);
      }
      await shot(page, `table-${name}-${width}`);
      // No column is pushed out of the table's own frame, and nothing scrolls sideways.
      expect(await table.evaluate((el) => Math.round(el.getBoundingClientRect().right - el.parentElement!.getBoundingClientRect().right))).toBeLessThanOrEqual(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    }
  });
}

// A row's Preview and its menu never stand under each other, so a list of projects is as close together as its words (S-2939).
for (const width of [1280, 1440, 1000]) {
  test(`Projects at ${width}px has the row's two buttons on one line, and its table is no wider than its room`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await open(page, "records/projects");
    const table = page.getByRole("main").getByRole("table").first();
    const rows = await table.locator("tbody tr[data-row]").evaluateAll((all) =>
      all.map((row) => {
        const last = row.querySelector("td:last-child")!;
        const own = [last.querySelector("[data-preview]")!, ...Array.from(last.querySelectorAll("button")).slice(-1)].map((b) => b.getBoundingClientRect());
        return { name: row.querySelector("td")!.textContent, apart: Math.abs(own[0].top + own[0].height / 2 - own[1].top - own[1].height / 2) };
      }),
    );
    expect(rows.length).toBeGreaterThan(0);
    expect(rows.filter((r) => r.apart > 4)).toEqual([]);
    expect(await table.evaluate((t) => Math.round(t.getBoundingClientRect().width - t.parentElement!.getBoundingClientRect().width))).toBeLessThanOrEqual(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  });
}
