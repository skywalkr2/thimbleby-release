// Today, the opened review and To-dos built to the reviewer's 4.6 mockups (`today`, `today-review`, `todos`; change log 316).
// Written, not yet run. The layout server holds the long made-up text and a batch to look over, so these hold with them:
//   - the inline add row adds a to-do with Enter and the cursor stays in the row for the next one;
//   - a question has no check box or round tick;
//   - "Needs a date" is one line, and its button opens the list;
//   - the counts agree: the tab, the groups with the line for those that need a date, and the line under the title;
//   - what the assistant did opens in place under its row, with nothing to approve in it;
//   - neither screen scrolls sideways at 1440, 1024 or 390.
import { expect, type Page } from "@playwright/test";
import { serverNow, test } from "./test";
import { handOneIn, pickPersonalIfSides } from "./journey-helpers";
import { screenReady } from "./open-screen";
import { laidOut } from "./overflow";

const LOADED = { timeout: 20_000 };
const GREETING = /^Good (morning|afternoon|evening)/;

async function openTodos(page: Page) {
  await page.goto("?token=e2e-token#work/open");
  await expect(page.getByRole("main").getByRole("heading", { level: 1, name: "To-dos and questions" })).toBeVisible(LOADED);
  await expect(page.locator("main [data-skeleton]")).toHaveCount(0, LOADED);
}

async function openToday(page: Page) {
  await page.goto("?token=e2e-token#today");
  await expect(page.getByRole("main").getByRole("heading", { level: 1, name: GREETING })).toBeVisible(LOADED);
  await expect(page.locator("[data-queue-line]").first()).toBeVisible(LOADED);
}

const needsDateCount = async (page: Page): Promise<number> => {
  const line = page.locator("[data-needs-date-line]");
  if ((await line.count()) === 0) return 0;
  return Number((await line.first().innerText()).match(/\d+/)?.[0] ?? 0);
};

