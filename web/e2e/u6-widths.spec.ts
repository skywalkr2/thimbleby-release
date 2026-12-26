// No main list stops short of its screen (design 7.13): on a wide window a list reaches the same right edge as the screen's own heading,
// while the words of a row keep a reading width and its button stands at the row's end. The lists are answered here, so the measure is of
// the screen and not of the demo's data. It runs with the layout project's server.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen, screenReady } from "./open-screen";
import { overflow, tooWide } from "./overflow";

const SENTENCE = "Ask the printer for a second proof of the hardcover before the run starts, and send the marked pages back with the courier who brings the paper on Thursday, so that the shop has both by the end of the week";
const AT = "2026-10-18T19:00:00Z";
const mail = (tab: "set_aside" | "read", n: number) => ({
  id: `SNAP-${tab}-${n}`, item: "mail", rule: null, change: null, version: 1, tab, kind: "sales", title: n ? `Offer ${n}` : SENTENCE, sender: "Sender <sender@example.com>", source: "Inbox", received: AT, reason: null, link: null, saved: `SRC-${n}`, address: "sender@example.com", domain: null, section: "sales", request: null,
});
const handled = (tab: "set_aside" | "read") => ({ tab, group: "kind", query: "", item: null, kept_days: 30, page_rows: 25, more_groups: 0, counts: { work: 1, set_aside: 2, read: 2 }, kinds: [{ item: "mail", count: 2 }], groups: [{ key: "kind:sales", label: null, count: 2, items: [mail(tab, 0), mail(tab, 1)] }] });
const since = [SENTENCE, "Book the hall"].map((title, n) => ({ ref: `changeset:CS-${n}:0`, act: "closed", title, when: AT, because: "said", seen: false, undo: "changeset", quote: "it went out this morning", said_by: null, said_by_name: "Robin Sample", by_you: false, record: { kind: "action", id: `ACT-${n}` }, changeset: `CS-${n}`, op: 0 }));
const rules = [SENTENCE, "Close nothing without an owner."].map((text, n) => ({ id: `RULE-${n}`, version: 1, name: `rule-${n}`, text, applies_to: { scope: "workspace", task_kinds: [], records: [], filter: {}, projects: [], people: [], except: [] }, present: 5, applied: 0 }));
const unread = Array.from({ length: 3 }, (_, n) => ({ id: `REQ-u${n}`, title: `Welcome mail ${n + 1}`, source: "Inbox", source_id: "m", side: null, at: AT, reading: "not_read" }));

async function serve(page: Page) {
  await page.route(/\/api\/handled\?/, (route) => route.fulfill({ json: handled(new URL(route.request().url()).searchParams.get("tab") === "read" ? "read" : "set_aside") }));
  await page.route(/\/api\/handled\/work\?/, (route) => route.fulfill({ json: { query: "", kept_days: 30, page_rows: 25, counts: { work: 0, set_aside: 2, read: 2, today: 0 }, days: [], unread } }));
  await page.route(/\/api\/since-yesterday(\?.*)?$/, (route) => route.fulfill({ json: { as_of: AT, since: "2026-10-17T00:00:00Z", unseen: 2, rows_shown: 25, entries: since } }));
  await page.route(/\/api\/knowledge\/rules\/review(\?.*)?$/, (route) => route.fulfill({ json: { days: 30, flagged: rules, stable_chars: 5900, stable_budget: 6000, moved: 2, due: true } }));
}

/** The screens whose list is the screen: how each is opened, and what is pressed before it is measured. */
const LISTS: Array<{ name: string; hash: string; list: string; press?: RegExp[] }> = [
  { name: "Since yesterday", hash: "work/since", list: ".since-days" },
  { name: "What changed", hash: "work/changed", list: "main [data-split]" },
  { name: "Taken care of: the work", hash: "work/handled", list: "[data-handled-work]" },
  { name: "Taken care of: set aside", hash: "work/handled", list: "[data-group]", press: [/^Set aside/] },
  { name: "Taken care of: read", hash: "work/handled", list: "[data-group]", press: [/^Read \d/] },
  { name: "Rules to look over", hash: "records/rules-review", list: 'ul[aria-label="Rules to look over"]' },
  { name: "What was learned", hash: "records/knowledge", list: "[data-rules-to-look-over]" },
  { name: "To-dos", hash: "work/open", list: "main [data-split]" },
  { name: "Follow-ups", hash: "work/followups", list: "main [data-split]" },
  { name: "Projects", hash: "records/projects", list: "main table" },
  { name: "People", hash: "records/people", list: "main table" },
];

