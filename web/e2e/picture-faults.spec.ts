// Faults seen on pictures of the app that only a browser can show: a refused save told out of sight (S-2123), the Schedule's views
// drawn over each other on a phone (S-2123), a note cut off at its box's edge (S-2123), an address cut in its middle, words and marks
// out of line, and a separator left at the end of a line (S-2124). What the screens show is answered here, so nothing depends on
// what the shared server holds or changes it. What was measured is printed.
import { expect, type Locator, type Page } from "@playwright/test";
import { serverDay, test } from "./test";
import { openScreen } from "./open-screen";
import type { S } from "../src/lib/api";

const LOADED = { timeout: 20_000 };
const measured = (what: string, value: unknown) => console.log(`measured ${what}: ${JSON.stringify(value)}`);

const PERSONAL = "PRJ-own";
const STUDIO = "PRJ-studio";
const SIDES = {
  business: true,
  name: "Avery",
  personal: PERSONAL,
  sides: [
    { project: STUDIO, kind: "business", name: "Harbor Studio", removable: true, filed: 0 },
    { project: "PRJ-print", kind: "business", name: "Garden Print", removable: true, filed: 0 },
  ],
  chosen: null,
};
const ADDRESS = "anna.sample@example.com";
const LONG_ADDRESS = "avery.lane.home@mail.partner.example.com";

const line = (over: Partial<S["QueueLineView"]>) => ({ group: "risk", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over });

/** Today as the pictures had it: a clash of two meetings, their places and sides, mail with its senders' addresses, and setup half done. */
async function serveToday(page: Page, day: string) {
  const at = (time: string) => `${day}T${time}:00`;
  const event = (n: number, title: string, from: string, to: string, where: string, side: string) => ({ snapshot: `EV-${n}`, source: "cal", title, start: at(from), end: at(to), all_day: false, cancelled: false, days: [day], where, side, agenda: [], views: [] });
  const mail = (n: number, title: string, sender: string, address: string) => ({ snapshot: `ML-${n}`, source: "inbox", title, received: at("09:00"), sender, sender_address: address, sender_known: false, sides: [n % 2 ? PERSONAL : STUDIO], unread: false, also_in: [], version: 1 });
  const step = (id: string, done: boolean) => ({ id, label: "", done, skipped: false, counted: true });
  const answers: Record<string, unknown> = {
    "setup/business": SIDES,
    "today/queue": [
      line({ key: "clash:a:b", kind: "clash", text: "Venue walk-through", other: "Budget check-in", event_page: `EV-1@${at("14:15")}`, other_event_page: `EV-2@${at("14:45")}`, starts: at("14:15"), ends: at("14:45"), other_starts: at("14:45"), other_ends: at("15:15"), place: "Room 4", other_place: "Room 2", source_name: "avery.lane@example.com", other_source_name: LONG_ADDRESS, state: "travel", minutes: 0, travel_minutes: 30, side: PERSONAL, due: day }),
    ],
    "today/agenda": [event(1, "Venue walk-through", "14:15", "14:45", "Room 4", PERSONAL), event(2, "Budget check-in", "14:45", "15:15", "Room 2", PERSONAL), event(3, "Market with Sam", "17:00", "18:00", "Harbor Square", STUDIO)],
    "today/arrived": { items: [mail(1, "Thanks", "Anna Sample", ADDRESS), mail(2, "Question for account 1", "Pat Sample", "pat.sample@partner.example.com"), mail(3, "Venue list", "Robin Placeholder", LONG_ADDRESS)], left_out: 0, set_aside: 0 },
    "handled/work/new": { new: 0 },
    setup: { steps: [step("you", true), step("mail", true), step("ai", false), step("backup", false)], finished: false, total: 4, settled: 2, local: true, walkthrough: false },
  };
  for (const [path, json] of Object.entries(answers)) await page.route(new RegExp(`/api/${path}(\\?.*)?$`), (route) => (route.request().method() === "GET" ? route.fulfill({ json }) : route.fallback()));
}