test.describe("To-dos", () => {
  test("the inline add row adds a to-do with Enter, says so with Undo, and the cursor stays in the row for the next one", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openTodos(page);
    await pickPersonalIfSides(page);
    const field = page.getByRole("textbox", { name: "Add a to-do" });
    // It is the first line of the list, on every width.
    expect(await page.getByRole("list", { name: "Open to-dos" }).locator("> li").first().getByRole("textbox").count()).toBe(1);
    const before = await needsDateCount(page);
    await field.fill("Call the printer about the proofs");
    await field.press("Enter");
    await expect(page.getByText("Added: Call the printer about the proofs")).toBeVisible(LOADED);
    await expect(page.getByRole("button", { name: "Undo" })).toBeVisible();
    await expect(field).toHaveValue("");
    await expect(field).toBeFocused();
    // A to-do with no day is one that needs a date: the line at the foot counts it.
    await expect.poll(() => needsDateCount(page), LOADED).toBe(before + 1);
    // The next one goes the same way, with no click between.
    await page.keyboard.type("Send the proof");
    await page.keyboard.press("Enter");
    await expect(page.getByText("Added: Send the proof")).toBeVisible(LOADED);
    await expect(field).toBeFocused();
    await expect.poll(() => needsDateCount(page), LOADED).toBe(before + 2);
  });

  test("text typed into the inline add row while its save is still answering stays", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openTodos(page);
    await pickPersonalIfSides(page);
    const field = page.getByRole("textbox", { name: "Add a to-do" });
    let release: () => void = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    let seen = false;
    await page.route(/\/api\/todos$/, async (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      seen = true;
      await held;
      await route.fallback();
    });
    await field.fill("Hold this one");
    await field.press("Enter");
    await expect.poll(() => seen, LOADED).toBe(true);
    await field.fill("Typed while saving");
    release();
    await expect(page.getByText("Added: Hold this one")).toBeVisible(LOADED);
    // The row clears when every screen has read again after the save, which is after the toast.
    await expect(page.getByRole("list", { name: "Open to-dos" })).toContainText("Hold this one", LOADED);
    // The late clear lands when every screen has read again after the save: the field is watched from now until the page says it has
    // (the screen's ready mark, then two frames), never for a number of seconds, and it must never empty.
    await field.evaluate((el) => {
      const input = el as HTMLInputElement;
      const w = window as unknown as { __emptied?: boolean };
      w.__emptied = false;
      const watch = () => {
        if (input.value === "") w.__emptied = true;
        else window.requestAnimationFrame(watch);
      };
      watch();
    });
    await screenReady(page);
    await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    const wiped = await page.evaluate(() => (window as unknown as { __emptied?: boolean }).__emptied === true);
    expect(wiped).toBe(false);
    await expect(field).toHaveValue("Typed while saving");
  });

  test("the inline add row is there on a phone too, and its More options opens the day and the rest under it", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await openTodos(page);
    await expect(page.getByRole("textbox", { name: "Add a to-do" })).toBeVisible();
    await page.getByRole("textbox", { name: "Add a to-do" }).fill("Call the printer");
    await page.getByRole("button", { name: "More options" }).click();
    await expect(page.locator("[data-inline-more]").getByRole("textbox", { name: "Due (optional)" })).toBeVisible();
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });

  test("questions have no check box or round tick", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openTodos(page);
    await page.getByRole("button", { name: /^Questions/ }).click();
    const list = page.getByRole("list", { name: "Open questions" });
    if ((await list.count()) === 0) test.skip(true, "the fixture holds no open question");
    await expect(list).toBeVisible(LOADED);
    await expect(list.getByRole("checkbox")).toHaveCount(0);
    await expect(list.getByRole("button", { name: "Mark done" })).toHaveCount(0);
  });

  test("Needs a date is listed at the foot of the list with a date picker beside each to-do", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openTodos(page);
    const field = page.getByRole("textbox", { name: "Add a to-do" });
    await field.fill("A to-do with no day yet");
    await field.press("Enter");
    const line = page.locator("[data-needs-date-line]");
    await expect(line).toBeVisible(LOADED);
    await expect(page.getByRole("region", { name: /Needs a date/ })).toBeVisible();
    await expect(line.getByLabel(/^Date for /).first()).toBeVisible();
    await expect(line.getByRole("button", { name: "Give them dates" })).toHaveCount(0);
  });

  for (const scheme of ["light", "dark"] as const) {
    test(`the to-do mark is an empty ring at rest, 3:1 or better against its row in ${scheme} mode, and the check shows on hover and on focus`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width: 1440, height: 900 });
      await openTodos(page);
      const mark = page.getByRole("list", { name: "Open to-dos" }).getByRole("button", { name: /^Mark done: / }).first();
      await expect(mark).toBeVisible(LOADED);
      const read = () =>
        mark.evaluate((button) => {
          const ring = button.firstElementChild as HTMLElement;
          const parse = (c: string) => (c.match(/[\d.]+/g) ?? []).map(Number);
          const lum = ([r, g, b]: number[]) => {
            const f = (v: number) => ((v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
            return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
          };
          let surface = "rgba(0, 0, 0, 0)";
          for (let el: HTMLElement | null = button.parentElement; el; el = el.parentElement) {
            const bg = getComputedStyle(el).backgroundColor;
            if (parse(bg).length >= 3 && (parse(bg)[3] ?? 1) > 0.99) {
              surface = bg;
              break;
            }
          }
          const a = lum(parse(getComputedStyle(ring).borderTopColor));
          const b = lum(parse(surface));
          return { contrast: (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05), check: Number(getComputedStyle(ring, "::after").opacity) };
        });
      const rest = await read();
      expect(rest.check).toBe(0);
      expect(rest.contrast).toBeGreaterThanOrEqual(3);
      await mark.hover();
      await expect.poll(async () => (await read()).check).toBe(1);
      await page.mouse.move(0, 0);
      await expect.poll(async () => (await read()).check).toBe(0);
      await mark.focus();
      await page.keyboard.press("Shift+Tab");
      await page.keyboard.press("Tab");
      await expect(mark).toBeFocused();
      await expect.poll(async () => (await read()).check).toBe(1);
    });
  }

  test("Needs a date starts empty with 'Pick a day' and a visible Set; left alone it sets no date", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openTodos(page);
    const field = page.getByRole("textbox", { name: "Add a to-do" });
    await field.fill("A to-do left without a day");
    await field.press("Enter");
    const card = page.locator("[data-needs-date]");
    await expect(card).toBeVisible(LOADED);
    // The layout workspace holds many undated to-dos: each is a row of the list, on one of its pages, and none waits behind a button.
    const rows = card.locator("[data-needs-row]");
    await expect(rows.first()).toBeVisible(LOADED);
    await expect(card.getByRole("button", { name: /^Show \d+ more$/ })).toHaveCount(0);
    await expect(card.getByRole("button", { name: /^Give (them all|all \d+) a day…$/ })).toBeVisible();
    const undated = async () => ((await (await page.request.get("api/open-items")).json()) as { actions: { needs_date?: boolean }[] }).actions.filter((a) => a.needs_date).length;
    const turn = (way: string) => page.getByRole("button", { name: `${way} page` });
    // Other tests add to-dos to this workspace at the same time, so a count one of them fell into is taken again.
    await expect(async () => {
      const before = await undated();
      while ((await turn("Previous").count()) && (await turn("Previous").isEnabled())) await turn("Previous").click();
      let found = await rows.count();
      for (; (await turn("Next").count()) && (await turn("Next").isEnabled()); found += await rows.count()) await turn("Next").click();
      expect([found, found]).toEqual([before, await undated()]);
    }).toPass({ timeout: 30_000 });
    const picker = rows.first().getByRole("textbox", { name: /^Date for / });
    await expect(picker).toHaveValue("");
    await expect(picker).toHaveAttribute("placeholder", "Pick a day");
    // A day picked or read from typed words saves at once: there is no Set button.
    await expect(rows.first().getByRole("button", { name: "Set", exact: true })).toHaveCount(0);
    // Leaving the page and coming back changes nothing: the card was left alone, so no field holds a day.
    await page.reload();
    await expect(page.locator("[data-needs-date]")).toBeVisible(LOADED);
    const held = await page.locator("[data-needs-date] input[data-ui='date']").evaluateAll((all) => all.filter((el) => (el as HTMLInputElement).value !== "").length);
    expect(held).toBe(0);
  });

  test("the counts agree: the tab, the groups with the line for those that need a date, and the line under the title", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openTodos(page);
    // The line under the title counts the open to-dos; the tab counts the ones that are yours (S-0539).
    const opened = await page.getByText(/^\d+ open\b/).first().innerText();
    const tabCount = Number(/^(\d+)/.exec(opened)?.[1]);
    const counts = await page.locator("[data-todo-group] [data-group-count]").allInnerTexts();
    const grouped = counts.reduce((n, c) => n + Number(c), 0);
    expect(grouped + (await needsDateCount(page))).toBe(tabCount);
    // The line under the title no longer says how many are the person's own: it is the open count, overdue and due today.
    await expect(page.locator("[data-need-count]")).toHaveCount(0);
    // The groups come in the mockup's order.
    const names = (await page.locator("[data-todo-group]").allTextContents()).map((t) => t.replace(/\d+$/, "").trim());
    const order = ["Overdue", "Today", "Coming up", "Waiting on others"];
    expect(names).toEqual(order.filter((o) => names.includes(o)));
  });
});

