// The Timeline view of the calendar page (design 7.7): at a wide window, lanes of items with their details on focus; at a narrow
// one, the same items as a list by week. Never wider than the window, and no accessibility violations either way. It has a fresh
// demo server of its own.
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { momentAt } from "./clock";
import { test } from "./test";
import { FIRST_SCREEN } from "./journey-helpers";

const SIZES = [
  { width: 1280, height: 900, mode: "wide" },
  { width: 900, height: 900, mode: null },
  // On a phone the window has no side menu (a bar at the bottom instead), so the timeline has all the width: the two weeks the
  // test server shows (`ui.schedule.timeline_range`) fit down to a phone's narrowest, where the list by week takes over.
  { width: 320, height: 700, mode: "list" },
];

/** A long title with no break in it, made here so no outside text is written out. */
const LONG = "Quarterly".repeat(12);

async function seed(page: Page): Promise<string> {
  // Signed in first, so the requests below carry the session.
  await page.goto("?token=e2e-token");
  const today = ((await (await page.request.get("api/schedule")).json()) as { today: string }).today;
  for (const [what, time] of [
    [LONG, "09:30"],
    ["Walk through the proofs", "14:00"],
    ["Walk through the index", "14:00"],
    ["Pick up the print order", null],
  ] as const) {
    const made = await page.request.post("api/calendar/meetings", { data: { what, day: today, time } });
    expect(made.ok()).toBe(true);
  }
  return today;
}

async function open(page: Page) {
  await page.goto("?token=e2e-token");
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(FIRST_SCREEN);
  await page.evaluate(() => {
    window.location.hash = "schedule";
  });
  await expect(page.getByRole("main").getByRole("heading", { level: 1, name: "Schedule" })).toBeVisible();
  await expect(page.locator("main [data-skeleton]")).toHaveCount(0, { timeout: 15_000 });
  await page.getByRole("tab", { name: "Timeline" }).click();
  await expect(page.locator("main [data-timeline]")).toBeVisible();
  await expect(page.locator("main [data-skeleton]")).toHaveCount(0);
}

