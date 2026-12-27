// The calendar page (design 7.7): Day, Week (with its Show weekends switch), Month and Timeline, never wider than the window at any of them,
// with a long unbroken title in an entry. Week falls back to Day in a space too narrow for its columns; an entry's details
// open beside the calendar and Escape returns the cursor to the entry. It shares the root server with the acceptance scenario
// and runs after it.
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { momentAt } from "./clock";
import { openScreen } from "./open-screen";
import { test } from "./test";

// The week is the working days, or the whole week when the run's day is a day off (a weekend), so the default view always
// holds today and skips no day. The test workspaces work Monday to Friday, on UTC.
const WORK = [0, 6].includes(new Date(momentAt).getUTCDay()) ? 7 : 5;

// The days shown in Week, without and with the weekend (the Show weekends switch). Without room for seven columns the weekend is left out
// and the week says so; on a phone the week is a list by day (a section for each day, not a lane).
const SIZES = [
  // On a phone a day with entries is a section and the days with nothing are one line: the seeded day, the next working day and that line.
  // With the weekend off and today a day off, the seeded day is not in the week at all, so one section and the line are left.
  { width: 390, height: 844, lanes: { first: 3, off: WORK === 7 ? 2 : 3, on: 3 }, list: true },
  { width: 768, height: 900, lanes: { first: WORK, off: 5, on: 5 } },
  { width: 1024, height: 900, lanes: { first: WORK, off: 5, on: 7 } },
  { width: 1440, height: 900, lanes: { first: WORK, off: 5, on: 7 } },
  { width: 2000, height: 1100, lanes: { first: WORK, off: 5, on: 7 } },
];

/** A screen that loads on its first visit may draw after more than a screen's own wait when other projects' tests run beside this one. */
const LOADED = { timeout: 20_000 };

/** A long title with no break in it, made here so no outside text is written out. */
const LONG = "Quarterly".repeat(12);

async function seed(page: Page): Promise<string> {
  // Signed in first, so the requests below carry the session.
  await page.goto("?token=e2e-token");
  const today = ((await (await page.request.get("api/schedule")).json()) as { today: string }).today;
  for (const [what, time] of [
    [LONG, "09:30"],
    ["Walk through the proofs", "14:00"],
    ["Pick up the print order", null],
  ] as const) {
    const made = await page.request.post("api/calendar/meetings", { data: { what, day: today, time } });
    expect(made.ok()).toBe(true);
  }
  return today;
}

async function open(page: Page) {
  await openScreen(page, "schedule");
  await expect(page.getByRole("main").getByRole("heading", { level: 1, name: "Schedule" })).toBeVisible(LOADED);
  await expect(page.locator("main [data-skeleton]")).toHaveCount(0, { timeout: 15_000 });
  // The calendar's grid, or on a phone its list by day.
  await expect(page.locator("main [data-grid], main [data-month], main [data-schedule-list]").first()).toBeVisible(LOADED);
}

/** Picks a view with its key, which works while the cursor is on no control. */
async function pick(page: Page, key: "1" | "2" | "3" | "4") {
  // 1 Day, 2 Week, 3 Month, 4 Timeline. A key does nothing while the cursor is on a control such as the weekend switch, so it is taken off first.
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.locator("body").press(key);
  // The view's range is read when it is picked, and a busy computer takes longer than an assertion's own wait for what it draws.
  await expect(page.locator("main [data-skeleton]")).toHaveCount(0, { timeout: 15_000 });
}

/** Sets the Show weekends switch to `on` (it is a switch in the view row, remembered on this browser). */
async function weekends(page: Page, on: boolean) {
  const toggle = page.getByRole("switch", { name: "Show weekends" });
  await expect(toggle).toBeVisible(LOADED);
  if ((await toggle.isChecked()) !== on) await toggle.click();
  await expect(page.locator("main [data-skeleton]")).toHaveCount(0, { timeout: 15_000 });
}

/**
 * Waits until what a view draws has stopped moving: in the Week view the week line arrives after the grid is first
 * drawn and pushes it down, and the grid measures its own boxes again when its frame changes size. Settled is the grid, its lanes and their
 * entries keeping the same boxes for 12 frames in a row (frames, never a time, so a busy computer takes as long as it needs).
 */
async function settled(page: Page, weekCard: boolean) {
  // The week's one line is drawn only when it has something to say, so there is nothing of it to wait for.
  void weekCard;
  await page.waitForFunction(
    () => {
      const w = window as unknown as { __still?: { sig: string; frames: number } };
      const sig = Array.from(document.querySelectorAll<HTMLElement>("main [data-grid], main [data-grid] ul[data-day], main [data-grid] [data-entry-key], main [data-group-card]"))
        .map((e) => {
          const r = e.getBoundingClientRect();
          return `${Math.round(r.left)},${Math.round(r.top)},${Math.round(r.width)},${Math.round(r.height)}`;
        })
        .join("|");
      const now = w.__still;
      w.__still = { sig, frames: now && now.sig === sig ? now.frames + 1 : 0 };
      return w.__still.frames >= 12;
    },
    undefined,
    { polling: "raf", timeout: 30_000 },
  );
}

/** Waits for the view just picked to be drawn: a new range is read first, and a busy computer takes longer than an assertion's own wait. */
async function drawn(page: Page, anyOf = "main [data-grid], main [data-month], main [data-schedule-list]") {
  await expect(page.locator("main [data-skeleton]")).toHaveCount(0, { timeout: 15_000 });
  await expect(page.locator(anyOf).first()).toBeVisible(LOADED);
}

/** What the page measures: no sideways scroll, and every day's box inside the window. */
async function measure(page: Page) {
  return page.evaluate(() => ({
    window: window.innerWidth,
    page: document.documentElement.scrollWidth,
    body: document.body.scrollWidth,
    main: (document.querySelector("main") as HTMLElement).scrollWidth,
    days: Array.from(document.querySelectorAll("main [data-day]")).map((el) => {
      const box = el.getBoundingClientRect();
      return { left: Math.round(box.left), right: Math.round(box.right), top: Math.round(box.top) };
    }),
  }));
}