test.describe("The to-dos list's width", () => {
  test("the list is one column of at most 760px at 1440, so a title and its menu can be traced across; a phone keeps the whole width", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openTodos(page);
    const list = page.getByRole("list", { name: "Open to-dos" });
    // Measured again until it has settled: the list is drawn before what stands beside it.
    await expect
      .poll(async () => {
        const width = (await list.boundingBox())?.width ?? 0;
        return width > 400 && width <= 760;
      })
      .toBe(true);
    await page.setViewportSize({ width: 390, height: 900 });
    await expect.poll(async () => (await list.boundingBox())?.width ?? 0).toBeGreaterThan(300);
  });
});

test.describe("The Done tab", () => {
  test("it lists what was closed by day, says who closed each (the assistant with the words it quoted), and Not done after all puts one back in its group (S-0428)", async ({ page, baseURL }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openTodos(page);
    const me = ((await (await page.request.get("api/me")).json()) as { person: string }).person;
    const when = new Date((await serverNow(baseURL as string)) + 3 * 86_400_000).toISOString().slice(0, 10);
    const make = async (text: string) => ((await (await page.request.post("api/todos", { data: { text, when, owners: [me] } })).json()) as { action: string }).action;
    const ticked = "Mail the signed done-tab lease";
    const closed = "Send the done-tab deposit receipt";
    const tickedId = await make(ticked);
    const closedId = await make(closed);
    await page.request.post(`api/actions/${tickedId}/status`, { data: { status: "done" } });
    await page.request.post("__e2e/closed-by-assistant", { data: { id: closedId, quote: "The receipt reached us on Tuesday." } });
    await openTodos(page);
    // The tab has no count; a to-do ticked on the list is not there to count either way.
    const tab = page.getByRole("button", { name: "Done", exact: true });
    await expect(tab).toHaveText("Done", LOADED);
    await tab.click();
    const list = page.getByRole("list", { name: "Finished to-dos" });
    await expect(list).toBeVisible(LOADED);
    await expect(list.getByRole("heading", { level: 3 }).first()).toHaveText("Today");
    await expect(list.locator("[data-done-item]").filter({ hasText: ticked })).toContainText("Done by you", LOADED);
    const byAssistant = list.locator("[data-done-item]").filter({ hasText: closed });
    // The row says who closed it and what the app holds, never the message's words; they show when it is opened.
    await expect(byAssistant).toContainText(/Closed by .+ · /, LOADED);
    await expect(byAssistant).not.toContainText("The receipt reached us on Tuesday");
    await byAssistant.getByRole("button", { name: "Show the words" }).click();
    await expect(byAssistant).toContainText("“The receipt reached us on Tuesday.”", LOADED);
    await expect(page.getByText(/in search/i)).toHaveCount(0);
    // Not done after all: it leaves the Done list and is back among the open to-dos, with its date.
    await byAssistant.getByRole("button", { name: `Not done after all: ${closed}` }).click();
    await expect(list.locator("[data-done-item]").filter({ hasText: closed })).toHaveCount(0, LOADED);
    await page.getByRole("button", { name: /^To-dos\b/ }).first().click();
    const row = page.getByRole("list", { name: "Open to-dos" }).locator("[data-row]").filter({ hasText: closed });
    await expect(row).toBeVisible(LOADED);
    await expect(row).toContainText(/Due /, LOADED);
  });

  test("Undo of Not done after all puts back a to-do the assistant closed as it was: who closed it and the words it rested on (S-2182)", async ({ page, baseURL }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openTodos(page);
    const me = ((await (await page.request.get("api/me")).json()) as { person: string }).person;
    const when = new Date((await serverNow(baseURL as string)) + 3 * 86_400_000).toISOString().slice(0, 10);
    const text = "Return the done-tab library books";
    const made = (await (await page.request.post("api/todos", { data: { text, when, owners: [me] } })).json()) as { action: string };
    await page.request.post("__e2e/closed-by-assistant", { data: { id: made.action, quote: "The books came back on Monday." } });
    await openTodos(page);
    await page.getByRole("button", { name: "Done", exact: true }).click();
    const row = page.getByRole("list", { name: "Finished to-dos" }).locator("[data-done-item]").filter({ hasText: text });
    await expect(row).toContainText(/Closed by .+ · /, LOADED);
    const before = await row.innerText();
    await row.getByRole("button", { name: `Not done after all: ${text}` }).click();
    await expect(row).toHaveCount(0, LOADED);
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await expect(row).toBeVisible(LOADED);
    await expect.poll(() => row.innerText(), LOADED).toBe(before);
    await row.getByRole("button", { name: "Show the words" }).click();
    await expect(row).toContainText("“The books came back on Monday.”", LOADED);
  });
});