const measure = (page: Page, list: string) =>
  page.evaluate((selector) => {
    const box = (el: Element) => el.getBoundingClientRect();
    const lists = [...document.querySelectorAll<HTMLElement>(selector)].filter((el) => box(el).height > 0);
    // A list with a detail pane beside it is measured with its pane: together they are as wide as the screen.
    const header = [...document.querySelectorAll<HTMLElement>("main [data-page-header]")].filter((el) => box(el).width > 1 && !el.closest("[data-detail-pane], [data-split]"))[0];
    // A screen whose heading is over its list alone, beside the pane, is measured against the page's own edge.
    const main = document.querySelector<HTMLElement>("#main")!;
    const edge = header ? box(header).right : box(main).left + main.clientWidth - parseFloat(getComputedStyle(main).paddingRight);
    const rows = [...document.querySelectorAll<HTMLElement>("[data-wide-rows] [data-row]")].filter((el) => box(el).height > 0);
    const ends = rows.map((row) => {
      const title = row.querySelector<HTMLElement>("[data-row-title]")!;
      const buttons = row.querySelectorAll<HTMLElement>(":scope > div button:not([data-expander])");
      const last = Math.max(...[...buttons].map((b) => box(b).right));
      const ch = document.createElement("span");
      ch.style.cssText = "position:absolute;width:72ch";
      title.firstElementChild ? title.firstElementChild.append(ch) : title.append(ch);
      const limit = box(ch).width;
      ch.remove();
      return { words: Math.round(box(title.querySelector("a, button, span") ?? title).width), limit: Math.round(limit), end: buttons.length > 0 ? Math.round(box(row).right - last) : null };
    });
    return { lists: lists.length, short: lists.map((el) => Math.round(edge - box(el).right)), ends };
  }, list);

test("no main list stops short of its screen's heading and tabs on a wide window, a row's words keep a reading width and its button stands at the row's end (S-2746)", async ({ page }) => {
  test.setTimeout(150_000);
  await serve(page);
  await openScreen(page, "records/notes");
  const wrong: string[] = [];
  for (const { name, hash, list, press } of LISTS) {
    await page.setViewportSize({ width: 1920, height: 1080 });
    // From another screen each time, so a list opens as it does for a person, with nothing left of the last one.
    await page.evaluate(() => (location.hash = "#records/notes"));
    await screenReady(page);
    await page.evaluate((to) => (location.hash = `#${to}`), hash);
    await screenReady(page);
    for (const button of press ?? []) await page.getByRole("button", { name: button }).first().click();
    const folded = page.locator("[data-group] > h2 button[aria-expanded=false]");
    if (press) await expect(page.locator("[data-group]")).toHaveCount(1);
    if (press && (await folded.count()) > 0) await folded.first().click();
    await expect(page.locator(list).first(), name).toBeVisible({ timeout: 20_000 });
    for (const width of [1920, 1440, 1280, 390]) {
      await page.setViewportSize({ width, height: 900 });
      const seen = await measure(page, list);
      if (width >= 1280) {
        for (const short of seen.short) if (Math.abs(short) > 1) wrong.push(`${name} at ${width}: the list stops ${short}px from the heading's edge`);
        for (const row of seen.ends) {
          if (row.words > row.limit + 1) wrong.push(`${name} at ${width}: a row's words are ${row.words}px wide, over ${row.limit}px`);
          if (row.end !== null && row.end > 24) wrong.push(`${name} at ${width}: a row's last button is ${row.end}px from its end`);
        }
      }
      // A list beside its pane places the pane again after the window has its new width.
      let found = await overflow(page);
      if (tooWide(found)) await expect.poll(async () => tooWide((found = await overflow(page))), { timeout: 3_000 }).toBe(false).catch(() => undefined);
      if (tooWide(found)) wrong.push(`${name} at ${width}: ${JSON.stringify(found)}`);
      if (process.env.SHOT_DIR && [1440, 390].includes(width)) await page.screenshot({ path: `${process.env.SHOT_DIR}/wide-${name.replace(/\W+/g, "-")}-${width}.png` });
    }
  }
  expect(wrong).toEqual([]);
});
