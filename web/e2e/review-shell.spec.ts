// The width-aware shell of one review of 41 items (design 7.7, "The review panel"): where the window holds both an open review takes the rail's
// place in a panel wide enough for long titles and full action labels; below that, and on a phone, it is one full-height sheet
// with one scroll area between a fixed heading and a fixed footer, a Close that is always in reach, and a way back to the row
// that opened it (Escape, Close and the browser's Back). The queue is served by the test with one review of 41 items whose titles
// run long, so the checks are of the shell and not of the demo's data; it shares the server of Today's capacity.
import { PANE_FROM } from "../src/lib/widths";
import { expect, type Locator, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";

// Pictures only when a capture folder is given (SHOT_DIR, with SHOT_TAG naming before or after); a plain run writes none.
async function shot(page: Page, name: string): Promise<void> {
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/${process.env.SHOT_TAG ?? "after"}-${name}.png` });
}

const base = { untrusted: false, unpriced: 0, actions: [] as string[], questions: [] as string[], outcome: {}, count: 1 };
const LONG = "Reconcile the print-run invoice, the proof approvals and the warehouse delivery schedule for the autumn catalogue, then send the signed-off figures to the whole production group before the Friday cut-off";
const FILE = "Quarterly-print-run-reconciliation-and-proof-approval-schedule-FINAL-v7-revised-by-production.docx";
const item = (n: number) => ({
  ...base,
  key: `item:CS-1:${n}`,
  group: "review",
  kind: "batch_item",
  what: "action",
  text: n % 5 === 0 ? `${LONG} (${n + 1})` : n % 7 === 0 ? `Check ${FILE} item ${n + 1}` : `Send the spine options for edition ${n + 1}`,
  request: "REQ-1",
  changeset: "CS-1",
  op: n,
  person_name: "Robin Sample",
  ...(n % 4 === 0 ? { quote: `please send the spine options for edition ${n + 1}`, evidence_source: "SRC-1" } : {}),
});
const review = {
  ...base,
  key: "review:REQ-1",
  group: "review",
  kind: "review",
  count: 41,
  request: "REQ-1",
  changeset: "CS-1",
  changesets: ["CS-1"],
  outcome: { actions_added: 41 },
  title: { kind: "email", person_name: "Robin Sample", topic: "the autumn catalogue print run" },
  items: Array.from({ length: 41 }, (_, n) => item(n)),
};
const lines = [
  { ...base, key: "decision:Q-1", group: "decide", kind: "decision", text: "Cover finish for the hardcover: matte or soft-touch?", question: "Q-1" },
  review,
];

const HOST = "tracking.example.com";
const source = {
  id: "SRC-1",
  title: "Spine options for the autumn catalogue",
  kind: "email",
  trust: "untrusted",
  received_at: "2026-10-12T09:00:00Z",
  url: `https://${HOST}/m/very/long/path?id=1`,
  text: `Hello Robin, thanks for the proofs. For edition 41 please send the spine options for edition 41 by Friday. See https://${HOST}/m/very/long/path?id=12345 for the sheet.`,
  limit: null,
};
const SOURCE_41 = { ...source, text: source.text.replace("for edition 41 please send the spine options for edition 41", "please send the spine options for edition 41") };

async function serve(page: Page) {
  await page.route("**/api/today/queue", (route) => route.fulfill({ json: lines }));
  await page.route("**/api/sources/SRC-1", (route) => route.fulfill({ json: SOURCE_41 }));
}
const row = (page: Page) => page.locator('[data-queue-line="review"]');
async function open(page: Page, width: number, height = 900) {
  await serve(page);
  await page.setViewportSize({ width, height });
  await openScreen(page, "today");
  await expect(row(page)).toBeVisible();
  await row(page).getByRole("button", { name: "Look over", exact: true }).click();
  await expect(page.locator("[data-batch-detail]")).toBeVisible();
}
const box = async (loc: Locator) => (await loc.boundingBox())!;
const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth && document.body.scrollWidth <= window.innerWidth);
const lastNotRight = (page: Page) => page.locator("[data-batch-detail]").getByRole("button", { name: /^Correct: / }).last();