/** Each line box of the words of an element that match, top to bottom: how an address or a phrase was broken. */
const linesOf = (at: Locator, words: string) =>
  at.evaluate((root, said) => {
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let all = "";
    const chars: { node: Node; at: number }[] = [];
    for (let node = walk.nextNode(); node; node = walk.nextNode()) for (let i = 0; i < (node.textContent ?? "").length; i++) (all += node.textContent![i]), chars.push({ node, at: i });
    const from = all.indexOf(said);
    if (from < 0) return [];
    const lines: string[] = [];
    let last: number | null = null;
    for (const c of chars.slice(from, from + said.length)) {
      const range = document.createRange();
      range.setStart(c.node, c.at);
      range.setEnd(c.node, c.at + 1);
      const middle = range.getBoundingClientRect().top + range.getBoundingClientRect().height / 2;
      if (last === null || Math.abs(middle - last) > 6) lines.push("");
      last = middle;
      lines[lines.length - 1] += c.node.textContent![c.at];
    }
    return lines;
  }, words);

/** The lines under an element that end in a separator: the "·" is the last thing drawn on its line though words follow it on the next. */
const endInSeparator = (at: Locator) =>
  at.evaluate((root) => {
    const found: string[] = [];
    const chars: { text: string; middle: number; block: Element | null }[] = [];
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let node = walk.nextNode(); node; node = walk.nextNode()) {
      const holder = node.parentElement!;
      if (holder.closest(".sr, [aria-hidden='true']")) continue;
      for (let i = 0; i < node.textContent!.length; i++) {
        if (/\s/.test(node.textContent![i])) continue;
        const range = document.createRange();
        range.setStart(node, i);
        range.setEnd(node, i + 1);
        const box = range.getBoundingClientRect();
        if (box.width > 0) chars.push({ text: node.textContent![i], middle: box.top + box.height / 2, block: holder.closest("li, p, div, td, th, h1, h2, h3") });
      }
    }
    chars.forEach((c, i) => {
      const next = chars[i + 1];
      if (c.text === "·" && next && next.block === c.block && next.middle - c.middle > 6) found.push(chars.slice(Math.max(0, i - 24), i + 1).map((x) => x.text).join(""));
    });
    return found;
  });

test("a refused save at the end of a long form is brought into view, clear of the form's buttons, and again when it is refused again (S-2123)", async ({ page }) => {
  await page.route(/\/api\/setup\/business$/, (route) => route.fulfill({ json: SIDES }));
  await page.route("**/api/**", (route) => (route.request().method() === "GET" ? route.fallback() : route.fulfill({ status: 500, json: { detail: "The app couldn't write to its folder." } })));
  for (const size of [{ width: 1440, height: 700 }, { width: 390, height: 844 }]) {
    await page.setViewportSize(size);
    await openScreen(page, "records/people");
    await page.locator("main [data-row]").first().getByRole("link").first().click();
    await page.getByRole("button", { name: "Edit", exact: true }).click();
    const form = page.getByRole("dialog");
    // The form has settled once the cursor is in its first field.
    await expect(form.locator("input:focus")).toBeVisible(LOADED);
    await form.getByRole("textbox", { name: "Full name" }).fill("Pat Sample-Reed");
    const save = form.getByRole("button", { name: /^Save/ });
    const refusal = form.locator('[role="alert"]', { hasText: "Not saved" });
    const inSight = async () => {
      const told = (await refusal.boundingBox())!;
      const buttons = (await save.boundingBox())!;
      const seen = { top: Math.round(told.y), bottom: Math.round(told.y + told.height), buttons: Math.round(buttons.y), window: size.height };
      // Whether it is what a person sees at its middle: nothing lies over it.
      const clear = await refusal.evaluate((el) => {
        const box = el.getBoundingClientRect();
        const on = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
        return on !== null && el.contains(on);
      });
      return { ...seen, clear };
    };
    await save.click();
    await expect(refusal).toBeVisible(LOADED);
    await expect.poll(async () => (await inSight()).clear, { message: `the refusal is in sight at ${size.width}`, timeout: 4_000 }).toBe(true);
    measured(`the refusal in the person's form at ${size.width}`, await inSight());
    expect.soft((await inSight()).bottom).toBeLessThanOrEqual((await inSight()).buttons);
    // Refused a second time, with the form taken back to its top: it comes into view again.
    await form.getByRole("textbox", { name: "Full name" }).fill("Pat Sample-Reed Two");
    await form.getByRole("textbox", { name: "Full name" }).evaluate((el) => el.scrollIntoView({ block: "center" }));
    await save.click();
    await expect.poll(async () => (await inSight()).clear, { message: `the second refusal is in sight at ${size.width}`, timeout: 4_000 }).toBe(true);
  }
});

