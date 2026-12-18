// What changed's detail and place (design 7.3, Phase 3B build B5b), in a browser on the history the test serves: the reviewer's path
// (open a change, read Before and Now, open the source at its line, Correct, a result arrives, the note is kept), a value of many
// lines folded to its change and nothing wider than the window, and the view and the chosen change kept across another screen.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";

const MANY = ["Intro line", "Kept line one", "Kept line two", "Kept line three", "Price is 40", "Closing line"];
const op = (index: number, over: Record<string, unknown> = {}) => ({
  index,
  op: "record.set",
  status: "applied",
  reason: null,
  group: `op${index}`,
  title: "Pay the printer",
  meta: { owners: [], field: "text", value: "Pay the printer on Friday", before: "Pay the printer", after: "Pay the printer on Friday" },
  evidence: { quote: "please pay on Friday" },
  record: { kind: "action", id: "ACT-1" },
  ask: null,
  ...over,
});
const change = (n: number, title: string, ops: unknown[], over: Record<string, unknown> = {}) => ({
  id: `REQ-${n}`,
  version: 1,
  state: "done",
  views: ["unchecked"],
  review: "unchecked",
  created_at: `2026-10-0${n}T09:00:00Z`,
  dismissed: false,
  first_go: false,
  stage_task: false,
  refused: false,
  waiting: null,
  note: null,
  source: "SRC-1",
  source_title: title,
  changeset: { id: `CS-${n}`, summary: "", status: "applied", reviewed: false, trust: "untrusted", ops },
  ...over,
});
const SOURCE = {
  id: "SRC-1",
  title: "Email from the printer",
  kind: "pasted",
  trust: "untrusted",
  received_at: "2026-10-09T14:00:00Z",
  url: null,
  text: Array.from({ length: 80 }, (_, i) => (i === 61 ? "please pay on Friday" : `Filler line ${i + 1}`)).join("\n"),
};

type State = { rows: unknown[]; asked: number };

/** Serves the history, one source and the change route; the live stream ends at once and reconnects, so each reconnect is one background update. */
async function serve(page: Page, state: State, sent: string[] = []) {
  await page.route("**/api/changes", (route) => {
    state.asked += 1;
    return route.fulfill({ json: state.rows });
  });
  await page.route("**/api/sources/SRC-1", (route) => route.fulfill({ json: SOURCE }));
  await page.route("**/api/events", (route) => route.fulfill({ status: 200, contentType: "text/event-stream", body: "event: hello\ndata: {}\n\n" }));
  await page.route("**/api/items/action/ACT-1/change", async (route) => {
    sent.push(route.request().postData() ?? "");
    await route.fulfill({ json: { ok: "ACT-1", request: null, signal: "SIG-1" } });
  });
}

async function arrive(state: State, rows: unknown[]) {
  state.rows = rows;
  const asked = state.asked;
  await expect.poll(() => state.asked, { message: "the history was asked for again" }).toBeGreaterThan(asked);
}

const noSideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);