test.describe("The review shell for one review of 41 items", () => {
  for (const width of [1280, 1440, 1680]) {
    test(`at ${width}px the open review takes the rail's place, right of the queue, wide enough for long titles and full labels`, async ({ page }) => {
      await open(page, width);
      const panel = page.locator("[data-queue-inspector]");
      await expect(panel).toBeVisible();
      const p = await box(panel);
      const q = await box(page.locator('[data-queue-line="review"]'));
      const railCards = page.locator("[data-today-rail] [data-brief], [data-today-rail] [data-brief-closed]").filter({ visible: true });
      console.log(`MEASURE ${width} panel x=${Math.round(p.x)} w=${Math.round(p.width)} h=${Math.round(p.height)} queueRight=${Math.round(q.x + q.width)}`);
      expect(p.x, "the panel is right of the queue").toBeGreaterThanOrEqual(q.x + q.width - 1);
      expect(p.width, "wide enough for long titles").toBeGreaterThanOrEqual(480);
      expect(p.x + p.width).toBeLessThanOrEqual(width);
      // The rail's own cards give way to it (at 1680 the rail keeps its own column beside the panel).
      await expect(railCards).toHaveCount(width < 1680 ? 0 : 1);
      // Long titles wrap inside the panel and the action label shows in full.
      const first = page.locator("[data-batch-item]").nth(5);
      await first.scrollIntoViewIfNeeded();
      const fits = await page.evaluate(() => {
        const list = document.querySelector("[data-batch-detail]")!;
        return [...list.querySelectorAll<HTMLElement>("li, button, span:not(.sr)")].filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== "inline").length;
      });
      expect(fits, "nothing in the review is cut off sideways").toBe(0);
      const keep = page.locator("[data-batch-detail]").getByRole("button", { name: "Dismiss", exact: true });
      await expect(keep).toBeVisible();
      expect(await sideways(page)).toBe(true);
      await shot(page, `review-${width}`);
    });
  }

  const narrow: [number, number][] = [[300, 800], [350, 800], [400, 800], [390, 844]];
  for (const [width, height] of narrow) {
    test(`at ${width}x${height} the review is one full-height sheet with item 41 reachable, a fixed heading and footer and 44px targets`, async ({ page }) => {
      await open(page, width, height);
      const sheet = page.locator("[data-review-sheet]");
      await expect(sheet).toBeVisible();
      const s = await box(sheet);
      console.log(`MEASURE ${width}x${height} sheet x=${Math.round(s.x)} y=${Math.round(s.y)} w=${Math.round(s.width)} h=${Math.round(s.height)}`);
      expect(Math.round(s.x)).toBe(0);
      expect(Math.round(s.y)).toBe(0);
      expect(Math.round(s.width)).toBe(width);
      expect(Math.round(s.height)).toBe(height);
      const close = sheet.getByRole("button", { name: "Close", exact: true });
      const keep = sheet.getByRole("button", { name: "Dismiss", exact: true });
      await expect(close).toBeVisible();
      await expect(keep).toBeVisible();
      for (const target of [close, keep]) {
        const b = await box(target);
        expect(b.height, "44px target").toBeGreaterThanOrEqual(44);
        expect(b.width, "44px target").toBeGreaterThanOrEqual(44);
      }
      // One scroll area: the heading and footer do not move while the items do.
      const scroller = sheet.locator("[data-review-scroll]");
      const heading = sheet.getByRole("heading").first();
      const h0 = await box(heading);
      const k0 = await box(keep);
      await scroller.evaluate((e) => (e.scrollTop = e.scrollHeight));
      const last = lastNotRight(page);
      await expect(last).toBeInViewport();
      expect(await box(heading)).toEqual(h0);
      expect(await box(keep)).toEqual(k0);
      await expect(sheet.locator("[data-review-count]"), "no pager or range: the items are a plain list").toHaveCount(0);
      expect(await sideways(page)).toBe(true);
      expect(await scroller.evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true);
      // Keyboard: from the top, Tab reaches item 41's control inside the sheet, and never leaves it.
      await close.focus();
      await scroller.evaluate((e) => (e.scrollTop = 0));
      let reached = false;
      for (let i = 0; i < 160 && !reached; i++) {
        await page.keyboard.press("Tab");
        expect(await sheet.evaluate((e) => e.contains(document.activeElement)), "focus stays in the sheet").toBe(true);
        reached = await last.evaluate((e) => e === document.activeElement);
      }
      expect(reached, "item 41 is reached by the keyboard").toBe(true);
      await expect(last).toBeInViewport();
      await shot(page, `review-${width}x${height}`);
    });
  }

  for (const width of [390, 900, 1000, 1280, 1440]) {
    test(`at ${width}px Escape, Close and Back return to the same Today row with its focus`, async ({ page }) => {
      await open(page, width, width === 390 ? 844 : 900);
      const panel = width >= PANE_FROM ? page.locator("[data-queue-inspector]") : page.locator("[data-review-sheet]");
      await expect(panel).toBeVisible();
      // On open the cursor is in the panel (its heading or first control).
      await expect.poll(() => panel.evaluate((e) => e.contains(document.activeElement)), { message: "focus starts in the review" }).toBe(true);
      const back = async () => {
        await expect(panel).toBeHidden();
        await expect.poll(() => row(page).evaluate((e) => e.contains(document.activeElement)), { message: "the cursor is back in the same row" }).toBe(true);
        expect(new URL(page.url()).hash).toBe("#today");
      };
      await page.keyboard.press("Escape");
      await back();
      await row(page).getByRole("button", { name: "Look over", exact: true }).click();
      await expect(panel).toBeVisible();
      await panel.getByRole("button", { name: "Close", exact: true }).click();
      await back();
      // Back closes the review in the rail as it closes the sheet (B3.2).
      await row(page).getByRole("button", { name: "Look over", exact: true }).click();
      await expect(panel).toBeVisible();
      await page.goBack();
      await back();
    });
  }

  test("closing and reopening on a phone brings back the last item seen", async ({ page }) => {
    await open(page, 390, 844);
    const sheet = page.locator("[data-review-sheet]");
    const target = sheet.locator("[data-batch-item]").nth(30);
    await target.scrollIntoViewIfNeeded();
    await sheet.getByRole("button", { name: "Close", exact: true }).click();
    await expect(sheet).toBeHidden();
    await row(page).getByRole("button", { name: "Look over", exact: true }).click();
    await expect(sheet.locator("[data-batch-item]").nth(30)).toBeInViewport();
  });

});