test("on a phone the Schedule's views stand side by side, each with its whole word (S-2123)", async ({ page }) => {
  // Two calendars, so the bar holds the Filter button as well.
  await page.route(/\/api\/watch$/, async (route) => {
    const held = (await (await route.fetch()).json()) as S["WatchSourceView"][];
    const calendar = (id: string, label: string) => ({ ...held[0], id, label, enabled: true, reads: ["calendar"] });
    return route.fulfill({ json: [...held, calendar("cal-one", "Work calendar"), calendar("cal-two", "Home calendar")] });
  });
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    for (const view of ["Week", "Day"]) {
      await openScreen(page, "schedule");
      const tabs = page.getByRole("tablist", { name: "View" }).getByRole("tab");
      await tabs.filter({ hasText: view }).click();
      await expect(tabs.filter({ hasText: view })).toHaveAttribute("aria-selected", "true");
      const boxes = await tabs.evaluateAll((all) =>
        all.map((tab) => {
          const range = document.createRange();
          range.selectNodeContents(tab);
          const words = range.getBoundingClientRect();
          return { word: tab.textContent, box: Math.round(tab.getBoundingClientRect().width), left: Math.round(words.left), right: Math.round(words.right), top: Math.round(words.top) };
        }),
      );
      const strip = await page.getByRole("tablist", { name: "View" }).evaluate((el) => ({ width: el.clientWidth, needs: el.scrollWidth, row: Array.from(el.closest("[data-bar-row]")!.children).map((c) => `${c.textContent?.slice(0, 12)} ${Math.round(c.getBoundingClientRect().width)}`) }));
      measured(`the Schedule's views on ${view} at ${width}`, { boxes, strip });
      boxes.slice(1).forEach((b, i) => expect.soft(b.left, `${b.word} starts after ${boxes[i].word} at ${width}`).toBeGreaterThan(boxes[i].right));
      expect.soft(strip.needs, `nothing of the views is scrolled away at ${width}`).toBeLessThanOrEqual(strip.width);
      expect.soft(boxes.at(-1)!.right).toBeLessThanOrEqual(width);
    }
  }
});

test("a to-do's words that are too long say so in full, inside the row (S-2123)", async ({ page }) => {
  for (const width of [390, 320, 1440]) {
    await page.setViewportSize({ width, height: 844 });
    await openScreen(page, "work/open");
    await page.locator("[data-inline-add] input").first().fill("Order the paper ".repeat(60));
    const note = page.locator("[data-inline-add]").getByText(/characters too long/);
    await expect(note).toBeVisible();
    const box = await note.evaluate((el) => {
      const row = el.closest("[data-inline-add]")!.getBoundingClientRect();
      const own = el.getBoundingClientRect();
      return { left: Math.round(own.left), right: Math.round(own.right), lines: Math.round(own.height / parseFloat(getComputedStyle(el).lineHeight)), rowLeft: Math.round(row.left), rowRight: Math.round(row.right) };
    });
    measured(`the too-long note at ${width}`, box);
    expect.soft(box.right, `at ${width}`).toBeLessThanOrEqual(box.rowRight);
    expect.soft(box.left, `at ${width}`).toBeGreaterThanOrEqual(box.rowLeft);
  }
});