test.describe("the timeline", () => {
  for (const size of SIZES) {
    test(`at ${size.width}px the timeline never scrolls sideways and has no accessibility violations`, async ({ page }) => {
      await page.setViewportSize({ width: size.width, height: size.height });
      await seed(page);
      await open(page);
      const frame = page.locator("main [data-timeline]");
      if (size.mode) await expect(frame).toHaveAttribute("data-mode", size.mode);
      // The seeded entries are on the page in either layout.
      await expect(page.getByRole("button", { name: /Walk through the proofs/ }).first()).toBeAttached();
      const found = await page.evaluate(() => ({
        window: window.innerWidth,
        page: document.documentElement.scrollWidth,
        body: document.body.scrollWidth,
        main: (document.querySelector("main") as HTMLElement).scrollWidth,
        frame: (document.querySelector("main [data-timeline]") as HTMLElement).scrollWidth,
      }));
      expect(found.page).toBeLessThanOrEqual(found.window);
      expect(found.body).toBeLessThanOrEqual(found.window);
      expect(found.main).toBeLessThanOrEqual(found.window);
      expect(found.frame).toBeLessThanOrEqual(found.window);
      const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
      expect(results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
    });
  }

  test("in a wide window an item's details show on focus and Enter opens a calendar entry's details", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await seed(page);
    await open(page);
    const proofs = page.getByRole("button", { name: /^Calendar entry: Walk through the proofs[.\s]/ }).first();
    await proofs.focus();
    await expect(page.locator("main [data-timeline-details]")).toContainText("Walk through the proofs");
    // Two entries at the same time are both there, one above the other, and neither covers the other.
    const index = page.getByRole("button", { name: /^Calendar entry: Walk through the index[.\s]/ }).first();
    const [a, b] = [await proofs.boundingBox(), await index.boundingBox()];
    expect(a && b && (a.y + a.height <= b.y || b.y + b.height <= a.y)).toBe(true);
    await page.keyboard.press("Enter");
    await expect(page.getByRole("complementary", { name: "Walk through the proofs" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(proofs).toBeFocused();
  });

  test("the range can be picked and is remembered, and the list by week names each week", async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 700 });
    await seed(page);
    await open(page);
    // The span is chosen in the date heading's own menu.
    const span = page.getByRole("main").getByRole("heading", { level: 2 }).getByRole("button");
    await span.click();
    await page.getByRole("menuitemradio", { name: "2 weeks" }).click();
    await span.click();
    await expect(page.getByRole("menuitemradio", { name: "2 weeks" })).toHaveAttribute("aria-checked", "true");
    await page.keyboard.press("Escape");
    await expect(page.locator("main [data-week-list] h3").first()).toContainText("Week of");
    await page.reload();
    await page.evaluate(() => {
      window.location.hash = "schedule";
    });
    await span.click();
    await expect(page.getByRole("menuitemradio", { name: "2 weeks" })).toHaveAttribute("aria-checked", "true");
  });

  test("a mark on one day carries its date, and the Today label does not cover any date", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await seed(page);
    await open(page);
    await expect(page.locator("main [data-timeline] [class*='pointDate']").first()).toBeVisible();
    const found = await page.evaluate(() => {
      const label = document.querySelector("main [data-timeline] [class*='todayLabel']")!.getBoundingClientRect();
      const dates = Array.from(document.querySelectorAll("main [data-timeline] [class*='dayCell'], main [data-timeline] [class*='weekCell']"));
      return dates.filter((el) => {
        const range = document.createRange();
        range.selectNodeContents(el);
        const box = range.getBoundingClientRect();
        return box.width > 0 && box.left < label.right && box.right > label.left && box.top < label.bottom && box.bottom > label.top;
      }).length;
    });
    expect(found).toBe(0);
  });

  test("a long range and a short one both show their title and dates at 1280, 390 and 320 wide, measured visible", async ({ page }) => {
    const today = await seed(page);
    const at = (n: number) => new Date(Date.parse(`${today}T12:00:00Z`) + n * 86_400_000).toISOString().slice(0, 10);
    // The lanes the server gives, with a long range (a week) and a short one (two days) added to the first lane.
    await page.route("**/api/schedule/timeline*", async (route) => {
      const body = await (await route.fetch()).json();
      const lane = body.lanes.find((l: { items: unknown[] }) => l.items.length > 0) ?? body.lanes[0];
      const range = (id: string, title: string, start: string, end: string) => ({ kind: "target", id, title, start, end, state: "open", owners: [], detail: null, entry: null });
      lane.items.push(range("long-range", "Build week for the fair", at(2), at(8)), range("short-range", "Fitting days", at(3), at(4)));
      await route.fulfill({ json: body });
    });
    for (const size of [{ width: 1280 }, { width: 390 }, { width: 320 }]) {
      await page.setViewportSize({ width: size.width, height: 900 });
      await open(page);
      // At 1280 and 390 the weeks fit and the ranges are drawn on lanes; at 320 the same items are the list by week.
      const mode = (await page.locator("main [data-timeline]").getAttribute("data-mode")) as "wide" | "list";
      expect(mode).toBe(size.width === 320 ? "list" : "wide");
      for (const [title, from, to] of [["Build week for the fair", at(2), at(8)], ["Fitting days", at(3), at(4)]] as const) {
        const button = page.getByRole("button", { name: new RegExp(title) }).first();
        await button.scrollIntoViewIfNeeded();
        // Each item is measured in the form it is drawn in: a mark on a lane, or a row of the list.
        await expect(button.locator("[data-range-label], [class*='rowTitle']").first()).toBeVisible();
        const onLane = mode === "wide" && (await button.locator("[data-range-label]").count()) > 0;
        const text = onLane ? button.locator("[data-range-label] [class*='pointTitle']") : button.locator("[class*='rowTitle']");
        await expect(text).toBeVisible();
        // The words are measured on screen: inside the window, with a width and a height (a title too long for its room ends in an ellipsis and is whole in the details).
        const box = await text.boundingBox();
        expect(box && box.width > 20 && box.height > 8 && box.x >= 0 && box.x + box.width <= size.width, `${title} at ${size.width}: ${JSON.stringify(box)}`).toBe(true);
        // Each range says its own start and end, in the words the screen uses (the browser's own month and day names).
        const days = await page.evaluate(([a, b, year]) => {
          const day = (iso: string) => new Intl.DateTimeFormat(undefined, { timeZone: "UTC", month: "short", day: "numeric" }).format(new Date(`${iso}T00:00:00Z`));
          const week = (iso: string) => new Intl.DateTimeFormat(undefined, { timeZone: "UTC", weekday: "short" }).format(new Date(`${iso}T00:00:00Z`));
          // The range says its year once, after its end, when it isn't this one.
          const end = Number(b.slice(0, 4)) === Number(year) ? day(b) : `${day(b)}, ${b.slice(0, 4)}`;
          return { lane: `${day(a)} to ${end}`, list: `${week(a)} ${day(a)} to ${end}` };
        }, [from, to, momentAt.slice(0, 4)]);
        if (onLane) {
          const date = button.locator("[data-range-label] [class*='pointDate']");
          await expect(date).toBeVisible();
          await expect(date).toHaveText(days.lane);
          // The date's own words are measured: inside the box that clips them and inside the window.
          const seen = await date.evaluate((el) => {
            const range = document.createRange();
            range.selectNodeContents(el);
            const text = range.getBoundingClientRect();
            let clip: Element | null = el.parentElement;
            while (clip && clip !== document.body && !/(hidden|auto|scroll|clip)/.test(getComputedStyle(clip).overflowX)) clip = clip.parentElement;
            const frame = (clip ?? document.documentElement).getBoundingClientRect();
            return { width: text.width, height: text.height, inClip: text.left >= frame.left - 0.5 && text.right <= frame.right + 0.5 && text.top >= frame.top - 0.5 && text.bottom <= frame.bottom + 0.5, inWindow: text.left >= 0 && text.right <= window.innerWidth };
          });
          expect(seen.width > 10 && seen.height > 5 && seen.inClip && seen.inWindow, `${title} date at ${size.width}: ${JSON.stringify(seen)}`).toBe(true);
        } else {
          await expect(button.locator("[class*='rowDay']")).toHaveText(days.list);
        }
      }
      const sideways = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
      expect(sideways).toBe(false);
    }
  });

  test("a person whose only busy side has a dozen things in ten weeks sees them on the weeks, each title readable (S-3128)", async ({ page }, info) => {
    await seed(page);
    await page.route("**/api/schedule/timeline*", async (route) => {
      const body = await (await route.fetch()).json();
      const at = (n: number) => new Date(Date.parse(`${body.today}T12:00:00Z`) + n * 86_400_000).toISOString().slice(0, 10);
      const things = [
        [0, "Parcel: three signed novels by one author"],
        [0, "Parcel: a leather edition of the war novel, signed"],
        [1, "The seller has three working days to answer your request, and the shop steps in if it isn't resolved"],
        [2, "Pay the cabin maintenance"],
        [4, "About 1,700 reward points are estimated to expire"],
        [5, "Leave for the coast"],
        [6, "The case for three signed novels is on hold, and the shop will send an update"],
        [9, "Parcel: winter coat"],
        [12, "The live channel subscription ends"],
        [13, "The second of four payments is due, taken by itself"],
        [29, "The third of four payments is due"],
        [45, "The last of four payments is due"],
      ].map(([n, title], i) => ({ kind: "target", id: `made-${i}`, title, start: at(n as number), end: at(n as number), state: "open", owners: [], detail: null, entry: null }));
      await route.fulfill({ json: { ...body, first: at(-1), last: at(68), days: 70, lanes: [{ ...body.lanes[0], items: things }, ...body.lanes.slice(1).map((l: object) => ({ ...l, items: [] }))] } });
    });
    for (const width of [1728, 1440, 1280]) {
      await page.setViewportSize({ width, height: 1000 });
      await open(page);
      const lanes = page.locator("main [data-timeline] [data-axis]");
      await expect(lanes, `the weeks at ${width}`).toBeVisible();
      await expect(page.locator("main [data-week-counts]")).toHaveCount(0);
      const titles = page.locator("main [data-timeline] [data-lane] [class*='pointTitle']");
      await expect(titles).toHaveCount(12);
      const boxes = await titles.evaluateAll((all) => all.map((el) => el.getBoundingClientRect()).map((b) => ({ x: b.x, right: b.right, y: b.y, bottom: b.bottom })));
      for (const [i, b] of boxes.entries()) {
        expect(b.right - b.x, `title ${i} at ${width}`).toBeGreaterThan(60);
        expect(b.right, `title ${i} at ${width}`).toBeLessThanOrEqual(width);
        for (const other of boxes.slice(i + 1)) expect(b.right <= other.x || other.right <= b.x || b.bottom <= other.y || other.bottom <= b.y, `two titles meet at ${width}`).toBe(true);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
      await page.screenshot({ path: info.outputPath(`one-side-${width}.png`) });
    }
  });

  // One side with 41 things between two ordinary ones, all made up: payments and deadlines, lunches, parcels that have arrived, work that is
  // done. Most of them stand in two weeks, so no lane has the rows for them.
  async function busySide(page: Page) {
    await page.route("**/api/schedule/timeline*", async (route) => {
      const url = new URL(route.request().url());
      url.searchParams.set("range", "ten_weeks");
      const body = await (await route.fetch({ url: url.toString() })).json();
      const at = (n: number) => new Date(Date.parse(`${body.today}T12:00:00Z`) + n * 86_400_000).toISOString().slice(0, 10);
      const held = body.lanes.flatMap((l: { items: { entry: { own?: boolean } | null }[] }) => l.items).find((i: { entry: { own?: boolean } | null }) => i.entry?.own)!.entry;
      type Made = { title: string; short?: string; kind: string; n: number; must?: boolean; state?: string; entry?: object };
      const thing = (m: Made, i: number) => {
        const day = at(m.n);
        const entry = m.kind === "entry" ? { ...held, title: m.title, entry: `made-${i}`, snapshot: `made-${i}`, start: day, begins: day, ends: day, all_day: true, ...m.entry } : null;
        return { kind: m.kind, id: `made-${i}`, title: m.title, short: m.short ?? m.title, must: m.must ?? false, start: day, end: day, state: m.state ?? "open", owners: [], detail: m.kind === "fact" ? "deadline" : null, entry };
      };
      const parcel = { kind: "delivery", delivery: { status: "arrived", dated: true, carrier: null, track_url: null } };
      const everyday: Made[] = [
        { title: "Glass Orchard $42.50", kind: "entry", n: 3, must: true },
        { title: "The refund for Glass Orchard ends on that Friday.", short: "Glass Orchard refund ends", kind: "fact", n: 5, must: true },
        { title: "Pay the cabin maintenance", kind: "todo", n: 9, must: true },
        { title: "Send the lantern pictures", kind: "promise", n: 2 },
        { title: "Fair opens", kind: "target", n: 24 },
        { title: "Pay the deposit", kind: "todo", n: 0, must: true, state: "overdue" },
        ...["Seeds", "Winter coat", "Two signed novels", "Lamp parts", "Tea tins", "Garden gloves", "Frame for the map", "Paper"].map((title, k) => ({ title, kind: "entry", n: k % 4, entry: parcel })),
        ...["Booked the hall", "Returned the ladder", "Wrote to the printer"].map((title, k) => ({ title, kind: "todo", n: k, state: "done" })),
        ...["Lunch with the choir", "Swim", "Ferry to the island", "Book club", "Dentist", "Market stall", "Piano lesson", "Walk the ridge"].map((title, k) => ({ title, kind: "entry", n: k })),
        ...["Oil the gate", "Order the lamp oil", "Call the framer", "Sort the seed drawer", "Return the library books", "Pack for the coast", "Water the ferns", "Mend the blue kite"].map((title, k) => ({ title, kind: "todo", n: k })),
        ...["Autumn fair planning", "Chimney sweep", "Choir practice", "Boat inspection", "Family lunch", "Repair class", "Concert", "Garden visit"].map((title, k) => ({ title, kind: "entry", n: 15 + k * 5 })),
      ];
      expect(everyday).toHaveLength(41);
      const lane = (name: string, made: Made[], from: number) => ({ ...body.lanes[0], project: `PRJ-made-${from}`, name, parent: null, parent_name: null, depth: 0, items: made.map((m, i) => thing(m, from + i)) });
      const work: Made[] = [{ title: "Review the draft plan", kind: "todo", n: 4 }, { title: "Quarter plan is due", kind: "target", n: 18, must: true }];
      const club: Made[] = [{ title: "Garden club meets", kind: "entry", n: 6 }, { title: "Plant swap", kind: "entry", n: 33 }];
      await route.fulfill({ json: { ...body, clashes: [], lanes: [lane("Lighthouse studio", work, 100), lane("Everyday", everyday, 200), lane("Garden club", club, 300)] } });
    });
  }

  for (const width of [1280, 1440]) {
    test(`S-3102: a side with 41 things keeps its lane between two others, a week's count opens that week there, and the details stay inside the window, at ${width}px`, async ({ page }, info) => {
      await page.setViewportSize({ width, height: 800 });
      await seed(page);
      await busySide(page);
      await open(page);
      const lanes = page.locator("main [data-timeline] [data-lane]");
      // The lane is where its side stands, on the weeks, and nothing of it is drawn anywhere else.
      await expect(lanes.locator("h3")).toHaveText(["Lighthouse studio", "Everyday", "Garden club"]);
      const busy = lanes.nth(1);
      const tops = await lanes.evaluateAll((all) => all.map((l) => l.getBoundingClientRect().top));
      expect([...tops].sort((a, b) => a - b)).toEqual(tops);
      const counts = busy.locator("[data-week-count]");
      const total = await counts.evaluateAll((all) => all.reduce((n, b) => n + parseInt(b.textContent ?? "0", 10), 0));
      expect(total).toBe(41);
      // Each count stands under its own week's date.
      const axis = await page.locator("main [data-axis] [class*='weekCell']").evaluateAll((all) => all.map((c) => c.getBoundingClientRect().left));
      const first = await counts.first().boundingBox();
      expect(Math.abs(first!.x - axis[0])).toBeLessThanOrEqual(6);
      // No words of a count are cut inside a word or leave its button.
      const out = await counts.evaluateAll((all) => all.filter((b) => b.scrollWidth > b.clientWidth + 1 || [...b.children].some((c) => c.getBoundingClientRect().right > b.getBoundingClientRect().right + 0.5)).map((b) => b.textContent));
      expect(out).toEqual([]);
      await page.screenshot({ path: info.outputPath(`busy-closed-${width}.png`) });
      // No week's date is cut off by the next one's.
      expect(await page.locator("main [data-axis] [class*='weekCell']").evaluateAll((all) => all.filter((c) => c.scrollWidth > c.clientWidth + 1).map((c) => c.textContent))).toEqual([]);

      // The week opens there by the keyboard, under its count and above the next lane, with what matters most first.
      const count = counts.first();
      await count.focus();
      await page.keyboard.press("Enter");
      const opened = busy.locator("[data-week-open]");
      await expect(opened).toBeVisible();
      await expect(count).toHaveAttribute("aria-expanded", "true");
      const places = await page.evaluate(() => {
        const box = (sel: string) => document.querySelector(sel)!.getBoundingClientRect();
        const next = document.querySelectorAll("main [data-timeline] [data-lane]")[2].getBoundingClientRect();
        return { count: box("[data-week-count]").bottom, opened: box("[data-week-open]"), next: next.top };
      });
      expect(places.opened.top).toBeGreaterThanOrEqual(places.count);
      expect(places.opened.bottom).toBeLessThanOrEqual(places.next);
      const rows = opened.locator("[data-item-key]");
      await expect(rows).toHaveCount(parseInt((await count.textContent())!, 10));
      await expect(rows.first()).toContainText("Pay the deposit");
      await expect(rows.last()).toContainText(/Booked the hall|Returned the ladder|Wrote to the printer|Seeds|Winter coat|Two signed novels|Lamp parts|Tea tins|Garden gloves|Frame for the map|Paper/);
      await page.keyboard.press("Tab");
      await expect(rows.first()).toBeFocused();
      const panel = page.locator("main [data-timeline-panel]");
      await expect(panel).toContainText("Pay the deposit");
      await page.screenshot({ path: info.outputPath(`busy-open-${width}.png`) });

      // The last lane pointed at, with the page scrolled to it: the details are beside it and whole inside the window.
      const last = lanes.nth(2).locator("[data-item-key]").first();
      await last.scrollIntoViewIfNeeded();
      await last.hover();
      await expect(panel).toContainText("Garden club meets");
      const seen = await panel.evaluate((el) => {
        const details = el.querySelector("[data-timeline-details]")!.getBoundingClientRect();
        const lane = document.querySelectorAll("main [data-timeline] [data-lane]")[2].getBoundingClientRect();
        return { top: details.top, bottom: details.bottom, left: details.left, right: details.right, laneRight: lane.right, height: window.innerHeight, width: window.innerWidth };
      });
      expect(seen.top).toBeGreaterThanOrEqual(0);
      expect(seen.bottom).toBeLessThanOrEqual(seen.height);
      expect(seen.right).toBeLessThanOrEqual(seen.width);
      expect(seen.left, "beside the lanes, never under them").toBeGreaterThanOrEqual(seen.laneRight);
      await page.screenshot({ path: info.outputPath(`busy-last-lane-${width}.png`) });

      // An entry pressed shows all of its own in that same panel, and Escape gives the cursor back to it.
      await last.click();
      await expect(page.getByRole("complementary", { name: "Garden club meets" })).toBeVisible();
      await expect(page.getByRole("complementary", { name: "Garden club meets" })).toBeInViewport({ ratio: 0.99 });
      await expect(page.getByRole("dialog")).toHaveCount(0);
      await page.screenshot({ path: info.outputPath(`busy-chosen-${width}.png`) });
      await page.keyboard.press("Escape");
      await expect(last).toBeFocused();
      await expect(opened).toBeVisible();

      // Read from the page's top, where the header is over no row.
      await page.evaluate(() => window.scrollTo(0, 0));
      const results = await new AxeBuilder({ page }).include("main").withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
      expect(results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
      expect(await page.evaluate(() => [document.documentElement, document.body, document.querySelector("main")!].map((el) => el.scrollWidth - window.innerWidth).every((over) => over <= 0))).toBe(true);

      // Escape in the week closes it and the cursor is back on its count; a second press of a count does the same.
      await rows.nth(3).focus();
      await page.keyboard.press("Escape");
      await expect(opened).toHaveCount(0);
      await expect(count).toBeFocused();
      await page.keyboard.press("Enter");
      await expect(opened).toBeVisible();
      await page.keyboard.press("Enter");
      await expect(opened).toHaveCount(0);
      await expect(count).toBeFocused();

      // The same in the dark.
      await page.emulateMedia({ colorScheme: "dark" });
      await page.keyboard.press("Enter");
      await page.keyboard.press("Tab");
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.screenshot({ path: info.outputPath(`busy-open-dark-${width}.png`) });
      await page.screenshot({ path: info.outputPath(`busy-open-dark-full-${width}.png`), fullPage: true });
    });
  }

  test("S-3102: in a window too narrow for the panel an item's details are a card by it, inside the window, and the narrowest keeps the list by week", async ({ page }, info) => {
    await seed(page);
    await page.setViewportSize({ width: 900, height: 800 });
    await open(page);
    const frame = page.locator("main [data-timeline]");
    await expect(frame).toHaveAttribute("data-mode", "wide");
    await expect(page.locator("main [data-timeline-panel]")).toHaveCount(0);
    const item = page.getByRole("button", { name: /^Calendar entry: Walk through the index[.\s]/ }).first();
    await item.scrollIntoViewIfNeeded();
    await item.hover();
    const card = page.locator("main [data-timeline-card]");
    await expect(card).toContainText("Walk through the index");
    await expect(card).toBeInViewport({ ratio: 0.99 });
    const [a, b] = [await item.boundingBox(), await card.boundingBox()];
    expect(a!.x + a!.width <= b!.x || b!.x + b!.width <= a!.x || a!.y + a!.height <= b!.y || b!.y + b!.height <= a!.y, "the card covers its item").toBe(true);
    await page.screenshot({ path: info.outputPath("card-900.png") });
    // The pointer can cross to the card, which goes with Escape.
    await card.hover();
    await expect(card).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(card).toHaveCount(0);

    await busySide(page);
    await page.setViewportSize({ width: 390, height: 800 });
    await open(page);
    await expect(frame).toHaveAttribute("data-mode", "list");
    await expect(page.locator("main [data-week-list] [data-item-key]")).toHaveCount(45);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    await page.screenshot({ path: info.outputPath("busy-390.png") });
    await page.locator("main [data-week-list]").scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath("busy-390-full.png"), fullPage: true });
    await page.emulateMedia({ colorScheme: "dark" });
    await page.screenshot({ path: info.outputPath("busy-390-dark.png"), fullPage: true });
  });

  test("S-3208: each kind has its own shape, no two alike without their color, and a saved day's short title is what its lane shows", async ({ page }, info) => {
    await page.setViewportSize({ width: 1440, height: 800 });
    await seed(page);
    await page.route("**/api/schedule/timeline*", async (route) => {
      const body = await (await route.fetch()).json();
      const at = (n: number) => new Date(Date.parse(`${body.today}T12:00:00Z`) + n * 86_400_000).toISOString().slice(0, 10);
      const held = body.lanes.flatMap((l: { items: { entry: { own?: boolean } | null }[] }) => l.items).find((i: { entry: { own?: boolean } | null }) => i.entry?.own)!.entry;
      const made = (["entry", "todo", "promise", "target", "fact", "todo", "todo"] as const).map((kind, i) => ({
        kind, id: `made-${i}`, title: kind === "fact" ? "The refund for Glass Orchard ends on that Friday." : `Thing ${i}`, short: kind === "fact" ? "Glass Orchard refund ends" : `Thing ${i}`, must: false,
        start: at(i), end: at(i), state: i === 5 ? "overdue" : i === 6 ? "done" : "open", owners: [], detail: kind === "fact" ? "deadline" : i === 5 ? at(-3) : null, entry: kind === "entry" ? held : null,
      }));
      await route.fulfill({ json: { ...body, clashes: [], lanes: [{ ...body.lanes[0], items: made }] } });
    });
    await open(page);
    const marks = page.locator("main [data-item-key] [data-shape]");
    await expect(marks).toHaveCount(7);
    const shapes = await marks.evaluateAll((all) => all.map((m) => m.getAttribute("data-shape")!));
    expect([...shapes].sort()).toEqual(["done", "entry", "late", "promise", "saved", "target", "todo"]);
    // What is drawn, with every color taken away: its corners, its turn, what is filled and the drawing inside it.
    const looks = await marks.evaluateAll((all) =>
      all.map((m) => {
        const c = getComputedStyle(m);
        return [c.borderRadius, c.transform, c.borderTopWidth, c.backgroundColor === "rgba(0, 0, 0, 0)", m.innerHTML].join("|");
      }),
    );
    expect(new Set(looks).size).toBe(7);
    const key = await page.locator("main [data-timeline] ul[aria-label='Key'] [data-shape]").evaluateAll((all) => all.map((m) => m.getAttribute("data-shape")!));
    expect(new Set(key.filter((k) => k !== "off"))).toEqual(new Set(shapes));
    await expect(page.locator("main [data-item-key][data-kind='fact'] [class*='pointTitle']")).toHaveText("Glass Orchard refund ends");
    await expect(page.getByRole("button", { name: /The refund for Glass Orchard ends on that Friday\./ })).toBeVisible();
    await page.locator("main [data-timeline]").screenshot({ path: info.outputPath("marks-light.png") });
    await page.emulateMedia({ colorScheme: "dark" });
    await page.locator("main [data-timeline]").screenshot({ path: info.outputPath("marks-dark.png") });
  });

  test("every lane's name is shown whole beside its lane, and the key says what is drawn in plain words", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await seed(page);
    await open(page);
    const cut = await page.evaluate(() =>
      Array.from(document.querySelectorAll<HTMLElement>("main [data-timeline] [class*='laneName']"))
        .filter((el) => el.scrollHeight > el.clientHeight + 1 || (el.firstElementChild as HTMLElement | null)?.scrollHeight! > (el.firstElementChild as HTMLElement).clientHeight + 1)
        .map((el) => el.textContent),
    );
    expect(cut).toEqual([]);
    const key = page.locator("main [data-timeline] ul[aria-label='Key']");
    await expect(key).toBeVisible();
    expect((await key.textContent()) ?? "").not.toMatch(/hatched|named in the details/);
  });

  test("S-1650: a to-do's mark is an open ring with nothing inside it, on the lanes and in the key, since the mark is no box to tick", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const today = await seed(page);
    const me = ((await (await page.request.get("api/me")).json()) as { person: string }).person;
    expect((await page.request.post("api/todos", { data: { text: "Send the lantern list", when: today, owners: [me] } })).ok()).toBe(true);
    await open(page);
    await expect(page.locator('main [data-timeline] [data-shape="todo"]').first()).toBeAttached();
    const inside = await page.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>('main [data-timeline] [data-shape="todo"]')).map((m) => getComputedStyle(m, "::after").content));
    expect(inside.length).toBeGreaterThan(0);
    for (const content of inside) expect(content, "nothing drawn inside the ring").toBe("none");
  });
  test("S-1650: a Timeline label whose title fits on one line beside its mark is one line, at 1440 and at 1024", async ({ page }) => {
    await page.goto("?token=e2e-token");
    const today = ((await (await page.request.get("api/schedule")).json()) as { today: string }).today;
    const titles = ["Team huddle", "Venue walk-through", "Budget check-in"];
    for (const what of titles) expect((await page.request.post("api/calendar/meetings", { data: { what, day: today, time: "10:00" } })).ok()).toBe(true);
    for (const width of [1440, 1024]) {
      await page.setViewportSize({ width, height: 900 });
      await open(page);
      await expect(page.locator("main [data-timeline]")).toHaveAttribute("data-mode", "wide");
      const found = await page.evaluate((names) =>
        Array.from(document.querySelectorAll<HTMLElement>("main [data-timeline] [data-item-key] [class*='pointTitle']"))
          .filter((el) => names.includes(el.textContent ?? ""))
          .map((el) => ({ text: el.textContent, height: el.getBoundingClientRect().height, line: parseFloat(getComputedStyle(el).lineHeight), width: el.getBoundingClientRect().width })),
      titles);
      expect([...new Set(found.map((f) => f.text))].sort(), `the seeded titles are on the lanes at ${width}`).toEqual([...titles].sort());
      for (const f of found) expect(f.height, `${f.text} at ${width}: one line (${f.width}px wide)`).toBeLessThanOrEqual(f.line * 1.5);
    }
  });
});