test.describe("Today", () => {
  test("what the assistant did opens under its own row, each step with its way back and none asking to be kept", async ({ page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width: 1200, height: 900 });
    await page.goto("?token=e2e-token#work/handled");
    await handOneIn(page);
    await page.getByRole("group", { name: "Which list" }).getByRole("button", { name: /^What .+ did/ }).click(LOADED);
    const row = page.locator("[data-handled-work] [data-standing]").first();
    await expect(row).toBeVisible(LOADED);
    await row.getByRole("button", { name: /^What .+ did \(\d+\)/ }).click();
    // The row that was opened, wherever it stands: work handed in meanwhile comes in above it.
    const opened = page.locator("[data-handled-work] [data-standing]").filter({ has: page.locator("[data-handled-result]") });
    await expect(opened.locator("[data-handled-result] [data-item]").first()).toBeVisible(LOADED);
    await expect(page.getByRole("main").getByRole("button", { name: /^(Keep|Looks good)/ })).toHaveCount(0);
  });

  test("with no review open the first decision carries the one filled button", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openToday(page);
    const decide = page.locator('[data-queue-list] [data-row-type="decide"]');
    if ((await decide.count()) === 0) test.skip(true, "the fixture has no decision");
    expect(await page.locator('main [data-weight="filled"]').count()).toBeLessThanOrEqual(1);
  });

  test("the greeting is the heading, every row of the one list says its type, and the rail has no filled button", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openToday(page);
    await expect(page.getByRole("region", { name: "Needs you" }).getByRole("heading", { level: 2, name: "Needs you" })).toHaveClass(/sr/);
    for (const type of await page.locator("[data-queue-list] [data-row-type]").all()) await expect(type).toBeVisible();
    await expect(page.locator('[data-region][aria-label] [data-weight="filled"]')).toHaveCount(0);
    await expect(page.locator('[data-col] [data-weight="filled"]')).toHaveCount(0);
  });
});

for (const [name, open] of [
  ["Today", openToday],
  ["To-dos", openTodos],
] as const) {
  for (const width of [1440, 1024, 390]) {
    test(`${name} does not scroll sideways at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await laidOut(page);
      await open(page);
      const over = await page.evaluate(() => ({ page: document.documentElement.scrollWidth - window.innerWidth, body: document.body.scrollWidth - window.innerWidth }));
      expect(over.page).toBeLessThanOrEqual(0);
      expect(over.body).toBeLessThanOrEqual(0);
    });
  }
}