test.describe("B5b.6: the reviewer's path through one change", () => {
  test("open a change, read Before and Now, open the source at its line, Correct, a result arrives, the note is kept", async ({ page }) => {
    const sent: string[] = [];
    const first = change(1, "Printer mail", [op(0), op(1, { title: "Price", meta: { owners: [], field: "text", value: MANY.join("\n").replace("40", "45"), before: MANY.join("\n"), after: MANY.join("\n").replace("40", "45") }, record: { kind: "action", id: "ACT-2" } })]);
    const state: State = { rows: [first], asked: 0 };
    await serve(page, state, sent);
    await page.setViewportSize({ width: 1440, height: 900 });
    await openScreen(page, "work/changed");
    const pane = page.getByRole("complementary", { name: "Printer mail" });
    await expect(pane).toBeVisible();

    // Before and Now: the value and what it was, side by side, the lines that did not change folded behind one control.
    const first_bn = pane.locator("[data-before-now]").first();
    await expect(first_bn.locator('[data-side="before"]')).toContainText("Pay the printer");
    await expect(first_bn.locator('[data-side="now"]')).toContainText("Pay the printer on Friday");
    const many = pane.locator("[data-before-now]").nth(1);
    await expect(many.locator("[data-fold]")).toHaveText("Show 4 unchanged lines");
    await expect(many.locator("del")).toContainText("Price is 40");
    await expect(many.locator("ins")).toContainText("Price is 45");
    await expect(many.locator("[data-fold]")).toBeVisible();
    await many.locator("[data-fold]").click();
    await expect(many.locator('[data-side="now"]')).toContainText("Kept line two");
    expect(await noSideways(page), "no sideways scroll").toBe(true);

    // The source opens at its line: the box is scrolled to the quote and the quote is marked and inside the box.
    await pane.getByRole("button", { name: "Show source" }).first().click();
    await expect(pane.locator("[data-quote-line]")).toHaveText("Quoted at line 62 of 80");
    const box = pane.locator(".source-text");
    await expect(box.locator("mark")).toContainText("please pay on Friday");
    const where = await box.evaluate((el) => {
      const mark = el.querySelector("mark")!.getBoundingClientRect();
      const area = el.getBoundingClientRect();
      return { scrolled: el.scrollTop, markTop: mark.top - area.top, markBottom: area.bottom - mark.bottom, editable: !!el.querySelector("input, textarea, [contenteditable]") };
    });
    expect(where.scrolled, "the box was scrolled down to the quote").toBeGreaterThan(0);
    expect(where.markTop, "the quote is inside the box, top").toBeGreaterThanOrEqual(0);
    expect(where.markBottom, "the quote is inside the box, bottom").toBeGreaterThanOrEqual(0);
    expect(where.editable, "read-only").toBe(false);

    // Correct opens beside the item and its evidence.
    await pane.getByRole("button", { name: "More actions for Pay the printer" }).click();
    await page.getByRole("menuitem", { name: "Correct" }).click();
    const note = pane.getByRole("textbox", { name: /What should .* do differently about: Pay the printer/ });
    await expect(note).toBeFocused();
    const form = pane.locator("form.note-box");
    await expect(form.locator(".correct-context")).toContainText("please pay on Friday");
    const sides = await form.evaluate((el) => {
      const a = el.querySelector(".correct-context")!.getBoundingClientRect();
      const b = el.querySelector(".correct-fields")!.getBoundingClientRect();
      return { stacked: b.top >= a.bottom - 1, sameRow: Math.abs(a.top - b.top) < 4, width: el.getBoundingClientRect().width, within: a.right <= el.getBoundingClientRect().right + 1 && b.right <= el.getBoundingClientRect().right + 1 };
    });
    // The pane is narrow: where the two do not fit side by side (under 32rem) they stack, never squeezed; where they fit they share a row.
    expect(sides.sameRow || sides.stacked, `the evidence is beside or above the note (form ${Math.round(sides.width)}px wide)`).toBe(true);
    expect(sides.within).toBe(true);
    await note.fill("Make it Monday");

    // A result arrives while the note is being written: it waits behind one line, and the note is as it was.
    await arrive(state, [change(2, "A newer result", [op(0)]), first]);
    await expect(page.getByRole("button", { name: "Show 1 new item" })).toBeVisible();
    await expect(page.getByRole("listitem", { name: "A newer result" })).toHaveCount(0);
    await expect(note).toHaveValue("Make it Monday");
    await expect(note).toBeFocused();
    expect(await noSideways(page)).toBe(true);

    // Sent as it was written, one receipt.
    await form.getByRole("button", { name: "Send correction" }).click();
    await expect.poll(() => sent.length).toBe(1);
    expect(JSON.parse(sent[0])).toEqual({ note: "Make it Monday" });
  });

  for (const width of [390, 768]) {
    test(`at ${width}px the detail, Before and Now and the note are no wider than the window`, async ({ page }) => {
      const first = change(1, "Printer mail", [op(0), op(1, { title: "Price", meta: { owners: [], field: "text", value: MANY.join("\n").replace("40", "45"), before: MANY.join("\n"), after: MANY.join("\n").replace("40", "45") }, record: { kind: "action", id: "ACT-2" } })]);
      await serve(page, { rows: [first], asked: 0 });
      await page.setViewportSize({ width, height: 900 });
      await openScreen(page, "work/changed");
      await page.getByRole("listitem", { name: "Printer mail" }).click();
      const pane = page.getByRole("dialog").or(page.getByRole("complementary", { name: "Printer mail" })).first();
      await expect(pane.locator("[data-before-now]").first()).toBeVisible();
      expect(await noSideways(page)).toBe(true);
      await pane.getByRole("button", { name: "More actions for Pay the printer" }).click();
      await page.getByRole("menuitem", { name: "Correct" }).click();
      await expect(pane.getByRole("textbox", { name: /What should/ })).toBeVisible();
      expect(await noSideways(page)).toBe(true);
    });
  }
});

test.describe("B5b.2: the view and the chosen change are kept across another screen", () => {
  test("choose Unchecked and the second change, go to Today and come back: both are as they were", async ({ page }) => {
    const rows = [
      change(3, "Third", [op(0)]),
      change(2, "Second", [op(0)]),
      change(1, "First", [op(0)], { views: ["checked"], review: "checked" }),
    ];
    await serve(page, { rows, asked: 0 });
    await page.setViewportSize({ width: 1440, height: 900 });
    await openScreen(page, "work/changed");
    await page.getByRole("button", { name: "Unchecked" }).click();
    await expect(page.getByRole("listitem", { name: "First" })).toHaveCount(0);
    await page.getByRole("listitem", { name: "Second" }).click();
    await expect(page.locator("[aria-current][data-choice]")).toHaveAttribute("data-choice", "REQ-2");
    await page.evaluate(() => {
      window.location.hash = "today";
    });
    await expect(page.getByRole("heading", { level: 1 }).first()).not.toHaveText("What changed");
    await page.evaluate(() => {
      window.location.hash = "work/changed";
    });
    await expect(page.getByRole("heading", { level: 1, name: "What changed" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Unchecked" })).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator("[aria-current][data-choice]")).toHaveAttribute("data-choice", "REQ-2");
  });
});