// The long-title companion of the 41-item review: a review of three items with long titles and item-level evidence (where each came
// from, the draft's own words). With `asks` one held item beside them waits for the person's explicit yes before anyone is told.
const WORDS = "the venue's loading dock closes at four so the proof boxes have to arrive before the afternoon shift, and the hall manager wants the signed floor plan and the insurance certificate confirmed in writing before any of it is unloaded";
const companion = {
  ...base,
  key: "review:REQ-2",
  group: "review",
  kind: "review",
  count: 3,
  request: "REQ-2",
  changeset: "CS-2",
  changesets: ["CS-2"],
  outcome: { actions_added: 2, drafts: 1 },
  title: { kind: "email", person_name: "Robin Sample", topic: "Notes from the venue walkthrough" },
  items: [
    { ...item(0), key: "item:CS-2:0", changeset: "CS-2", request: "REQ-2", text: `Confirm in writing that ${WORDS}`, project_name: "Autumn catalogue launch event", title: { kind: "email", person_name: "Robin Sample", topic: "Notes from the venue walkthrough" } },
    { ...item(1), key: "item:CS-2:1", changeset: "CS-2", request: "REQ-2", op: 1, what: "draft", text: `The reply to the hall manager about ${FILE}`, draft: `Thank you for the walkthrough. To be clear on the open points: ${WORDS}. I will send the signed floor plan, the insurance certificate and ${FILE} by Thursday morning.` },
    { ...item(2), key: "item:CS-2:2", changeset: "CS-2", request: "REQ-2", op: 2, text: `Check ${FILE} against the hall's fire-safety capacity limits for the evening reading` },
  ],
};
const asking = {
  ...companion,
  // Something in it waits for an answer, so the server names nothing to dismiss.
  changesets: [],
  items: [
    ...companion.items,
    { ...base, key: "held:CS-8:0", group: "review", kind: "held", changeset: "CS-8", op: 0, request: "REQ-8", text: "Drop 'Confirm the seating plan for the launch reading'", untrusted: true,
      held: { ask: "drop", item: "Confirm the seating plan for the launch reading", quote: "the seating plan is no longer needed, we dropped the reading", record: "ACT-4", owners: ["Robin Sample"], reporter: "Robin Sample", told: ["Casey Moor"], told_on: "2026-10-10", drop_notes: { to: ["Casey Moor"], no_address: [] } } },
  ],
};

async function openCompanion(page: Page, width: number, height: number, asks = false) {
  const log: string[] = [];
  await page.route("**/api/today/queue", (route) => route.fulfill({ json: [lines[0], asks ? asking : companion] }));
  await page.route("**/api/changes", (route) => route.fulfill({ json: [] }));
  // Every write the review makes is logged with its body, and answered as the server does.
  await page.route("**/api/changesets/**", async (route) => {
    const r = route.request();
    if (r.method() === "POST") log.push(`${new URL(r.url()).pathname.replace(/.*\/api\//, "")} ${r.postData() ?? ""}`);
    await route.fulfill({ json: { request: "REQ-3", changesets: ["CS-2"], signals: [], acts: [], retired: null } });
  });
  await page.setViewportSize({ width, height });
  await openScreen(page, "today");
  await expect(row(page)).toBeVisible();
  await row(page).getByRole("button", { name: "Look over", exact: true }).click();
  await expect(page.locator("[data-batch-detail]")).toBeVisible();
  return log;
}
const scrollTop = (page: Page) => page.evaluate(() => { const s = document.querySelector("[data-review-scroll]"); return s ? Math.round(s.scrollTop) : -1; });
const SIZES: [number, number][] = [[300, 568], [350, 568], [400, 568], [390, 844]];