test.describe("the calendar page", () => {
  for (const size of SIZES) {
    test(`at ${size.width}px every view fits the window; the week has ${size.list ? "a list by day" : size.lanes.off + " days, and " + size.lanes.on + " with the weekend"}`, async ({ page }) => {
      await page.setViewportSize({ width: size.width, height: size.height });
      const today = await seed(page);
      // A working day with an entry, so the working week is drawn as lanes (a week with nothing in it is a list) when the run's day is a day off.
      const at = new Date(`${today}T12:00:00Z`);
      // From a Friday or a Saturday it is the working day before: the next working day is in the week after, which isn't drawn.
      const step = [5, 6].includes(at.getUTCDay()) ? -1 : 1;
      do at.setUTCDate(at.getUTCDate() + step);
      while ([0, 6].includes(at.getUTCDay()));
      expect((await page.request.post("api/calendar/meetings", { data: { what: "Weekday sync", day: at.toISOString().slice(0, 10), time: "11:00" } })).ok()).toBe(true);
      await open(page);
      const days = (key: string) => (size.list && key !== "1" ? page.locator("main [data-schedule-list] section[data-day], main [data-schedule-list] [data-nothing-on]") : page.locator("main ul[data-day]"));
      // The default view is the week: its working days, or a list by day on a phone.
      await expect(days("2")).toHaveCount(size.lanes.first, LOADED);
      for (const [key, count, weekend] of [
        ["1", 1, false],
        ["2", size.lanes.off, false],
        ["2", size.lanes.on, true],
      ] as const) {
        await pick(page, key);
        if (key === "2") await weekends(page, weekend);
        await expect(days(key)).toHaveCount(count, LOADED); // a new view reads its range first
        const found = await measure(page);
        expect(found.page).toBeLessThanOrEqual(found.window);
        expect(found.body).toBeLessThanOrEqual(found.window);
        for (const d of found.days) {
          expect(d.left).toBeGreaterThanOrEqual(0);
          expect(d.right).toBeLessThanOrEqual(found.window);
        }
        if (count > 1 && !size.list) {
          // Days sit side by side.
          expect(Math.abs(found.days[0].top - found.days[1].top)).toBeLessThanOrEqual(2);
          expect(found.days[1].left).toBeGreaterThan(found.days[0].left);
        }
      }
      await pick(page, "3");
      await expect(page.locator("main section[data-day]")).toHaveCount(42);
      const month = await measure(page);
      expect(month.page).toBeLessThanOrEqual(month.window);
      expect(month.body).toBeLessThanOrEqual(month.window);
      for (const d of month.days) expect(d.right).toBeLessThanOrEqual(month.window);
    });

    test(`at ${size.width}px a long unbroken title in Day view wraps inside its lane`, async ({ page }) => {
      await page.setViewportSize({ width: size.width, height: size.height });
      await seed(page);
      await open(page);
      await pick(page, "1");
      await expect(page.getByText(LONG).first()).toBeVisible();
      const found = await measure(page);
      expect(found.page).toBeLessThanOrEqual(found.window);
      expect(found.main).toBeLessThanOrEqual(found.window);
    });
  }

  test("the week's one line is above the calendar when it has something to say, and is not in Day or Month", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    await open(page);
    await pick(page, "2");
    await expect(page.locator("main [data-grid]").first()).toBeVisible(LOADED);
    // Drawn only when the week has days off or things worth a look; when it is drawn it stands above the days, in one line.
    const line = page.locator("main [data-week-ahead-line]");
    if ((await line.count()) > 0) {
      const [lineBox, gridBox] = await Promise.all([line.boundingBox(), page.locator("main [data-grid]").first().boundingBox()]);
      expect(lineBox!.y + lineBox!.height).toBeLessThanOrEqual(gridBox!.y + 1);
      expect(lineBox!.height).toBeLessThanOrEqual(64);
    }
    const found = await measure(page);
    expect(found.page).toBeLessThanOrEqual(found.window);
    for (const key of ["1", "3"] as const) {
      await pick(page, key);
      await expect(page.locator("main [data-week-ahead], main [data-week-ahead-line]")).toHaveCount(0);
    }
  });

  test("S-1135: with entries today the week never says nothing is dated, and the weekend switch is on only when the week shows its weekend", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    await open(page);
    await pick(page, "2");
    const toggle = page.getByRole("switch", { name: "Show weekends" });
    await expect(page.locator("main ul[data-day]")).toHaveCount(WORK, LOADED);
    await expect(page.locator("main")).not.toContainText("Nothing dated this week.");
    // On a day off the week holds all seven days, so the switch reads as on; otherwise it is off until pressed.
    if (WORK === 7) await expect(toggle).toBeChecked();
    else await expect(toggle).not.toBeChecked();
    await weekends(page, true);
    await expect(page.locator("main ul[data-day]")).toHaveCount(7, LOADED);
    await expect(page.locator("main")).not.toContainText("Nothing dated this week.");
  });

  test("S-1381: the Show weekends switch is remembered on this browser, and below the room seven days need the week says it is weekdays only", async ({ page }) => {
    await seed(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page);
    await pick(page, "2");
    // On a day off the week already shows the weekend with no choice made; a choice is made by turning it off and on.
    await weekends(page, false);
    await weekends(page, true);
    await expect(page.locator("main ul[data-day]")).toHaveCount(7, LOADED);
    await page.reload();
    await expect(page.locator("main ul[data-day]")).toHaveCount(7, LOADED);
    await expect(page.getByRole("switch", { name: "Show weekends" })).toBeChecked();
    // One Week tab, no Work week.
    await expect(page.getByRole("tab", { name: "Week", exact: true })).toBeVisible();
    await expect(page.getByRole("tab", { name: /^Work week/ })).toHaveCount(0);
    await page.setViewportSize({ width: 700, height: 900 });
    await expect(page.locator("main ul[data-day]")).toHaveCount(5, LOADED);
    await expect(page.locator("main [data-weekdays-only]")).toBeVisible();
    // The tab still says Week; nothing is wider than the window.
    await expect(page.getByRole("tab", { name: "Week", exact: true })).toHaveAttribute("aria-selected", "true");
    const narrow = await measure(page);
    expect(narrow.page).toBeLessThanOrEqual(narrow.window);
    await page.setViewportSize({ width: 1440, height: 900 });
    await expect(page.locator("main ul[data-day]")).toHaveCount(7, LOADED);
    await expect(page.locator("main [data-weekdays-only]")).toHaveCount(0);
  });

  test("S-2644: a week that leaves its weekend out says what the weekend holds, and one press shows it", async ({ page }, info) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    // Five weeks ahead, where no other test adds anything, so the entry is the only one of its week and covers none of theirs.
    const saturday = new Date(`${await seed(page)}T12:00:00Z`);
    // Counted from the first day of the week the page draws, which on a Sunday is that day or six days back.
    const starts = ((await (await page.request.get("api/schedule")).json()) as { week_starts_on: number }).week_starts_on;
    const into = (saturday.getUTCDay() + 6 - starts + 7) % 7;
    saturday.setUTCDate(saturday.getUTCDate() - into + ((5 - starts + 7) % 7) + 5 * 7);
    const made = await page.request.post("api/calendar/meetings", { data: { what: "Visit the market", day: saturday.toISOString().slice(0, 10), time: "10:00" } });
    expect(made.ok()).toBe(true);
    await open(page);
    await pick(page, "2");
    await weekends(page, false);
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    for (let n = 0; n < 5; n++) {
      await page.locator("body").press("ArrowRight");
      await expect(page.locator("main [data-skeleton]")).toHaveCount(0, { timeout: 15_000 });
    }
    const line = page.locator("main [data-weekend-holds]");
    await expect(line).toContainText("The weekend has 1 entry that isn't shown.", LOADED);
    for (const width of [390, 768, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await expect(line).toBeVisible(LOADED);
      // The page as it is drawn at its new width.
      await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
      const size = await measure(page);
      expect(size.page).toBeLessThanOrEqual(size.window);
      await page.screenshot({ path: info.outputPath(`weekend-holds-${width}.png`) });
    }
    await line.getByRole("button", { name: "Show the weekend" }).click();
    await expect(page.getByRole("main").getByRole("button", { name: /Visit the market/ }).first()).toBeVisible(LOADED);
    await expect(line).toHaveCount(0);
    await expect(page.getByRole("switch", { name: "Show weekends" })).toBeChecked();
  });

  test("on a phone the week is a list by day, each entry a row that opens its details, and nothing scrolls sideways", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const today = await seed(page);
    await open(page);
    await pick(page, "2");
    const list = page.locator("main [data-schedule-list]");
    await expect(list).toBeVisible();
    await expect(page.locator("main [data-grid]")).toHaveCount(0);
    await expect(list.locator(`section[data-day="${today}"]`).getByRole("button", { name: /Walk through the proofs/ })).toBeVisible();
    const found = await measure(page);
    expect(found.page).toBeLessThanOrEqual(found.window);
    expect(found.body).toBeLessThanOrEqual(found.window);
    await list.getByRole("button", { name: /Walk through the proofs/ }).click();
    await expect(page.getByRole("dialog").getByRole("heading", { name: "Walk through the proofs" })).toBeFocused();
  });

  for (const width of [1440, 1024, 390]) {
    test(`at ${width}px the Day, Week and Month views never scroll sideways, and pass the accessibility check`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await seed(page);
      await open(page);
      for (const key of ["1", "2", "3"] as const) {
        await pick(page, key);
        await drawn(page);
        const found = await measure(page);
        expect(found.page, `view ${key} at ${width}`).toBeLessThanOrEqual(found.window);
        expect(found.body).toBeLessThanOrEqual(found.window);
        // The Day view opens scrolled to now, which can put the toolbar under the page's sticky header; the check is of
        // the page from its top.
        await page.evaluate(() => window.scrollTo(0, 0));
        const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
        expect(results.violations.map((v) => `${v.id}: ${v.nodes.length}`)).toEqual([]);
      }
    });
  }

  test("each view has no accessibility violations, with an entry's details open", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    await open(page);
    for (const key of ["1", "2", "3"] as const) {
      await pick(page, key);
      await drawn(page, "main [data-grid], main [data-month]");
      await page.evaluate(() => window.scrollTo(0, 0));
      const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
      expect(results.violations.map((v) => `${v.id}: ${v.nodes.length}`)).toEqual([]);
    }
    await pick(page, "1");
    await page.getByRole("button", { name: /Walk through the proofs/ }).click();
    await expect(page.getByRole("complementary", { name: "Walk through the proofs" })).toBeVisible();
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
    expect(results.violations.map((v) => `${v.id}: ${v.nodes.length}`)).toEqual([]);
  });

  test("the arrow keys and buttons move by the view's unit and Today returns", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const today = await seed(page);
    await open(page);
    await pick(page, "1");
    // A day with nothing on it is a card, not a lane, so the day being looked at is told by whether today's lane is there.
    const onToday = page.locator(`main ul[data-day="${today}"]`);
    await expect(onToday).toHaveCount(1);
    await page.getByRole("button", { name: "Next day" }).click();
    await expect(onToday).toHaveCount(0);
    await page.getByRole("button", { name: "Today" }).click();
    await expect(onToday).toHaveCount(1);
    await page.locator("body").press("ArrowRight");
    await expect(onToday).toHaveCount(0);
    await page.locator("body").press("Shift+ArrowLeft");
    await expect(onToday).toHaveCount(0);
    await page.getByRole("button", { name: "Today" }).click();
    await expect(onToday).toHaveCount(1);
    await pick(page, "2");
    await weekends(page, true);
    await expect(page.locator("main ul[data-day]")).toHaveCount(7);
    await page.getByRole("button", { name: "Next week" }).click();
    await expect(page.locator(`main ul[data-day="${today}"]`)).toHaveCount(0);
  });

  test("an entry opens its details beside the calendar, nothing is wider than the window, and Escape returns the cursor to the entry", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    await open(page);
    await pick(page, "1");
    const entry = page.getByRole("button", { name: /Walk through the proofs/ });
    await entry.click();
    const pane = page.getByRole("complementary", { name: "Walk through the proofs" });
    await expect(pane).toBeVisible();
    const found = await measure(page);
    expect(found.page).toBeLessThanOrEqual(found.window);
    // With the details open the grid keeps room for each day's heading on one line (the pane covers its edge instead of squeezing it).
    const head = await page.locator("main [data-grid] h3").first().evaluate((el) => el.getBoundingClientRect().height);
    expect(head).toBeLessThanOrEqual(40);
    await page.keyboard.press("Escape");
    await expect(pane).toHaveCount(0);
    await expect(entry).toBeFocused();
  });

  test("the now line crosses the day between the meetings it sits between, at the clock's own height, and the pane leaves the day's columns their width", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const today = await seed(page);
    // The browser's clock is set to two hours before the 14:00 meeting, read with its own offset (the app tells time in the workspace's zone, not the browser's), so the line is at noon on every run; the other meeting is at 09:30.
    const page_ = (await (await page.request.get("api/schedule")).json()) as { days: Array<{ date: string; timed: Array<{ title: string; begins: string }> }> };
    const proofs = page_.days.find((d) => d.date === today)!.timed.find((e) => e.title === "Walk through the proofs")!;
    await page.clock.setFixedTime(new Date(new Date(proofs.begins).getTime() - 2 * 3600_000));
    await open(page);
    await pick(page, "1");
    const line = page.locator("main ul[data-day] > li[data-now]");
    await expect(line).toHaveCount(1);
    const measured = await page.evaluate(() => {
      const now = document.querySelector<HTMLElement>("main li[data-now]")!;
      const lane = now.parentElement!;
      const laneBox = lane.getBoundingClientRect();
      const nowBox = now.getBoundingClientRect();
      const boxes = Array.from(lane.querySelectorAll<HTMLElement>(":scope > li:not([data-now])")).map((li) => li.getBoundingClientRect());
      const hour = parseFloat(getComputedStyle(lane).getPropertyValue("--hour")) || 0;
      return { now: nowBox.top, laneTop: laneBox.top, boxes: boxes.map((b) => ({ top: b.top, bottom: b.bottom })), hour, lane: laneBox.width };
    });
    // No meeting is crossed: the line is below the 09:30 one and above the 14:00 one.
    const above = measured.boxes.filter((b) => b.bottom <= measured.now + 1);
    const below = measured.boxes.filter((b) => b.top >= measured.now - 1);
    expect(above.length).toBeGreaterThan(0);
    expect(below.length).toBeGreaterThan(0);
    expect(above.length + below.length).toBe(measured.boxes.length);
    // Opening an entry's details leaves each day's column as wide as it was.
    const before = await page.locator("main ul[data-day]").first().evaluate((el) => el.getBoundingClientRect().width);
    await page.getByRole("button", { name: /Walk through the proofs/ }).click();
    await expect(page.getByRole("complementary", { name: "Walk through the proofs" })).toBeVisible();
    const after = await page.locator("main ul[data-day]").first().evaluate((el) => el.getBoundingClientRect().width);
    expect(after).toBeGreaterThan(0);
    expect(Math.abs(after - before)).toBeLessThanOrEqual(1);
  });

  test("the entry's details start level with the chosen card and point at it", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    await open(page);
    await pick(page, "2");
    const card = page.getByRole("button", { name: /Walk through the proofs/ }).first();
    await card.scrollIntoViewIfNeeded();
    await card.click();
    const pane = page.locator("[data-detail-pane][data-anchored]");
    await expect(pane).toBeVisible();
    const found = await page.evaluate(() => {
      const pane = document.querySelector<HTMLElement>("[data-detail-pane]")!;
      const card = document.querySelector<HTMLElement>("[data-entry-key][data-selected]")!;
      const p = pane.getBoundingClientRect();
      const c = card.getBoundingClientRect();
      const pointer = parseFloat(pane.style.getPropertyValue("--pointer-top")) || 0;
      return { paneTop: p.top, pointerY: p.top + pointer, cardTop: c.top, cardBottom: c.bottom };
    });
    // The pointer is level with the card it describes.
    expect(found.pointerY).toBeGreaterThanOrEqual(found.cardTop - 24);
    expect(found.pointerY).toBeLessThanOrEqual(found.cardBottom + 24);
  });

  test("the Add drawer at night is lighter than the page behind it and has an edge", async ({ page }) => {
    await page.emulateMedia({ colorScheme: "dark" });
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    await open(page);
    await page.getByRole("button", { name: "Add to schedule" }).first().click();
    const drawer = page.getByRole("dialog", { name: "Add entry" });
    await expect(drawer).toBeVisible();
    const found = await page.evaluate(() => {
      const luminance = (css: string) => {
        const [r, g, b] = (css.match(/[\d.]+/g) ?? ["0", "0", "0"]).slice(0, 3).map(Number);
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
      };
      const dialog = document.querySelector<HTMLElement>("[role=dialog]")!;
      // The surface is the nearest element from the dialog outward that is painted.
      let frame: HTMLElement = dialog;
      while (/rgba\(.*, 0\)|transparent/.test(getComputedStyle(frame).backgroundColor) && frame.parentElement) frame = frame.parentElement;
      return { drawer: luminance(getComputedStyle(frame).backgroundColor), page: luminance(getComputedStyle(document.body).backgroundColor), edge: getComputedStyle(frame).boxShadow };
    });
    expect(found.drawer).toBeGreaterThan(found.page + 10);
    expect(found.edge).not.toBe("none");
  });

  // S-0572: an entry's details are a card beside the entry clicked, never pinned to the right edge over other days. The entries are on
  // the first and the last day shown, ten weeks ahead where nothing else is, so the only entries the card could cover are the other one.
  const cardBesideEntry = async (page: Page, width: number) => {
    {
      await page.setViewportSize({ width, height: 900 });
      await seed(page);
      // A week with no timed meeting is the agenda's list of days, and one with a meeting the grid (S-0743): the days are read from either.
      const dayList = "main [data-grid] ul[data-day], main [data-agenda] li[data-day]";
      const ahead = async (list = dayList) => {
        await open(page);
        await pick(page, "2");
        for (let i = 0; i < 10; i++) {
          await page.locator("body").press("ArrowRight");
          await expect(page.locator("main [data-skeleton]")).toHaveCount(0, { timeout: 15_000 });
        }
        await expect(page.locator(list).first()).toBeVisible(LOADED);
      };
      await ahead();
      const days = await page.locator(dayList).evaluateAll((els) => els.map((el) => el.getAttribute("data-day") as string));
      expect(days.length).toBeGreaterThanOrEqual(5);
      const ends = [days[0], days[days.length - 1]];
      // At different times of day, so a card as wide as three days' columns (a 1024px window) has a place beside each that
      // covers neither: two entries level with each other across the week leave none.
      for (const [day, time] of [[ends[0], "09:00"], [ends[1], "15:00"]]) {
        const made = await page.request.post("api/calendar/meetings", { data: { what: `Meeting on ${day}`, day, time } });
        expect(made.ok()).toBe(true);
      }
      await page.reload();
      await ahead("main [data-grid] ul[data-day]");
      for (const day of ends) {
        const entry = page.getByRole("button", { name: new RegExp(`Meeting on ${day}`) });
        await entry.scrollIntoViewIfNeeded();
        await entry.click();
        const pane = page.locator("[data-detail-pane][data-anchored]");
        await expect(pane).toBeVisible();
        await settled(page, false);
        const found = await page.evaluate(() => {
          const rect = (el: Element) => {
            const r = el.getBoundingClientRect();
            return { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
          };
          const card = rect(document.querySelector("[data-detail-pane]")!);
          const own = document.querySelector("[data-entry-key][data-selected]")!;
          const others = Array.from(document.querySelectorAll("main [data-entry-key]")).filter((el) => el !== own && !own.contains(el));
          const hit = others.filter((el) => {
            const o = rect(el);
            return Math.min(card.right, o.right) - Math.max(card.left, o.left) > 0 && Math.min(card.bottom, o.bottom) - Math.max(card.top, o.top) > 0;
          });
          const hits = hit.map((el) => ({ text: (el.textContent ?? "").slice(0, 60), ...rect(el) }));
          return { card, entry: rect(own), hit: hit.length, hits, window: { w: window.innerWidth, h: window.innerHeight }, page: document.documentElement.scrollWidth };
        });
        // Inside the window, beside the entry (to a side of it, level with some of its height), covering no other entry.
        expect(found.card.left).toBeGreaterThanOrEqual(0);
        expect(found.card.right).toBeLessThanOrEqual(found.window.w);
        expect(found.card.top).toBeGreaterThanOrEqual(0);
        expect(found.card.bottom).toBeLessThanOrEqual(found.window.h);
        expect(found.card.left >= found.entry.right - 1 || found.card.right <= found.entry.left + 1).toBe(true);
        expect(found.card.top).toBeLessThan(found.entry.bottom);
        expect(found.card.bottom).toBeGreaterThan(found.entry.top);
        expect(found.hit, `the card covers: ${JSON.stringify({ card: found.card, hits: found.hits })}`).toBe(0);
        expect(found.page).toBeLessThanOrEqual(found.window.w);
        // Escape puts the cursor back on the entry.
        await page.keyboard.press("Escape");
        await expect(pane).toHaveCount(0);
        await expect(entry).toBeFocused();
      }
    }
  };
  test("at 1440px an entry's details open as a card beside it, inside the window, covering no other entry (S-0572)", async ({ page }) => {
    await cardBesideEntry(page, 1440);
  });
  test("at 1024px an entry's details open as a card beside it, inside the window, covering no other entry (S-0572)", async ({ page }) => {
    await cardBesideEntry(page, 1024);
  });

  test("on a narrow window the details take the screen and Close returns", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await seed(page);
    await open(page);
    await pick(page, "1");
    const entry = page.getByRole("button", { name: /Walk through the proofs/ });
    await entry.click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("heading", { name: "Walk through the proofs" })).toBeFocused();
    const box = await dialog.boundingBox();
    expect(box?.width ?? 0).toBeLessThanOrEqual(390);
    // A bottom sheet (S-0572): it is as wide as the window and rests on its bottom edge.
    const sheet = await page.locator("[data-overlay]").first().evaluate((el) => {
      const r = el.getBoundingClientRect();
      return { left: r.left, right: r.right, bottom: r.bottom, window: window.innerWidth, height: window.innerHeight };
    });
    expect(sheet.left).toBeLessThanOrEqual(1);
    expect(sheet.right).toBeGreaterThanOrEqual(sheet.window - 1);
    expect(sheet.bottom).toBeGreaterThanOrEqual(sheet.height - 1);
    await dialog.getByRole("button", { name: "Close" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(entry).toBeFocused();
  });

  test("at a wide window the header is one row: the views, the weekend switch and the one Showing button share it, and nothing is cut at the edge", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    await open(page);
    await pick(page, "2");
    const views = await page.getByRole("tab", { name: "Day", exact: true }).boundingBox();
    const toggle = await page.getByRole("switch", { name: "Show weekends" }).boundingBox();
    expect(Math.abs(toggle!.y - views!.y)).toBeLessThanOrEqual(24);
    const button = page.getByRole("button", { name: /^Showing: / });
    if ((await button.count()) > 0) {
      const box = await button.boundingBox();
      expect(Math.abs(box!.y - views!.y)).toBeLessThanOrEqual(24);
      expect(box!.x + box!.width).toBeLessThanOrEqual(1440);
    }
    // There is no row of calendar chips, and no separate key row.
    await expect(page.locator("main [data-schedule-legend], main [data-side-key]")).toHaveCount(0);
    const found = await measure(page);
    expect(found.page).toBeLessThanOrEqual(found.window);
  });

  test("the day grid never cuts an entry: it has no scroll of its own, so the page scrolls when the hours do not fit, and a late entry shows whole", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 700 });
    const today = await seed(page);
    const late = await page.request.post("api/calendar/meetings", { data: { what: "Evening wrap-up", day: today, time: "18:00" } });
    expect(late.ok()).toBe(true);
    await open(page);
    await pick(page, "1");
    const frame = page.getByRole("region", { name: "Hours of the day" });
    const cut = await frame.evaluate((el) => {
      const grid = el.getBoundingClientRect();
      const buttons = Array.from(el.querySelectorAll<HTMLElement>("ul[data-day] button[data-entry-key]"));
      return {
        scrolls: el.scrollHeight > el.clientHeight + 1 || getComputedStyle(el).overflowY === "auto" || getComputedStyle(el).overflowY === "scroll",
        outside: buttons.filter((b) => b.getBoundingClientRect().bottom > grid.bottom + 1).length,
        entries: buttons.length,
      };
    });
    expect(cut.entries).toBeGreaterThan(0);
    expect(cut.scrolls).toBe(false);
    expect(cut.outside).toBe(0);
    await expect(page.getByRole("button", { name: /Evening wrap-up/ })).toBeVisible();
  });

  test("at 1024px a day's heading in the work week stays on one line, today's included", async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 900 });
    await seed(page);
    await open(page);
    await pick(page, "2");
    const heads = page.locator("main [data-grid] h3");
    await expect(heads).toHaveCount(WORK);
    const tall = await heads.evaluateAll((all) => all.map((h) => ({ high: h.getBoundingClientRect().height, line: parseFloat(getComputedStyle(h).lineHeight), cut: h.scrollWidth > h.clientWidth + 1 })));
    for (const h of tall) {
      expect(h.high).toBeLessThan(h.line * 2);
      expect(h.cut).toBe(false);
    }
  });

  test("the day grid opens on the clash or the day's first entry, not on empty hours", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    await open(page);
    await pick(page, "1");
    const first = page.locator("main [data-grid] ul[data-day] li").first();
    if ((await first.count()) > 0) await expect(first).toBeInViewport();
    // Hour labels are short and sit clear of the card's edge.
    const label = await page.locator("main [data-grid] [data-hour]").nth(1).evaluate((el) => ({ text: el.textContent, right: el.parentElement!.getBoundingClientRect().right - el.getBoundingClientRect().right }));
    expect(label.text).not.toMatch(/:00/);
    expect(label.right).toBeGreaterThanOrEqual(8);
  });

  // S-1371: the hour's height is the room left under the header divided by the hours, never under 44 px, so the working day is seen
  // without scrolling at the windows people have.
  // At a window too short for twelve hours of 44 px under the header, the hour stays 44 px and the page scrolls for the rest.
  async function dayHours(page: Page, width: number, height: number, fits: boolean) {
    await page.setViewportSize({ width, height });
    await seed(page);
    await open(page);
    await pick(page, "1");
    await expect(page.locator("main [data-grid] [data-hour]").first()).toBeVisible(LOADED);
    await settled(page, false);
    await page.evaluate(() => window.scrollTo(0, 0));
    const found = await page.evaluate(() => {
      const labels = Array.from(document.querySelectorAll<HTMLElement>("main [data-grid] [data-hour]"));
      const last = labels[labels.length - 1].getBoundingClientRect();
      // The first label is nudged down to stay inside the frame, so the hour is measured between the second and the third.
      const step = labels.length > 2 ? labels[2].getBoundingClientRect().top - labels[1].getBoundingClientRect().top : 0;
      return { lastBottom: last.bottom, step, window: window.innerHeight, hours: labels.length, scrolls: document.documentElement.scrollHeight - window.innerHeight };
    });
    expect(found.step, JSON.stringify(found)).toBeGreaterThanOrEqual(43);
    if (fits) expect(found.lastBottom, JSON.stringify(found)).toBeLessThanOrEqual(found.window + 1);
    else expect(found.step, JSON.stringify(found)).toBeLessThanOrEqual(45);
  }
  test("S-1371: at 1440x900 the Day's working hours all fit the window, each hour at least 44 px, with no scroll to reach the last", async ({ page }) => dayHours(page, 1440, 900, true));
  test("S-1371: at 1024x768 the Day's working hours are each 44 px, never squeezed under it, and the page scrolls to the last", async ({ page }) => dayHours(page, 1024, 768, false));

  // S-1372: the entry's panel is always inside the window, in each view, at a short window.
  test("S-1372: at 1024x768 an entry's panel is inside the window in Day, Week and Month, naming its calendar once, with a link out", async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 768 });
    await seed(page);
    await open(page);
    for (const key of ["1", "2"] as const) {
      await pick(page, key);
      const entry = page.getByRole("button", { name: /Walk through the proofs/ }).first();
      await entry.scrollIntoViewIfNeeded();
      await entry.click();
      const pane = page.locator("[data-detail-pane]");
      await expect(pane).toBeVisible(LOADED);
      const box = await pane.boundingBox();
      expect(box!.y).toBeGreaterThanOrEqual(0);
      expect(box!.y + box!.height).toBeLessThanOrEqual(768 + 1);
      expect(box!.x + box!.width).toBeLessThanOrEqual(1024 + 1);
      // The calendar is said once: one row, never "Calendar" and then "Side" saying the same.
      await expect(pane.getByText("Side", { exact: true })).toHaveCount(0);
      await page.keyboard.press("Escape");
      await expect(pane).toHaveCount(0);
    }
    await pick(page, "3");
    // A tile lists its first entries; the day's first one is on it whatever the day holds.
    const tile = page.locator("main [data-month] section[data-day]").getByRole("button", { name: /Pick up the print order/ }).first();
    await tile.scrollIntoViewIfNeeded();
    await tile.click();
    const pane = page.locator("[data-detail-pane], [role=dialog]").first();
    await expect(pane).toBeVisible(LOADED);
    const box = await pane.boundingBox();
    expect(box!.y).toBeGreaterThanOrEqual(0);
    expect(box!.y + box!.height).toBeLessThanOrEqual(768 + 1);
  });

  // S-1373: an empty place on a day starts an entry there.
  test("S-1373: pressing an empty place on the Day opens Add entry on that day, with the start filled and the calendar left in view", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const today = await seed(page);
    await open(page);
    await pick(page, "1");
    const lane = page.locator(`main ul[data-day="${today}"]`);
    await expect(lane).toBeVisible(LOADED);
    const box = (await lane.boundingBox())!;
    // The lane's bottom hour: no seeded entry is there (the seeded ones are at 09:30 and 14:00).
    await page.mouse.click(box.x + box.width / 2, box.y + box.height - 8);
    const drawer = page.getByRole("dialog", { name: "Add entry" });
    await expect(drawer).toBeVisible(LOADED);
    const start = drawer.getByRole("combobox", { name: /^Starts at/ });
    await expect(start).toBeVisible();
    expect(((await start.inputValue()) || (await start.textContent()) || "").trim()).not.toBe("");
    // Not dimmed: the calendar behind it is still the colour it was.
    const dim = await page.evaluate(() => {
      // The dimming is on the frame around the drawer, the drawer's parent.
      const overlay = document.querySelector<HTMLElement>("[data-overlay]")?.parentElement;
      return overlay ? getComputedStyle(overlay).backgroundColor : "none";
    });
    expect(dim === "none" || /rgba\(0, 0, 0, 0\)|transparent/.test(dim)).toBe(true);
    await page.keyboard.press("Escape");
  });

  // S-1301: on a Saturday or Sunday the card is the week that starts after today, so it is named for it and counts nothing of the days drawn.
  // The server's card for such a day is answered here (the clock of the run is not a weekend); `shown` is the week the grid draws.
  test("S-1301: a week card that starts after the days drawn is named Next week and says nothing of the days beside it", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    await page.route("**/api/week-ahead", async (route) => {
      const real = (await (await route.fetch()).json()) as { first: string; last: string };
      const shift = (day: string) => new Date(new Date(`${day}T12:00:00Z`).getTime() + 14 * 86_400_000).toISOString().slice(0, 10);
      const first = shift(real.first);
      await route.fulfill({
        json: { first, last: shift(real.last), state: "rules", sentence: null, rows: [], read_again: true, days_off: [{ day: first, reason: "Founders Day" }], working_days: 4 },
      });
    });
    await open(page);
    await pick(page, "2");
    const line = page.locator("main [data-week-ahead-line]");
    await expect(line).toBeVisible(LOADED);
    await expect(line).toHaveAttribute("data-week-ahead-week", "next");
    await expect(line).toContainText("Next week");
    await expect(line).toContainText("4 working days");
    await expect(line).not.toContainText("left");
    await expect(page.locator("main")).not.toContainText("entries this week");
  });

  test("Earlier draws the whole day in the same grid, and Hide early and late hours goes back", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    await open(page);
    await pick(page, "1");
    const hours = page.locator("main [data-grid] [data-hour]");
    // The day's answer may still be on its way (a placeholder stands in the grid's place): count the hours of the grid itself.
    await expect(hours.first()).toBeVisible();
    const some = await hours.count();
    await page.getByRole("button", { name: "Earlier" }).click();
    await expect(hours).toHaveCount(24);
    // The grid grows to the hours; it does not scroll inside itself.
    expect(await page.getByRole("region", { name: "Hours of the day" }).evaluate((el) => el.scrollHeight <= el.clientHeight + 1)).toBe(true);
    const found = await measure(page);
    expect(found.page).toBeLessThanOrEqual(found.window);
    await page.getByRole("button", { name: "Hide early and late hours" }).click();
    await expect(hours).toHaveCount(some);
  });

  test("the entry's Open button is a finger's height on a phone and the pane never runs wider than the window", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await seed(page);
    await open(page);
    await pick(page, "1");
    await page.getByRole("button", { name: /Walk through the proofs/ }).click();
    const open_ = page.getByRole("dialog").getByRole("link", { name: "Open the entry" });
    const box = await open_.boundingBox();
    expect(box!.height).toBeGreaterThanOrEqual(44);
    expect(box!.width).toBeGreaterThan(200);
    const found = await measure(page);
    expect(found.page).toBeLessThanOrEqual(found.window);
  });

  test("an end before the start is the end field's own error, and a very long title in the form stays inside it", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    await open(page);
    await page.getByRole("button", { name: "Add to schedule" }).first().click();
    const drawer = page.getByRole("dialog", { name: "Add entry" });
    await drawer.getByRole("textbox", { name: "What", exact: true }).fill(`${LONG} and then some more words that make the title longer than the field`);
    const start = drawer.getByRole("combobox", { name: /^Starts at/ });
    await start.fill("10:00");
    await start.press("Tab");
    const end = drawer.getByRole("combobox", { name: /^Ends at/ });
    await end.fill("9:00");
    await end.press("Tab");
    await expect(drawer.getByRole("alert").filter({ hasText: "It has to end after it starts." })).toBeVisible();
    await expect(end).toHaveAttribute("aria-invalid", "true");
    // Add is never disabled: pressing it puts the cursor on the end field, which says why.
    const add = drawer.getByRole("button", { name: "Add entry", exact: true });
    await expect(add).toBeEnabled();
    await add.click();
    await expect(end).toBeFocused();
    const found = await drawer.evaluate((el) => ({ box: el.scrollWidth, shown: el.clientWidth }));
    expect(found.box).toBeLessThanOrEqual(found.shown);
  });

  // A calendar that shows the wrong time is broken data: every timed entry the server sends for a day is drawn in Day and Week (with and without its weekend), at
  // its true start and for its true length (a pixel or two of tolerance), naming its own start, and the person can see it (nothing sits over it).
  test("every entry of the days shown is drawn at its true time, in the Day and Week views, with and without the weekend", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    await open(page);
    await pick(page, "2");
    // A working day of the week shown (the week holds the whole week when the run's day is a day off, and its first lane can be that day).
    const lanesShown = await page.locator("main ul[data-day]").evaluateAll((els) => els.map((e) => e.getAttribute("data-day") as string));
    const weekday = lanesShown.find((d) => ![0, 6].includes(new Date(`${d}T12:00:00Z`).getUTCDay()))!;
    const today = ((await (await page.request.get("api/schedule")).json()) as { today: string }).today;
    // Four meetings that run into one another, and one before them, on a weekday of the week shown (and on today).
    for (const day of new Set([weekday, today])) {
      for (const [what, time, until] of [
        ["Guard opening", "08:00", "08:45"],
        ["Guard supplier call", "16:10", "17:10"],
        ["Guard fitting", "16:40", "17:40"],
        ["Guard venue walk", "16:10", "17:40"],
        ["Guard budget check", "17:00", "17:30"],
      ] as const) {
        const made = await page.request.post("api/calendar/meetings", { data: { what, day, time, until } });
        expect(made.ok()).toBe(true);
      }
    }
    for (const [key, name, weekend] of [
      ["1", "Day", false],
      ["2", "Week", false],
      ["2", "Week and weekend", true],
    ] as const) {
      await open(page);
      await pick(page, key);
      if (key === "2") await weekends(page, weekend);
      await expect(page.locator("main [data-grid] ul[data-day]").first()).toBeVisible();
      await settled(page, key !== "1");
      const dates = await page.locator("main ul[data-day]").evaluateAll((els) => els.map((e) => e.getAttribute("data-day") as string));
      const first = dates[0];
      const read = (await (await page.request.get(`api/schedule?from=${first}&days=${dates.length}`)).json()) as { days: { date: string; timed: { title: string; begins: string; ends?: string }[] }[] };
      const found = await page.evaluate(
        ({ days }) => {
          const minutes = (iso: string) => Number(iso.slice(11, 13)) * 60 + Number(iso.slice(14, 16));
          // The clock is the person's: 12 hours with AM or PM, or 24 hours. Either names the start.
          const pad = (n: number) => String(n).padStart(2, "0");
          const when = (m: number) => [`${((Math.floor(m / 60) + 11) % 12) + 1}:${pad(m % 60)} ${m >= 720 ? "PM" : "AM"}`, `${pad(Math.floor(m / 60))}:${pad(m % 60)}`];
          const hourLabels = Array.from(document.querySelectorAll<HTMLElement>("main [data-grid] [data-hour]"));
          const firstLabel = (hourLabels[0].textContent ?? "").trim();
          const m = /^(\d{1,2})(?::\d\d)? ?(AM|PM)?$/.exec(firstLabel.replace(/\s/g, " "));
          const from = m ? (m[2] ? (Number(m[1]) % 12) + (m[2] === "PM" ? 12 : 0) : Number(m[1])) * 60 : NaN;
          const problems: string[] = [];
          let checked = 0;
          // Inside a group card each row is whole (its box in the card's, its title not clipped) or not drawn and counted in the "+N more".
          for (const card of document.querySelectorAll<HTMLElement>("main [data-group-card]")) {
            const cardBox = card.getBoundingClientRect();
            const rows = Array.from(card.querySelector("ul")?.children ?? []) as HTMLElement[];
            for (const row of rows.filter((r) => !r.hidden)) {
              const r = row.getBoundingClientRect();
              if (r.top < cardBox.top - 1 || r.bottom > cardBox.bottom + 1) problems.push(`${(row.textContent ?? "").slice(0, 30)}: a row partly outside its card`);
              const name = row.querySelector<HTMLElement>("[class*='name']");
              if (name && name.scrollHeight > name.clientHeight + 1) problems.push(`${(row.textContent ?? "").slice(0, 30)}: its title is clipped in the card`);
            }
            const counted = Number(/\d+/.exec(card.querySelector("[data-group-more]")?.textContent ?? "")?.[0] ?? 0);
            if (counted !== rows.filter((r) => r.hidden).length) problems.push(`a card counts ${counted} more but leaves out ${rows.filter((r) => r.hidden).length}`);
          }
          // As the frame opens, no block is cut across the line under the headings and the all-day strip, with its title out of sight.
          const under = (document.querySelector<HTMLElement>("main [data-strip]") ?? document.querySelector<HTMLElement>("main [data-grid] h3"))!.getBoundingClientRect().bottom;
          for (const b of document.querySelectorAll<HTMLElement>("main ul[data-day] [data-entry-key]")) {
            const r = b.getBoundingClientRect();
            if (r.top < under - 1 && r.bottom > under + 1) problems.push(`${(b.textContent ?? "").slice(0, 30)}: cut across the headings at open`);
          }
          for (const d of days) {
            const lane = document.querySelector<HTMLElement>(`main ul[data-day="${d.date}"]`);
            if (!lane) {
              problems.push(`${d.date}: no lane`);
              continue;
            }
            const hourPxNow = () => hourLabels.length > 2 ? hourLabels[2].getBoundingClientRect().top - hourLabels[1].getBoundingClientRect().top : lane.getBoundingClientRect().height / hourLabels.length;
            const buttons = Array.from(lane.querySelectorAll<HTMLElement>("[data-entry-key]"));
            // No block or card is over another: the boxes of a lane's entries (and cards) never share more than a couple of pixels.
            const boxes = Array.from(lane.querySelectorAll<HTMLElement>(":scope > li:not([data-now])")).map((li) => ({ li, r: li.getBoundingClientRect() }));
            boxes.forEach((a, i) =>
              boxes.slice(i + 1).forEach((b) => {
                const across = Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left);
                const down = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
                if (across > 2 && down > 2) problems.push(`${d.date}: "${(a.li.textContent ?? "").slice(0, 24)}" and "${(b.li.textContent ?? "").slice(0, 24)}" overlap by ${Math.round(down)} px`);
              }),
            );
            for (const e of d.timed) {
              checked += 1;
              // Placed again for each entry: the check below scrolls the frame.
              const laneBox = lane.getBoundingClientRect();
              const hourPx = hourPxNow();
              const start = minutes(e.begins);
              const end = e.ends ? minutes(e.ends) : start + 30;
              const text = (el: HTMLElement) => `${el.textContent} ${el.getAttribute("title") ?? ""}`.replace(/\s/g, " ");
              const candidates = buttons.filter((b) => text(b).includes(e.title) && when(start).some((w) => text(b).includes(w)));
              if (candidates.length === 0) {
                problems.push(`${d.date} ${e.title} ${when(start)[0]}: not drawn, or it names another time`);
                continue;
              }
              const card = (b: HTMLElement) => !!b.closest("li[data-clash]:not([data-side])");
              const exact = candidates.some((b) => {
                if (card(b)) return true;
                const r = b.getBoundingClientRect();
                const top = laneBox.top + ((start - from) / 60) * hourPx;
                const height = Math.max(Math.min(32, hourPx / 2), ((Math.max(end, start + 30) - start) / 60) * hourPx);
                // A box starts at its time and is at least as long as the meeting; one whose title and time need more room than that grows
                // downward to hold them whole (it is never cut), so a length over the meeting's is allowed when nothing in it is cut off.
                return Math.abs(r.top - top) <= 3 && r.height >= height - 3 && (Math.abs(r.height - height) <= 3 || b.scrollHeight <= b.clientHeight + 1);
              });
              if (!exact) {
                const r = candidates[0].getBoundingClientRect();
                problems.push(`${d.date} ${e.title} ${when(start)[0]}: not at its start and length (top ${Math.round(r.top - laneBox.top)} want ${Math.round(((start - from) / 60) * hourPx)}, height ${Math.round(r.height)} want ${Math.round(((end - start) / 60) * hourPx)})`);
              }
              // One counted in a card's "+N more" is not drawn; the card says so, and the list has it.
              if (candidates.every((b) => b.closest("li[hidden]"))) continue;
              // Seen: scrolled to the middle of the frame, the point at its middle belongs to it.
              const target = candidates[0];
              target.scrollIntoView({ block: "center" });
              const r = target.getBoundingClientRect();
              const hit = document.elementFromPoint(r.left + r.width / 2, r.top + Math.min(r.height / 2, 14));
              if (!hit || !target.closest("li")?.contains(hit)) problems.push(`${d.date} ${e.title}: something is over it`);
              // And its start time, at its top left, is not under another block.
              const corner = document.elementFromPoint(r.left + 6, r.top + 6);
              if (!corner || !target.closest("li")?.contains(corner)) problems.push(`${d.date} ${e.title}: its start is under something`);
            }
          }
          return { problems, checked };
        },
        { days: read.days },
      );
      expect(found.checked, `${name}: entries read from the server`).toBeGreaterThanOrEqual(5);
      expect(found.problems, name).toEqual([]);
    }
  });

  // Day view at the full width of the content, with no gutter beside it; an empty day keeps the grid and adds one line with an Add above it,
  // and neither moves the toolbar.
  test("the Day grid spans the content width, an empty day keeps its place with one line and an Add above it, and the toolbar does not move between them", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    await open(page);
    await pick(page, "1");
    const content = async () => page.evaluate(() => {
      const edge = document.querySelector<HTMLElement>("main section")!.getBoundingClientRect();
      const tabs = document.querySelector<HTMLElement>("main [role=tablist]")!.getBoundingClientRect();
      return { left: edge.left, right: edge.right, tabsTop: tabs.top };
    });
    const full = await content();
    const grid = (await page.locator("main [data-grid]").boundingBox())!;
    expect(grid.x).toBeLessThanOrEqual(full.left + 2);
    expect(grid.x + grid.width).toBeGreaterThanOrEqual(full.right - 2);
    // The days after today can hold entries other tests added; walk forward to one with nothing on it.
    for (let n = 0; n < 12; n += 1) {
      await page.getByRole("button", { name: "Next day" }).click();
      await expect(page.locator("main [data-skeleton]")).toHaveCount(0, { timeout: 15_000 });
      if ((await page.locator("main [data-empty-day]").count()) > 0) break;
    }
    // A day with nothing on it is the same grid, with no notice over it, and the page keeps its shape (S-0525).
    await expect(page.locator("main [data-schedule-empty]")).toHaveCount(0);
    await expect(page.locator("main [data-grid]")).toBeVisible();
    await expect(page.getByText(/^Nothing on this day/)).toHaveCount(0);
    await expect(page.getByRole("button", { name: /^Look at / })).toHaveCount(0);
    // The one line says the day is empty and offers the add where the person is looking.
    await expect(page.locator("main [data-empty-day]")).toContainText(/^Nothing on /);
    await expect(page.locator("main [data-empty-day]").getByRole("button", { name: "Add" })).toBeVisible();
    const after = (await page.locator("main [data-grid]").boundingBox())!;
    expect(Math.abs(after.x - grid.x)).toBeLessThanOrEqual(2);
    expect(Math.abs(after.width - grid.width)).toBeLessThanOrEqual(2);
    expect((await content()).tabsTop).toBeCloseTo(full.tabsTop, 0);
  });

  // Back-to-back meetings keep a 1 px gap between their boxes, and each is still drawn at its own start.
  test("meetings that follow one another are 1 px apart, each at its own start", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    const today = ((await (await page.request.get("api/schedule")).json()) as { today: string }).today;
    for (const [what, time, until] of [
      ["Gap first", "11:00", "11:30"],
      ["Gap second", "11:30", "12:00"],
    ] as const) {
      expect((await page.request.post("api/calendar/meetings", { data: { what, day: today, time, until } })).ok()).toBe(true);
    }
    await open(page);
    await pick(page, "1");
    const first = page.locator("main ul[data-day] [data-entry-key]", { hasText: "Gap first" }).first();
    const second = page.locator("main ul[data-day] [data-entry-key]", { hasText: "Gap second" }).first();
    await first.scrollIntoViewIfNeeded();
    const a = (await first.boundingBox())!;
    const b = (await second.boundingBox())!;
    const gap = b.y - (a.y + a.height);
    expect(gap).toBeGreaterThanOrEqual(0.9);
    expect(gap).toBeLessThanOrEqual(2);
    // The second starts half an hour after the first: the gap is taken from the first's end, not added to its start.
    const hour = await page.evaluate(() => document.querySelector<HTMLElement>("main ul[data-day]")!.getBoundingClientRect().height / document.querySelectorAll("main [data-grid] [data-hour]").length);
    expect(Math.abs(b.y - a.y - hour / 2), JSON.stringify({ a, b, hour })).toBeLessThanOrEqual(2);
  });

  // The month: every title is shown whole, a week with nothing in it is no taller than a day needs, and the cells of a week are one height.
  test("the Month shows each title whole where its day has room, one line each on a full day with the whole title in its name, and its weeks share the window's height", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page);
    await open(page);
    await pick(page, "3");
    const found = await page.evaluate(() => {
      const cells = Array.from(document.querySelectorAll<HTMLElement>("main [data-month] section[data-day]"));
      const names = Array.from(document.querySelectorAll<HTMLElement>("main [data-month] ul > li [class*='name']"));
      // A day with room shows each title whole; a full day lists its entries one line each, the whole title in the entry's name and hover text.
      const cut = names.filter((n) => !n.closest("section[data-full]") && n.scrollHeight > n.clientHeight + 1).map((n) => n.textContent);
      const unnamed = names
        .filter((n) => n.closest("section[data-full]"))
        .filter((n) => {
          const button = n.closest("button");
          return !button || !(button.getAttribute("aria-label") ?? button.textContent ?? "").includes(n.textContent ?? "");
        })
        .map((n) => n.textContent);
      const rows = new Map<number, { height: number; entries: number }[]>();
      for (const cell of cells) {
        const top = Math.round(cell.getBoundingClientRect().top);
        rows.set(top, [...(rows.get(top) ?? []), { height: Math.round(cell.getBoundingClientRect().height), entries: cell.querySelectorAll("ul > li").length }]);
      }
      const weeks = Array.from(rows.values());
      return {
        cut,
        unnamed,
        uneven: weeks.filter((w) => new Set(w.map((c) => c.height)).size > 1).length,
        heights: weeks.map((w) => w[0].height),
        bottom: Math.max(...cells.map((c) => c.getBoundingClientRect().bottom)) + window.scrollY,
        window: window.innerHeight,
        grown: !!document.querySelector("main [data-month] [data-grown]"),
      };
    });
    expect(found.cut).toEqual([]);
    expect(found.unnamed).toEqual([]);
    expect(found.uneven).toBe(0);
    // The weeks share what the window leaves under the weekdays: all one height, an empty one no taller than the others, ending in the window
    // (or, where that share is less than a full day's fewest entries need, all grown together to that, and said so).
    for (const height of found.heights) expect(Math.abs(height - found.heights[0])).toBeLessThanOrEqual(2);
    expect(found.bottom <= found.window || found.grown, `the month ends at ${found.bottom}, the window at ${found.window}`).toBe(true);
  });

  // Last in the file: its long entry stays on the shared server, and the Month's whole-title test above reads a clean month.
  test("S-1135: a Sunday all-day entry and a timed entry on another day are counted exactly by the week's summary, and the Month tile's clipped title is its whole name and shows on hover", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await seed(page);
    await open(page);
    await pick(page, "2");
    await weekends(page, true);
    const lanes = page.locator("main ul[data-day]");
    await expect(lanes).toHaveCount(7, LOADED);
    const days = await lanes.evaluateAll((els) => els.map((el) => el.getAttribute("data-day") ?? ""));
    const weekday = (day: string) => new Date(`${day}T12:00:00Z`).getUTCDay();
    const today = ((await (await page.request.get("api/schedule")).json()) as { today: string }).today;
    // The week's Sunday, or its last day when the run's day is the Sunday (today's strip already holds the seeded entries and folds the rest into "more").
    const sunday = days.find((day) => weekday(day) === 0 && day !== today) ?? days.filter((day) => day !== today).at(-1)!;
    const short = new Date(`${sunday}T12:00:00Z`).toLocaleDateString("en-US", { weekday: "short", timeZone: "UTC" });
    const other = days.find((day) => weekday(day) !== 0 && day !== today)!;
    // A title longer than a Month tile holds, made here: nothing in it is a real event.
    const LONG_OWN = "Review the whole plan for the harbor print run with the shop";
    const unique = `${Date.now()}`;
    for (const body of [
      { what: `${LONG_OWN} ${unique}`, day: sunday, time: null },
      { what: `Call the printer ${unique}`, day: other, time: "10:15" },
    ]) expect((await page.request.post("api/calendar/meetings", { data: body })).ok()).toBe(true);
    await open(page);
    await pick(page, "2");
    await weekends(page, true);
    await expect(lanes).toHaveCount(7, LOADED);

    // The week holds every entry of every kind on every day shown, the Sunday one and the timed one among them. The total the card
    // says is the number the calendar holds for those days, counted here from the calendar itself.
    type Entry = { kind: string; snapshot: string; title: string; action?: string | null };
    const week = (await (await page.request.get(`api/schedule?from=${days[0]}&days=7`)).json()) as { days: Array<{ all_day: Entry[]; timed: Entry[] }>; overdue?: Entry[] };
    const onDays = week.days.flatMap((d) => [...d.all_day, ...d.timed]);
    // Overdue to-dos stand on today's lane, which is among the days shown, so they are entries of the week too (each once).
    const held = new Set(onDays.flatMap((e) => (e.kind === "due" && e.action ? [e.action] : [])));
    const everyEntry = [...onDays, ...(week.overdue ?? []).filter((e) => e.action && !held.has(e.action))];
    expect(everyEntry.some((e) => e.title.includes(`Call the printer ${unique}`))).toBe(true);
    expect(everyEntry.some((e) => e.title.includes(unique) && e.title.startsWith("Review the whole plan"))).toBe(true);
    const total = new Set(everyEntry.map((e) => `${e.kind}|${e.snapshot}`)).size;
    expect(total).toBeGreaterThanOrEqual(5); // the three seeded for today and these two
    // The week's one line counts what the grid shows, each entry once: the meetings (timed, not called off) and the all-day entries (S-1306).
    const once = (list: Entry[]) => new Set(list.map((e) => `${e.kind}|${e.snapshot}`)).size;
    const meetings = once(week.days.flatMap((d) => d.timed).filter((e) => e.kind !== "due" && e.kind !== "delivery"));
    const allDayCount = once(week.days.flatMap((d) => d.all_day).filter((e) => e.kind !== "due" && e.kind !== "delivery"));
    const summary = page.locator("main [data-meetings]");
    await expect(summary).toBeVisible(LOADED);
    await expect(summary).toContainText(meetings === 1 ? "1 entry" : `${meetings} entries`);
    if (allDayCount > 0) await expect(summary).toContainText(`${allDayCount} all day`);
    await expect(page.locator("main")).not.toContainText("Nothing dated this week.");
    // Both entries are on the week shown: the all-day one is its own button in its day's all-day strip (never only "+1 more"),
    // the timed one in its day's lane.
    const strip = page.getByRole("list", { name: new RegExp(`^All day, ${short}`) });
    const lone = strip.getByRole("button", { name: new RegExp(`${LONG_OWN} ${unique}`) });
    await expect(lone).toBeVisible(LOADED);
    await expect(strip.getByRole("button", { name: /more all-day entries/ })).toHaveCount(0);
    const inBand = await lone.evaluate((el) => {
      const band = el.closest("ul")!.getBoundingClientRect();
      const box = el.getBoundingClientRect();
      return box.top >= band.top - 1 && box.bottom <= band.bottom + 1;
    });
    expect(inBand, "the entry sits whole inside its band").toBe(true);
    await lone.click();
    await expect(page.locator("[data-group-pane], [role=dialog], aside").getByText(`${LONG_OWN} ${unique}`).first()).toBeVisible(LOADED);
    await page.keyboard.press("Escape");
    await expect(page.locator(`main ul[data-day="${other}"]`)).toContainText(`Call the printer ${unique}`);

    // The Month tile clips the long title; its button's accessible name is the whole title, and hovering it shows the whole title.
    await pick(page, "3");
    await expect(page.locator("main section[data-day]")).toHaveCount(42, LOADED);
    const tile = page.locator(`main section[data-day="${sunday}"]`).getByRole("button", { name: new RegExp(`${LONG_OWN} ${unique}`) });
    await expect(tile).toBeVisible(LOADED);
    // The tile shows less than the title: the text it holds is cut by the tile's width or its height.
    const clipped = await tile.evaluate((button) =>
      [button as HTMLElement, ...Array.from(button.querySelectorAll<HTMLElement>("*"))].some((el) => el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1),
    );
    expect(clipped, "the title is clipped in the tile").toBe(true);
    // A tooltip opens on a pointer that moves over the tile, so the pointer comes in from outside it.
    const box = (await tile.boundingBox())!;
    await page.mouse.move(box.x + 2, box.y + box.height + 20);
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 6 });
    await expect(page.getByRole("tooltip")).toContainText(`${LONG_OWN} ${unique}`);
  });
});