test("an address goes to the next line whole when it fits there, and is cut only at the @ or a dot when it doesn't (S-2124)", async ({ page, baseURL }) => {
  await serveToday(page, await serverDay(baseURL));
  await page.setViewportSize({ width: 1440, height: 1000 });
  await openScreen(page, "today");
  const rows = page.locator("[data-came-in]");
  await expect(rows).toHaveCount(3, LOADED);
  const short = await linesOf(rows.nth(0), ADDRESS);
  const long = await linesOf(rows.nth(2), LONG_ADDRESS);
  measured("the addresses in Came in at 1440", { short, long });
  expect.soft(short).toEqual([ADDRESS]);
  for (const part of long.slice(0, -1)) expect.soft(part).toMatch(/[@.]$/);

  await page.locator('[data-queue-line="clash"]').getByText(/^Clash: /).filter({ visible: true }).first().click();
  const panel = page.locator("[data-clash-panel]");
  await expect(panel).toBeVisible(LOADED);
  const own = await linesOf(panel, "avery.lane@example.com");
  const other = await linesOf(panel, LONG_ADDRESS);
  measured("the addresses in the clash panel at 1440", { own, other });
  for (const part of [...own.slice(0, -1), ...other.slice(0, -1)]) expect.soft(part).toMatch(/[@.]$/);
  // Cut in two, it is cut at the "@".
  if (own.length > 1) expect.soft(own).toEqual(["avery.lane@", "example.com"]);
});

test("Today's heading line has no gap in it, and the setup card's button starts where its words do (S-2124)", async ({ page, baseURL }) => {
  await serveToday(page, await serverDay(baseURL));
  for (const width of [1440, 1920, 390]) {
    await page.setViewportSize({ width, height: 1000 });
    await openScreen(page, "today");
    const did = page.locator("[data-what-was-done]").getByRole("link");
    await expect(did).toBeVisible(LOADED);
    const count = page.locator("[data-page-header] strong").first();
    const between = { count: (await count.boundingBox())!, did: (await did.boundingBox())! };
    const beside = Math.abs(between.count.y - between.did.y) < 6;
    const gap = Math.round(between.did.x - between.count.x - between.count.width);
    const button = page.locator("[data-setup-card]").getByRole("button", { name: "Continue setup" });
    const edges = await button.evaluate((el) => {
      const card = el.closest("[data-setup-card]")!;
      const label = card.querySelector("#queue-group-setup")!;
      const range = document.createRange();
      range.selectNodeContents(label);
      return { button: Math.round(el.getBoundingClientRect().left), words: Math.round(range.getBoundingClientRect().left), wraps: el.getBoundingClientRect().top > range.getBoundingClientRect().bottom - 2 };
    });
    measured(`Today's heading line and the setup card at ${width}`, { beside, gap, edges });
    if (beside) expect.soft(gap, `the room before what was done at ${width}`).toBeLessThanOrEqual(16);
    if (edges.wraps) expect.soft(edges.button, `at ${width}`).toBe(edges.words);
    // On a phone the next event has a line of its own, and starts with its words.
    if (width === 390) expect.soft(await page.locator("[data-next-event]").innerText()).not.toMatch(/^\s*·/);
  }
});

test("a side's dot stands clear of its name in a heading of Projects (S-2124)", async ({ page }) => {
  await page.route(/\/api\/setup\/business$/, (route) => route.fulfill({ json: SIDES }));
  await page.route(/\/api\/projects$/, async (route) => {
    const held = (await (await route.fetch()).json()) as S["ProjectView"][];
    const side = (id: string, name: string) => ({ ...held[0], id, name, group: "", parent: null, side: true, completed: false });
    return route.fulfill({ json: [...held, side(STUDIO, "Harbor Studio"), side("PRJ-print", "Garden Print")] });
  });
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page, "records/projects");
    const name = page.locator("table th").getByRole("link", { name: "Harbor Studio" });
    await expect(name).toBeVisible(LOADED);
    const gap = await name.evaluate((el) => {
      const dot = el.closest("th")!.querySelector("[data-mark='side']")!;
      return Math.round(el.getBoundingClientRect().left - dot.getBoundingClientRect().right);
    });
    measured(`the room between a side's dot and its name in Projects at ${width}`, gap);
    expect.soft(gap, `at ${width}`).toBeGreaterThanOrEqual(6);
  }
});