test.describe("The narrow sheet keeps the review's workflow: evidence, correction, focus and scroll", () => {
  for (const [width, height, where] of [[300, 568, "[data-review-sheet]"], [1440, 900, "[data-queue-inspector]"]] as [number, number, string][]) {
    test(`the full words of a long title and of a file name are in the review, wrapped, at ${width}px`, async ({ page }) => {
      await openCompanion(page, width, height);
      const shown = page.locator(where);
      await expect(shown).toBeVisible();
      for (const words of [`Confirm in writing that ${WORDS}`, `Check ${FILE} against the hall's fire-safety capacity limits for the evening reading`]) {
        const el = shown.getByText(words, { exact: true });
        await el.scrollIntoViewIfNeeded();
        await expect(el, "the full words").toBeVisible();
        expect(await el.evaluate((e) => e.scrollWidth <= e.clientWidth + 1), "wrapped").toBe(true);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    });
  }

  for (const [width, height] of SIZES) {
    test(`at ${width}x${height} the evidence of every item is readable and a correction is made without losing focus or scroll`, async ({ page }) => {
      const log = await openCompanion(page, width, height);
      const sheet = page.locator("[data-review-sheet]");
      await expect(sheet).toBeVisible();
      const footer = sheet.locator("[data-batch-end]");
      // (a) Item-level evidence is wrapped (nothing wider than its row) and not hidden under the heading or the footer.
      const headTop = (await box(sheet.getByRole("heading").first())).y + (await box(sheet.getByRole("heading").first())).height;
      for (const n of [0, 1, 2]) {
        const li = sheet.locator("[data-batch-item]").nth(n);
        const text = li.locator("span").nth(1);
        const all = li.locator("p, span");
        for (let i = 0; i < (await all.count()); i++) {
          expect(await all.nth(i).evaluate((e) => e.scrollWidth <= e.clientWidth + 1), `item ${n + 1} part ${i} wraps`).toBe(true);
        }
        await li.evaluate((e) => e.scrollIntoView({ block: "center" }));
        const evidence = n === 1 ? li.locator("figure p") : text;
        await evidence.evaluate((e, floor) => {
          const s = document.querySelector("[data-review-scroll]")!;
          const f = document.querySelector("[data-batch-end]")!.getBoundingClientRect().top;
          const over = e.getBoundingClientRect().bottom - f + 8;
          if (over > 0) s.scrollTop += over;
          const under = floor - e.getBoundingClientRect().top;
          if (under > 0 && e.getBoundingClientRect().bottom + under < f) s.scrollTop -= under;
        }, headTop + 8);
        const e = await box(evidence);
        const f = await box(footer);
        expect(e.y + e.height, `item ${n + 1} evidence ends above the footer`).toBeLessThanOrEqual(f.y + 1);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      // (b) and (c): open "Correct" on the draft, from a scrolled place.
      const draft = sheet.locator("[data-batch-item]").nth(1);
      const notRight = draft.getByRole("button", { name: /^Correct: / });
      await notRight.evaluate((e) => e.scrollIntoView({ block: "center" }));
      const before = await scrollTop(page);
      await notRight.click();
      const field = draft.getByRole("textbox");
      await expect(field).toBeFocused();
      const opened = await scrollTop(page);
      console.log(`FOCUS ${width}x${height} scrollTop before=${before} formOpen=${opened}`);
      await shot(page, `correction-${width}x${height}`);
      expect(Math.abs(opened - before), "opening the form does not move the list").toBeLessThanOrEqual(1);
      await field.fill("Say Thursday, and name who brings the floor plan.");
      expect(await sheet.evaluate((e) => e.contains(document.activeElement))).toBe(true);
      // Cancel returns to the item's own control, and the item stays where it was in the scroll area (measured from the click, so the
      // test's own scrolling to reach Cancel is not counted).
      const place = () => notRight.evaluate((e) => Math.round(e.getBoundingClientRect().top - document.querySelector("[data-review-scroll]")!.getBoundingClientRect().top));
      const cancel = sheet.getByRole("button", { name: "Cancel", exact: true });
      await cancel.scrollIntoViewIfNeeded();
      const placed = await place();
      await cancel.click();
      await expect(notRight).toBeFocused();
      const cancelled = await place();
      console.log(`FOCUS ${width}x${height} item place before cancel=${placed} after cancel=${cancelled} scrollTop=${await scrollTop(page)}`);
      await expect(notRight, "the control the cursor is back on is in view").toBeInViewport();
      const control = await box(notRight);
      const area = await box(sheet.locator("[data-review-scroll]"));
      const foot = await box(footer);
      expect(control.y, "not under the heading").toBeGreaterThanOrEqual(area.y - 1);
      expect(control.y + control.height, "not under the footer").toBeLessThanOrEqual(foot.y + 1);
      // Escape in the note: with words in it nothing happens; empty, it puts the note away and the cursor goes back to the item's
      // control with the list where it was; the next Escape closes the sheet.
      await notRight.click();
      const note = draft.getByRole("textbox");
      await expect(note).toBeFocused();
      await note.fill("A few words");
      await page.keyboard.press("Escape");
      await expect(note).toHaveValue("A few words");
      await expect(sheet).toBeVisible();
      await note.fill("");
      const escBefore = await scrollTop(page);
      const wasInView = await notRight.evaluate((e) => { const r = e.getBoundingClientRect(); const a = document.querySelector("[data-review-scroll]")!.getBoundingClientRect(); return r.bottom > a.top && r.top < a.bottom; });
      await page.keyboard.press("Escape");
      await expect(note).toHaveCount(0);
      await expect(notRight).toBeFocused();
      const escAfter = await scrollTop(page);
      console.log(`FOCUS ${width}x${height} Escape in the note scrollTop before=${escBefore} after=${escAfter} controlWasInView=${wasInView}`);
      // The list stays put while the item's control is still in view; a control that had gone out of view is brought back into it.
      if (wasInView) expect(Math.abs(escAfter - escBefore), "Escape in the note does not move the list").toBeLessThanOrEqual(1);
      const seen = await notRight.evaluate((e) => { const r = e.getBoundingClientRect(); const a = document.querySelector("[data-review-scroll]")!.getBoundingClientRect(); const f = document.querySelector("[data-batch-end]")!.getBoundingClientRect(); return r.top >= a.top - 1 && r.bottom <= f.top + 1; });
      console.log(`FOCUS ${width}x${height} control in the scroll area after Escape=${seen}`);
      if (!wasInView) expect(seen, "a control that had gone out of view is brought back into it").toBe(true);
      await expect(sheet).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(sheet).toBeHidden();
      await row(page).getByRole("button", { name: "Look over", exact: true }).click();
      await expect(sheet).toBeVisible();
      // Send: the note goes out for that item, and the cursor stays in the list. On a slow machine the sheet lays out in a
      // different order; the browser is slowed from here to the move, so the slow order is the one checked every time.
      const cdp = await page.context().newCDPSession(page);
      await cdp.send("Emulation.setCPUThrottlingRate", { rate: 12 });
      await notRight.click();
      await draft.getByRole("textbox").fill("Say Thursday, and name who brings the floor plan.");
      const removed = (await box(draft)).height;
      const send = sheet.getByRole("button", { name: "Send correction", exact: true });
      await send.scrollIntoViewIfNeeded();
      const beforeSend = await scrollTop(page);
      await send.click();
      await expect.poll(() => log.filter((l) => l.startsWith("changesets/CS-2/send-back")).length).toBe(1);
      expect(log.find((l) => l.includes("send-back"))).toContain('"ops":[1]');
      // The item has left the list; the cursor has moved on to the next item's control.
      await expect(sheet.locator("[data-batch-item]")).toHaveCount(2);
      await expect.poll(() => page.evaluate(() => document.activeElement?.getAttribute("aria-label") ?? "")).toMatch(/^Correct: /);
      await cdp.send("Emulation.setCPUThrottlingRate", { rate: 1 });
      const kept = await scrollTop(page);
      console.log(`FOCUS ${width}x${height} afterSend scrollTop before=${beforeSend} after=${kept} removedItemHeight=${Math.round(removed)} focus=${await page.evaluate(() => (document.activeElement?.getAttribute("aria-label") ?? document.activeElement?.textContent)?.slice(0, 40))}`);
      expect(await sheet.evaluate((e) => e.contains(document.activeElement)), "focus is still in the sheet").toBe(true);
      expect(await page.evaluate(() => document.activeElement?.tagName), "focus is on a control").toBe("BUTTON");
      const next = await page.evaluate(() => { const r = document.activeElement!.getBoundingClientRect(); const a = document.querySelector("[data-review-scroll]")!.getBoundingClientRect(); const f = document.querySelector("[data-batch-end]")!.getBoundingClientRect(); return r.top >= a.top - 1 && r.bottom <= f.top + 1; });
      expect(next, "the control the cursor is on is in view, not under the heading or footer").toBe(true);
      await shot(page, `after-send-${width}x${height}`);
    });
  }

  for (const [width, height] of [[390, 844], [300, 568]] as [number, number][]) {
    test(`at ${width}x${height} an approval that tells someone keeps its own control: the sheet's opening and closing approve nothing, and nothing beside it asks to be kept`, async ({ page }) => {
      const log = await openCompanion(page, width, height, true);
      const sheet = page.locator("[data-review-sheet]");
      await expect(sheet).toBeVisible();
      const approve = sheet.getByRole("button", { name: "Drop it and draft a note to them", exact: true });
      await approve.scrollIntoViewIfNeeded();
      await expect(approve).toBeVisible();
      const b = await box(approve);
      expect(b.height).toBeGreaterThanOrEqual(44 - 1);
      // Opening and closing, by Close, Escape and Back, writes nothing.
      await sheet.getByRole("button", { name: "Close", exact: true }).click();
      await expect(sheet).toBeHidden();
      await row(page).getByRole("button", { name: "Look over", exact: true }).click();
      await page.keyboard.press("Escape");
      await expect(sheet).toBeHidden();
      await row(page).getByRole("button", { name: "Look over", exact: true }).click();
      await page.goBack();
      await expect(sheet).toBeHidden();
      expect(log, "nothing was written by opening and closing").toEqual([]);
      // Beside a question there is nothing to keep or dismiss: what was done asks for nothing, and the question has its own answers.
      await row(page).getByRole("button", { name: "Look over", exact: true }).click();
      await expect(sheet.locator("[data-batch-end]")).toHaveCount(0);
      await expect(sheet.getByRole("button", { name: /^(Keep( all.*| \d+.*| the \d+.*)?|Looks good)$/ })).toHaveCount(0);
      // Its own control is the only thing that approves it.
      await sheet.getByRole("button", { name: "Drop it and draft a note to them", exact: true }).click();
      await expect.poll(() => log.length).toBe(1);
      console.log(`APPROVAL LOG after the explicit click: ${JSON.stringify(log)}`);
      expect(log[0]).toMatch(/^changesets\/CS-8\/ops\/0\/release-with-note/);
    });
  }
});

// Build B2 (S-0950, S-0951, S-0952): the panel's own scroll, the range and "Go to item", the full names, evidence in place and the
// words of the correction with its one receipt.
const fullOf = (n: number) => (n % 5 === 0 ? `${LONG} (${n + 1})` : n % 7 === 0 ? `Check ${FILE} item ${n + 1}` : `Send the spine options for edition ${n + 1}`);
const panelOf = (page: Page, width: number) => (width >= PANE_FROM ? page.locator("[data-queue-inspector]") : page.locator("[data-review-sheet]"));
const correct = (scope: Locator, n: number) => scope.getByRole("button", { name: `Correct: ${fullOf(n)}`, exact: true });
const scroller = (page: Page) => page.locator("[data-queue-inspector] > section > :last-child").first();

test.describe("B2.1 and B2.2: the desktop panel scrolls only its items, and says where the person is", () => {
  for (const width of [1280, 1440, 1680]) {
    test(`at ${width}px the heading, Close and Dismiss stay where they are while item 41 is scrolled to`, async ({ page }) => {
      await open(page, width);
      const panel = page.locator("[data-queue-inspector]");
      const heading = panel.getByRole("heading").first();
      const keep = panel.getByRole("button", { name: "Dismiss", exact: true });
      const close = panel.getByRole("button", { name: "Close", exact: true });
      const hasClose = (await close.count()) > 0;
      const still = async () => ({ panel: await box(panel), heading: await box(heading), keep: await box(keep), close: hasClose ? await box(close) : null });
      await expect(keep, "the footer is in view before any scrolling").toBeInViewport();
      const before = await still();
      const win = await page.evaluate(() => window.scrollY);
      await correct(panel, 40).scrollIntoViewIfNeeded();
      await expect(correct(panel, 40)).toBeInViewport();
      const after = await still();
      console.log(`MEASURE B2.1 ${width} before=${JSON.stringify(before)} after=${JSON.stringify(after)} windowScrollY ${win}->${await page.evaluate(() => window.scrollY)}`);
      expect(after, "heading, Close and the footer did not move").toEqual(before);
      await expect(heading).toBeInViewport();
      await expect(keep).toBeInViewport();
      // Only the items scrolled: the panel's own body is the one scroll area, and the page did not move.
      expect(await scroller(page).evaluate((e) => e.scrollTop > 0 && e.scrollHeight > e.clientHeight)).toBe(true);
      expect(await page.evaluate(() => window.scrollY)).toBe(win);
      expect(await sideways(page)).toBe(true);
      await shot(page, `b2-panel-${width}`);
    });

    test(`at ${width}px the items are a plain list: no range, no picker, and several items are in view at once (S-1263)`, async ({ page }) => {
      await open(page, width);
      const panel = page.locator("[data-queue-inspector]");
      await expect(panel.locator("[data-review-count]")).toHaveCount(0);
      await expect(panel.getByRole("combobox", { name: "Go to item" })).toHaveCount(0);
      await expect(panel.getByText(/^Items \d+ to \d+ of/)).toHaveCount(0);
      const area = await box(scroller(page));
      const rows = await panel.locator("[data-batch-item]").evaluateAll((els) => els.map((e) => e.getBoundingClientRect()));
      const inView = rows.filter((r) => r.top >= area.y - 1 && r.bottom <= area.y + area.height + 1).length;
      console.log(`MEASURE S-1263 ${width} rows fully in view: ${inView} of ${rows.length}, scroll area ${Math.round(area.width)}x${Math.round(area.height)}`);
      expect(inView, "more than two items are in view at a time").toBeGreaterThan(2);
    });
  }
});

// S-1263: what could not be recorded is one row at the full width of the row, never a column a few letters wide.
test.describe("S-1263: a row that could not be recorded is not squeezed", () => {
  const refusedLine = {
    ...review,
    count: 2,
    outcome: { actions_added: 1, refused: 1 },
    items: [
      item(1),
      { ...item(2), what: "refused", text: "Not recorded: a word list from a survey (Glossary: PECO)", quote: undefined, evidence_source: undefined },
    ],
  };
  for (const [width, height] of [[1500, 900], [390, 844]] as const) {
    test(`at ${width}px the not-recorded row's words and its note are as wide as the row`, async ({ page }) => {
      await page.route("**/api/today/queue", (route) => route.fulfill({ json: [lines[0], refusedLine] }));
      await page.setViewportSize({ width, height });
      await openScreen(page, "today");
      await row(page).getByRole("button", { name: "Look over", exact: true }).click();
      const refused = page.locator('[data-batch-item="refused"]');
      await expect(refused).toBeVisible();
      const li = await box(refused);
      const widths = await refused.evaluate((el) => [...el.children].map((c) => Math.round(c.getBoundingClientRect().width)));
      console.log(`MEASURE S-1263 ${width} refused row ${Math.round(li.width)} children ${JSON.stringify(widths)}`);
      const note = await box(page.locator("[data-nothing-done]"));
      expect(note.width, "the note is at least most of the row").toBeGreaterThan(li.width * 0.6);
      const text = await box(refused.locator("span").first());
      expect(text.width, "the words are wider than a word").toBeGreaterThan(Math.min(180, li.width * 0.5));
      expect(await sideways(page)).toBe(true);
    });
  }
});

test.describe("B2.3: the sheet's correction is a 44px target, and item 41 is reached by reverse Tab and at 200% zoom", () => {
  for (const [width, height] of [[390, 844], [300, 568], [640, 450]] as [number, number][]) {
    test(`at ${width}x${height}${width === 640 ? " (200% zoom of 1280x900)" : ""} Correct is at least 44px, and item 41 is reached by Tab and by Shift+Tab`, async ({ page }) => {
      await open(page, width, height);
      const sheet = page.locator("[data-review-sheet]");
      await expect(sheet).toBeVisible();
      for (const n of [0, 5]) {
        const b = await box(correct(sheet, n));
        expect(b.height, `item ${n + 1} Correct height`).toBeGreaterThanOrEqual(44);
        expect(b.width, `item ${n + 1} Correct width`).toBeGreaterThanOrEqual(44);
      }
      const last = correct(sheet, 40);
      const area = sheet.locator("[data-review-scroll]");
      const inClear = async () => {
        const c = await box(last);
        const a = await box(area);
        const f = await box(sheet.locator("[data-batch-end]"));
        expect(c.y, "not under the heading").toBeGreaterThanOrEqual(a.y - 1);
        expect(c.y + c.height, "not under the footer").toBeLessThanOrEqual(f.y + 1);
      };
      // Reverse: from Close, Shift+Tab wraps to the end of the sheet and the next Shift+Tab is item 41's own control.
      const close = sheet.getByRole("button", { name: "Close", exact: true });
      await close.focus();
      let reached = false;
      for (let i = 0; i < 6 && !reached; i++) {
        await page.keyboard.press("Shift+Tab");
        expect(await sheet.evaluate((e) => e.contains(document.activeElement)), "focus stays in the sheet").toBe(true);
        reached = await last.evaluate((e) => e === document.activeElement);
      }
      expect(reached, "item 41 is reached backwards").toBe(true);
      await expect(last).toBeInViewport();
      await inClear();
      // Forward from the top reaches the same control.
      await area.evaluate((e) => (e.scrollTop = 0));
      await close.focus();
      reached = false;
      for (let i = 0; i < 200 && !reached; i++) {
        await page.keyboard.press("Tab");
        reached = await last.evaluate((e) => e === document.activeElement);
      }
      expect(reached, "item 41 is reached forwards").toBe(true);
      await inClear();
      expect(await sideways(page)).toBe(true);
    });
  }
});

test.describe("B2.4: every item and its controls are named by the full words", () => {
  for (const width of [1440, 300]) {
    test(`at ${width}px the item, its Correct control and its evidence control carry the whole title, however long`, async ({ page }) => {
      await open(page, width, width === 300 ? 568 : 900);
      const panel = panelOf(page, width);
      for (const n of [0, 6, 20, 40]) {
        const full = fullOf(n);
        await expect(panel.getByRole("listitem", { name: full, exact: true }), `item ${n + 1} is named`).toHaveCount(1);
        await expect(correct(panel, n), `Correct names item ${n + 1} in full`).toHaveCount(1);
        const name = await correct(panel, n).getAttribute("aria-label");
        expect(name!.endsWith("…"), "no ellipsis").toBe(false);
      }
      await expect(panel.getByRole("button", { name: `Show evidence: ${fullOf(0)}`, exact: true })).toHaveCount(1);
    });
  }
});

test.describe("B2.5: an item's evidence opens and closes in place", () => {
  for (const [width, height] of [[1440, 900], [390, 844]] as [number, number][]) {
    test(`at ${width}px the exact quote and the source open under the item and close again, and item 41 is still reachable`, async ({ page }) => {
      await open(page, width, height);
      const panel = panelOf(page, width);
      const toggle = panel.getByRole("button", { name: `Show evidence: ${fullOf(40)}`, exact: true });
      await toggle.scrollIntoViewIfNeeded();
      const li = panel.locator("[data-batch-item]").nth(40);
      await toggle.click();
      await expect(panel.getByRole("button", { name: `Hide evidence: ${fullOf(40)}`, exact: true })).toHaveAttribute("aria-expanded", "true");
      const evidence = li.locator("[data-evidence]");
      await expect(evidence.getByText("please send the spine options for edition 41", { exact: true }).first()).toBeVisible();
      // The source, through the shared source view: its words with the quote marked, and its link as the real domain, never the address.
      await expect(evidence.locator("mark")).toContainText("please send the spine options for edition 41");
      await expect(evidence.getByRole("link", { name: "Open the original" })).toHaveAttribute("href", `https://${HOST}/m/very/long/path?id=1`);
      await expect(evidence).toContainText(`(${HOST})`);
      await expect(evidence).not.toContainText("very/long/path");
      expect(await evidence.locator("script, iframe").count()).toBe(0);
      expect(await sideways(page)).toBe(true);
      // Item 41's own controls are still reachable with the evidence open.
      await correct(panel, 40).scrollIntoViewIfNeeded();
      await expect(correct(panel, 40)).toBeInViewport();
      const foot = await box(panel.locator("[data-batch-end]"));
      const c = await box(correct(panel, 40));
      expect(c.y + c.height, "above the footer").toBeLessThanOrEqual(foot.y + 1);
      await shot(page, `b2-evidence-${width}`);
      await panel.getByRole("button", { name: `Hide evidence: ${fullOf(40)}`, exact: true }).click();
      await expect(evidence).toHaveCount(0);
      await expect(panel.getByRole("button", { name: `Show evidence: ${fullOf(40)}`, exact: true })).toHaveAttribute("aria-expanded", "false");
    });
  }

  test("an item with no quote has no evidence control", async ({ page }) => {
    await open(page, 1440);
    const panel = panelOf(page, 1440);
    await expect(panel.getByRole("button", { name: /^Show evidence: / })).toHaveCount(11);
    await expect(panel.getByRole("button", { name: `Show evidence: ${fullOf(1)}`, exact: true })).toHaveCount(0);
  });
});

test.describe("B2.6 and B2.7: Correct, Send correction, and one receipt", () => {
  for (const [width, height] of [[1440, 900], [390, 844]] as [number, number][]) {
    test(`at ${width}px Correct opens a note that says it asks the assistant to revisit that item, and Send correction gives one receipt that names it`, async ({ page }) => {
      const log = await openCompanion(page, width, height);
      const panel = panelOf(page, width);
      const draft = panel.locator("[data-batch-item]").nth(1);
      const name = `Correct: The reply to the hall manager about ${FILE}`;
      await draft.getByRole("button", { name, exact: true }).click();
      await expect(draft.getByRole("textbox")).toBeFocused();
      await expect(draft).toContainText(/asks .+ to revisit this item/);
      await expect(draft.getByRole("button", { name: "Send correction", exact: true })).toBeDisabled();
      await draft.getByRole("textbox").fill("Say Thursday.");
      await draft.getByRole("button", { name: "Send correction", exact: true }).click();
      await expect.poll(() => log.filter((l) => l.startsWith("changesets/CS-2/send-back")).length).toBe(1);
      const toast = page.locator("[data-toast]");
      await expect(toast).toHaveCount(1);
      await expect(toast).toContainText(/revisit/);
      await expect(toast).toContainText(`The reply to the hall manager about ${FILE}`);
      // The batch kept its place: the item went and the cursor is on the next item's control.
      await expect(panel.locator("[data-batch-item]")).toHaveCount(2);
      await expect.poll(() => page.evaluate(() => document.activeElement?.getAttribute("aria-label") ?? "")).toMatch(/^Correct: /);
      await expect(toast, "still one receipt").toHaveCount(1);
    });
  }

  test("Correct and an exact approval each have their own receipt, each said once", async ({ page }) => {
    const log = await openCompanion(page, 1440, 900, true);
    const panel = panelOf(page, 1440);
    const toast = page.locator("[data-toast]");
    const said: string[] = [];
    const draft = panel.locator("[data-batch-item]").nth(1);
    await draft.getByRole("button", { name: /^Correct: /, exact: false }).click();
    await draft.getByRole("textbox").fill("Say Thursday.");
    await draft.getByRole("button", { name: "Send correction", exact: true }).click();
    await expect(toast).toHaveCount(1);
    said.push(await toast.innerText());
    await panel.getByRole("button", { name: "Drop it and draft a note to them", exact: true }).click();
    await expect.poll(() => log.filter((l) => l.includes("release-with-note")).length).toBe(1);
    await expect(toast).toHaveCount(1);
    await expect(toast).not.toHaveText(said[0]);
    said.push(await toast.innerText());
    console.log(`RECEIPTS ${JSON.stringify(said)}`);
    expect(new Set(said).size, "two different receipts").toBe(2);
    expect(said[0]).toMatch(/revisit/);
    expect(said[1]).toMatch(/Confirm the seating plan/);
  });
});

// S-1262: Today after two weeks of two mailboxes read says each line once, in plain words, and carries only what the person does.
test.describe("S-1262: Today after reading two mailboxes", () => {
  const found = (id: string, subject: string) => ({
    ...base,
    key: `intake_review:${id}`,
    group: "review",
    kind: "intake_review",
    source: id,
    subject,
    count: 19,
    outcome: { actions_added: 2, held: 16, refused: 1 },
    items: [],
  });
  const names = [
    "Pay the bookseller 41.00 for the order by 2026-12-19",
    "Order number 4411 shipped on 2026-12-02",
    "Track the parcel",
    "Parcel is expected on 2026-12-21",
    "Ask about the other volume",
    "Reorder on Sunday",
  ];
  const area = { ...base, key: "area:AREA-1", group: "review", kind: "area", text: "Book buying", subject: "AREA-1", reason: "All six are about buying books.", count: 6, names };
  for (const [width, height] of [[1440, 900], [390, 844]] as const) {
    test(`at ${width}px each line says its verb once, a suggested area keeps its items behind one press, and no status is a line`, async ({ page }) => {
      let suggested = false;
      await page.route("**/api/today/queue", (route) => route.fulfill({ json: [found("m1", "pat.writer"), found("m2", "sam.work"), ...(suggested ? [area] : [])] }));
      await page.setViewportSize({ width, height });
      await openScreen(page, "today");
      // Other work of the workspace may be counted too: the count is the same with the suggestion as without it.
      await expect(page.locator('[data-queue-line="intake_review"]')).toHaveCount(2);
      const needs = await page.getByText(/^\d+ things need you$/).first().innerText();
      suggested = true;
      await page.route("**/api/today/learning", (route) => route.fulfill({ json: { active: true, state: "done", read: 8, of: 8 } }));
      await page.reload();
      const intake = page.locator('[data-queue-line="intake_review"]');
      await expect(intake).toHaveCount(2);
      for (const line of await intake.all()) {
        const text = (await line.innerText()).replace(/\s+/g, " ");
        expect(text.match(/look over/gi) ?? [], text).toHaveLength(1);
        expect(text).toContain("16 to answer from");
        expect(text).not.toMatch(/@|waiting for you|couldn't be/);
      }
      const card = page.locator('[data-queue-line="area"]');
      await expect(card).toBeVisible();
      await expect(card.locator("[data-area-item]")).toHaveCount(0);
      // The suggestion comes after what the person has to do, and isn't counted with it.
      expect(await page.locator("[data-queue-line]").evaluateAll((rows) => rows.map((row) => row.getAttribute("data-queue-line")))).toEqual(["intake_review", "intake_review", "area"]);
      await expect(page.getByText(needs).first()).toBeVisible();
      await card.getByRole("button", { name: "Show what it would take" }).click();
      await expect(card.locator("[data-area-item]")).toHaveCount(6);
      expect(await card.innerText()).not.toMatch(/\d{4}-\d{2}-\d{2}/);
      await expect(card.getByRole("button", { name: "Start it" })).toBeVisible();
      await expect(page.getByText(/Your older mail is read/)).toBeVisible();
      await page.reload();
      await expect(page.locator('[data-queue-line="area"]')).toBeVisible();
      await expect(page.getByText(/Your older mail is read/)).toHaveCount(0);
      expect(await sideways(page)).toBe(true);
    });
  }
});
