// What a correction leaves on Today's review (design 7.7, build B3): the replacement settles once, in place, announced, with the
// cursor on it; Escape, Close and Back return to the same row at every width; reopening restores the last item seen, in the rail and
// in the sheet, and an item that is gone falls back to its neighbour; a correction note being written survives work arriving, and a
// conflicting update offers a choice with the text kept. The queue is served by the test (as the review-shell spec does), so what is
// checked is the screen's behaviour on the data the engine sends, which `tests/test_review_batches.py` and
// `tests/test_correction_replay.py` prove the engine sends.
import { expect, type Locator, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";
import { PANE_FROM } from "../src/lib/widths";

const base = { untrusted: false, unpriced: 0, actions: [] as string[], questions: [] as string[], outcome: {}, count: 1 };
const title = { kind: "email", person_name: "Robin Sample", topic: "the autumn catalogue print run" };
const batchItem = (cs: string, n: number, text: string, over: Record<string, unknown> = {}) => ({
  ...base,
  key: `item:${cs}:${n}`,
  group: "review",
  kind: "batch_item",
  what: "question",
  text,
  request: cs === "CS-1" ? "REQ-1" : "REQ-2",
  changeset: cs,
  op: n,
  person_name: "Robin Sample",
  ...over,
});
const reviewLine = (n: 1 | 2, items: unknown[], over: Record<string, unknown> = {}) => ({
  ...base,
  key: `review:REQ-${n}`,
  group: "review",
  kind: "review",
  count: items.length,
  request: `REQ-${n}`,
  changeset: `CS-${n}`,
  changesets: [`CS-${n}`],
  outcome: { questions: items.length },
  title,
  items,
  ...over,
});
const decision = { ...base, key: "decision:Q-1", group: "decide", kind: "decision", text: "Cover finish for the hardcover: matte or soft-touch?", question: "Q-1" };

const PAPER = "Which paper stock for the cover?";
const FILES = "When does the printer need the final files?";
const JACKET = "Who signs off the jacket copy?";
const FILES_AGAIN = "By what date must the printer have the final files?";
const three = reviewLine(1, [batchItem("CS-1", 0, PAPER), batchItem("CS-1", 1, FILES), batchItem("CS-1", 2, JACKET)]);
const settled = reviewLine(2, [batchItem("CS-1", 0, PAPER), batchItem("CS-2", 0, FILES_AGAIN, { request: "REQ-2" }), batchItem("CS-1", 2, JACKET)], {
  changesets: ["CS-2", "CS-1"],
  replaces: ["review:REQ-1"],
});

const rowOf = (page: Page) => page.locator('[data-queue-line="review"]');
const panelOf = (page: Page, width: number) => (width >= PANE_FROM ? page.locator("[data-queue-inspector]") : page.locator("[data-review-sheet]"));

/** Serves Today with the queue as `state.lines` now says; every write the review makes is logged and answered as the server does. */
type State = { lines: unknown[]; asked: number };
async function serve(page: Page, state: State, log: string[] = [], onSend?: () => void) {
  await page.route("**/api/today/queue**", (route) => {
    state.asked += 1;
    return route.fulfill({ json: state.lines });
  });
  // The live stream says "hello" each time it connects, and the page then asks for everything again; served as a stream that ends at
  // once, it reconnects every few seconds, so each reconnect is one background update of the kind a server's change brings.
  await page.route("**/api/events", (route) => route.fulfill({ status: 200, contentType: "text/event-stream", body: "event: hello\ndata: {}\n\n" }));
  await page.route("**/api/changes", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/changesets/**", async (route) => {
    const r = route.request();
    if (r.method() === "POST") {
      log.push(`${new URL(r.url()).pathname.replace(/.*\/api\//, "")} ${r.postData() ?? ""}`);
      if (/send-back$/.test(r.url())) onSend?.();
    }
    await route.fulfill({ json: { request: "REQ-2", changesets: ["CS-1"], signals: [], acts: [], retired: null } });
  });
}
async function open(page: Page, width: number, height = 900) {
  await page.setViewportSize({ width, height });
  await openScreen(page, "today");
  await expect(rowOf(page)).toBeVisible();
  await rowOf(page).getByRole("button", { name: "Look over", exact: true }).click();
  await expect(page.locator("[data-batch-detail]")).toBeVisible();
}
const itemTexts = (scope: Locator) => scope.locator("[data-batch-item] > span:nth-child(2)").allInnerTexts();
const itemKeys = (scope: Locator) => scope.locator("[data-batch-item]").evaluateAll((all) => all.map((e) => (e as HTMLElement).dataset.itemKey));
/** Work arrives: the queue changes, and the page asks for it again as it does when the live stream reconnects. */
async function arrive(state: State, lines: unknown[]) {
  state.lines = lines;
  const asked = state.asked;
  await expect.poll(() => state.asked, { message: "the queue was asked for again" }).toBeGreaterThan(asked);
}

test.describe("B3.1: a correction settles once, in place, announced, with the cursor on the replacement", () => {
  for (const [width, height] of [[1440, 900], [390, 844]] as [number, number][]) {
    test(`at ${width}px correcting one of three questions leaves the other two with their ids, one replacement, one line, one receipt and the cursor on the new item`, async ({ page }) => {
      const state: State = { lines: [decision, three], asked: 0 };
      const log: string[] = [];
      await serve(page, state, log, () => {
        state.lines = [decision, settled];
      });
      await open(page, width, height);
      const panel = panelOf(page, width);
      await panel.getByRole("button", { name: `Correct: ${FILES}`, exact: true }).click();
      await panel.getByRole("textbox").fill("Ask it as a date.");
      await panel.getByRole("button", { name: "Send correction", exact: true }).click();
      await expect.poll(() => log.filter((l) => l.startsWith("changesets/CS-1/send-back")).length).toBe(1);
      // The queue now says the correction settled: the open panel follows to the line that replaces its own.
      await expect(panel.locator('[data-item-key="item:CS-2:0"]')).toBeVisible();
      await expect(panel).toBeVisible();
      expect(await itemTexts(panel)).toEqual([PAPER, FILES_AGAIN, JACKET]);
      expect(await itemKeys(panel), "the kept questions keep their ids; the replacement is new").toEqual(["item:CS-1:0", "item:CS-2:0", "item:CS-1:2"]);
      await expect(rowOf(page), "one line for the review").toHaveCount(1);
      await expect(rowOf(page)).toHaveAttribute("data-line-key", "review:REQ-2");
      // The person is told, politely, and the cursor is on the replacement, not on the page.
      const said = panel.locator("[role=status][aria-live=polite]").filter({ hasText: /Your correction is ready/ });
      await expect(said).toContainText(FILES_AGAIN);
      await expect(panel.locator('[data-item-key="item:CS-2:0"]')).toBeFocused();
      await expect(page.locator("[data-toast]"), "one receipt").toHaveCount(1);
      expect(new URL(page.url()).hash).toBe("#today");
    });
  }

  test("when the correction adds nothing the cursor goes to the nearest item that is left, and the panel says why", async ({ page }) => {
    const state: State = { lines: [decision, three], asked: 0 };
    await serve(page, state, [], () => {
      state.lines = [decision, reviewLine(2, [batchItem("CS-1", 0, PAPER), batchItem("CS-1", 2, JACKET)], { changesets: ["CS-1"], replaces: ["review:REQ-1"] })];
    });
    await open(page, 1440);
    const panel = panelOf(page, 1440);
    await panel.getByRole("button", { name: `Correct: ${FILES}`, exact: true }).click();
    await panel.getByRole("textbox").fill("It is the same as the first.");
    await panel.getByRole("button", { name: "Send correction", exact: true }).click();
    await expect(panel.locator("[role=status]").filter({ hasText: /added nothing new, so you are on the nearest item/ })).toBeVisible();
    await expect(panel.locator('[data-item-key="item:CS-1:2"], [data-item-key="item:CS-1:0"]').first()).toBeVisible();
    await expect.poll(() => page.evaluate(() => document.activeElement?.closest("[data-item-key]")?.getAttribute("data-item-key") ?? "")).toMatch(/^item:CS-1:/);
  });
});

test.describe("B3.2: Escape, Close and Back return to the same row, and reopening restores the last item seen", () => {
  const LONG = 41;
  const many = (n: number) => batchItem("CS-9", n, `Send the spine options for edition ${n + 1}`, { what: "action", request: "REQ-9" });
  const longReview = (skip: number[] = []) =>
    reviewLine(1, Array.from({ length: LONG }, (_, n) => n).filter((n) => !skip.includes(n)).map(many), {
      key: "review:REQ-9",
      request: "REQ-9",
      changeset: "CS-9",
      changesets: ["CS-9"],
      outcome: { actions_added: LONG },
    });

  for (const width of [1280, 1440, 1680, 1000, 390]) {
    test(`at ${width}px Escape returns the cursor to the same row, and where there is a panel to close, Close and Back do too`, async ({ page }) => {
      await serve(page, { lines: [decision, longReview()], asked: 0 });
      await open(page, width, width === 390 ? 844 : 900);
      const panel = panelOf(page, width);
      const row = rowOf(page);
      const backInRow = async () => {
        await expect.poll(() => row.evaluate((e) => e.contains(document.activeElement)), { message: "the cursor is back in the same row" }).toBe(true);
        expect(new URL(page.url()).hash).toBe("#today");
      };
      const reopen = async () => {
        await row.getByRole("button", { name: "Look over", exact: true }).click();
        await expect(panel).toBeVisible();
        await expect(page.locator("[data-batch-detail]")).toBeVisible();
      };
      if (width >= 1680) {
        // The inspector beside the queue is always open: the cursor is put in it by the person (it stays on the row clicked until then).
        await panel.locator("[data-batch-item]").first().focus();
      }
      // On open the cursor is in the panel.
      await expect.poll(() => panel.evaluate((e) => e.contains(document.activeElement)), { message: "focus starts in the review" }).toBe(true);
      await page.keyboard.press("Escape");
      if (width >= 1680) {
        // From 1680px the panel is the screen's own inspector: it is never closed, and Escape puts the cursor on the row it shows.
        await backInRow();
        await expect(panel).toBeVisible();
        return;
      }
      await expect(panel).toBeHidden();
      await backInRow();
      await reopen();
      await panel.getByRole("button", { name: "Close", exact: true }).click();
      await expect(panel).toBeHidden();
      await backInRow();
      await reopen();
      const entries = await page.evaluate(() => window.history.length);
      await page.goBack();
      await expect(panel).toBeHidden();
      await backInRow();
      expect(await page.evaluate(() => window.history.length)).toBe(entries);
    });
  }

  for (const [width, height] of [[1440, 900], [390, 844]] as [number, number][]) {
    test(`at ${width}px reopening brings back the last item seen, and an item that is gone falls back to its nearest neighbour, also after a reload`, async ({ page }) => {
      const state: State = { lines: [decision, longReview()], asked: 0 };
      await serve(page, state);
      await open(page, width, height);
      const panel = panelOf(page, width);
      const target = panel.locator("[data-batch-item]").nth(30);
      await target.scrollIntoViewIfNeeded();
      // Let the position be read (the review notes its place once scrolling rests).
      await expect.poll(() => page.evaluate(() => window.sessionStorage.getItem("thimbleby.review.place") ?? "")).toContain("item:CS-9:");
      await panel.getByRole("button", { name: "Close", exact: true }).click();
      await expect(panel).toBeHidden();
      await rowOf(page).getByRole("button", { name: "Look over", exact: true }).click();
      await expect(panel.locator('[data-item-key="item:CS-9:30"]'), "the last item seen is in view").toBeInViewport();
      // The item it was left at has gone: the nearest one that is left is in view, not the top of the list.
      await panel.getByRole("button", { name: "Close", exact: true }).click();
      const seen = await page.evaluate(() => JSON.parse(window.sessionStorage.getItem("thimbleby.review.place")!)["review:REQ-9"].item as string);
      const gone = Number(seen.split(":").pop());
      state.lines = [decision, longReview([gone])];
      await rowOf(page).getByRole("button", { name: "Look over", exact: true }).click();
      await expect(panel.locator(`[data-item-key="item:CS-9:${gone + 1}"]`), "the neighbour of the item that went is in view").toBeInViewport();
      // And a reload keeps the place.
      await page.reload();
      await expect(rowOf(page)).toBeVisible();
      await rowOf(page).getByRole("button", { name: "Look over", exact: true }).click();
      await expect(panel.locator(`[data-item-key="item:CS-9:${gone + 1}"]`)).toBeInViewport();
    });
  }
});

test.describe("B3.3: a correction note being written survives work arriving, and a conflicting update offers a choice", () => {
  const NOTE = "Ask it as a date, and name who needs the files.";
  const another = { ...base, key: "review:REQ-7", group: "review", kind: "review", count: 1, request: "REQ-7", changeset: "CS-7", changesets: ["CS-7"], outcome: { questions: 1 }, title, items: [batchItem("CS-7", 0, "Is the dedication final?", { request: "REQ-7" })] };

  for (const [width, height] of [[1440, 900], [390, 844]] as [number, number][]) {
    test(`at ${width}px a note typed on one item is still there, in the same field with the cursor, when new work arrives and Today is read again`, async ({ page }) => {
      const state: State = { lines: [decision, three], asked: 0 };
      await serve(page, state);
      await open(page, width, height);
      const panel = panelOf(page, width);
      await panel.getByRole("button", { name: `Correct: ${FILES}`, exact: true }).click();
      const field = panel.getByRole("textbox");
      await field.fill(NOTE);
      // New work arrives (another batch, and the settled replacement of a different correction) while the note is open.
      await arrive(state, [decision, three, another]);
      await expect.poll(() => page.evaluate(() => document.activeElement?.tagName)).toBe("TEXTAREA");
      await expect(field).toHaveValue(NOTE);
      await expect(field).toBeFocused();
    });

    test(`at ${width}px a note whose item leaves the data is kept with the choice to keep it or use the update, and an item whose words changed offers it too`, async ({ page }) => {
      const state: State = { lines: [decision, three], asked: 0 };
      await serve(page, state);
      await open(page, width, height);
      const panel = panelOf(page, width);
      await panel.getByRole("button", { name: `Correct: ${FILES}`, exact: true }).click();
      await panel.getByRole("textbox").fill(NOTE);
      // The item went from the data (another try of the same request settled without it).
      await arrive(state, [decision, reviewLine(1, [batchItem("CS-1", 0, PAPER), batchItem("CS-1", 2, JACKET)])]);
      const kept = panel.locator("[data-kept-note]");
      await expect(kept.getByRole("textbox")).toHaveValue(NOTE);
      await expect(kept).toContainText(/no longer in the list\. Your note is kept here/);
      await kept.getByRole("button", { name: "Keep my note" }).click();
      await expect(kept.getByRole("textbox")).toHaveValue(NOTE);
      await expect(kept).not.toContainText(/no longer in the list/);
      await kept.getByRole("button", { name: "Discard my note" }).click();
      await expect(kept).toHaveCount(0);
    });

    test(`at ${width}px an item whose words changed under a note offers the same choice, with the note kept`, async ({ page }) => {
      const state: State = { lines: [decision, three], asked: 0 };
      await serve(page, state);
      await open(page, width, height);
      const panel = panelOf(page, width);
      await panel.getByRole("button", { name: `Correct: ${FILES}`, exact: true }).click();
      await panel.getByRole("textbox").fill(NOTE);
      await arrive(state, [decision, reviewLine(1, [batchItem("CS-1", 0, PAPER), batchItem("CS-1", 1, `${FILES} Answer by Friday.`), batchItem("CS-1", 2, JACKET)])]);
      const conflict = panel.locator("[data-note-conflict]");
      await expect(conflict).toContainText(/changed while you were writing\. Your note is kept\./);
      await expect(panel.getByRole("textbox")).toHaveValue(NOTE);
      await conflict.getByRole("button", { name: "Keep my note" }).click();
      await expect(conflict).toHaveCount(0);
      await expect(panel.getByRole("textbox")).toHaveValue(NOTE);
    });
  }
});