test("no separator is left at the end of a line of Today's schedule or Came in (S-2124)", async ({ page, baseURL }) => {
  await serveToday(page, await serverDay(baseURL));
  for (const width of [1440, 1100, 390, 320]) {
    await page.setViewportSize({ width, height: 1000 });
    await openScreen(page, "today");
    for (const [card, title, rows] of [["Schedule", /schedule/i, "[data-event]"], ["Came in", /^Came in/, "[data-came-in]"]] as const) {
      // In one column the cards are folded to their titles.
      const row = page.locator(`${rows} .tb-meta`).first();
      if (!(await row.isVisible())) await page.getByRole("button", { name: title }).filter({ visible: true }).last().click();
      await expect(row).toBeVisible(LOADED);
      const ends = await endInSeparator(page.locator(`:is(ul, ol):has(> ${rows})`).first());
      measured(`${card} lines that end in a separator at ${width}`, ends);
      expect.soft(ends, `${card} at ${width}`).toEqual([]);
      // A side that goes to a line of its own starts at the line's edge, with nothing left before it.
      const indents = await page.locator(`${rows} .tb-meta`).evaluateAll((all) =>
        all.flatMap((meta) => {
          const mark = meta.querySelector("[data-side-mark]");
          if (!mark || meta.getBoundingClientRect().width === 0) return [];
          const words = document.createRange();
          words.selectNodeContents(meta);
          const box = mark.getBoundingClientRect();
          const before = Array.from(words.getClientRects()).some((r) => r.width > 0 && r.right <= box.left + 1 && r.bottom > box.top + 4 && r.top < box.bottom - 4 && r.left < box.left - 12);
          return before ? [] : [Math.round(box.left - words.getBoundingClientRect().left)];
        }),
      );
      measured(`${card} sides on a line of their own at ${width}, from the edge`, indents);
      expect.soft(indents.every((x) => x === 0), `${card} at ${width}: ${indents.join(", ")}`).toBe(true);
    }
  }
});

test("Add-ons names each of its folds once, and says the app's version and its third-party notices once (S-2124)", async ({ page }) => {
  const feed = { domain: "lists.example.com", address: "lists.example.com/packs.yaml", own: false, removable: true, signed: true, unsigned: false, error: "", notes: [], read_at: "2026-11-10T09:00:00+00:00" };
  await page.route(/\/api\/packs$/, async (route) => {
    const held = (await (await route.fetch()).json()) as S["PacksView"];
    return route.fulfill({ json: { ...held, enabled: true, feeds: [feed] } });
  });
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page, "settings/addons");
    await expect(page.locator("[data-pack-catalog]")).toBeVisible(LOADED);
    // The page's own folds; each add-on's row has a Details of its own.
    const folds = await page.locator("main .more-options > summary").evaluateAll((all) => all.filter((el) => el.checkVisibility() && !el.closest("li")).map((el) => el.textContent ?? ""));
    const said = { version: await page.locator("[data-app-version]").filter({ visible: true }).count(), notices: await page.getByText("Third-party notices", { exact: true }).filter({ visible: true }).count() };
    measured(`the folds and the version of Add-ons at ${width}`, { folds, said });
    expect.soft(new Set(folds).size, `at ${width}: ${folds.join(", ")}`).toBe(folds.length);
    expect.soft(said, `at ${width}`).toEqual({ version: 1, notices: 1 });
  }
});
