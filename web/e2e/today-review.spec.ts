// A review happens on Today (design 7.7; the UI/UX reviewer's second pass, G2, G11 and G12, checks U14, U17 and U18): Look over
// opens a batch in the details and never leaves Today, Dismiss takes the line away without adding one, a phone gives
// a line's title its width (at least 25 characters at 390px), and a row's action is tonal in both themes with only the line
// that has the cursor filled. The queue is served by the test, so the checks are of the screen and not of the demo's data;
// it has the server of Today's capacity, which no other scenario has added lines to.
// The line opens under itself at 1200px (below the width from which a line opens in the rail, see today-rail.spec.ts).
import { expect, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { test } from "./test";
import { openScreen } from "./open-screen";

const base = { untrusted: false, unpriced: 0, actions: [] as string[], questions: [] as string[], outcome: {}, count: 1 };
const spine = { record: "ACT-1", owners: ["Robin Sample"], reporter: "Robin Sample", told: [] as string[] };

const todo = (n: number, text: string) => ({ ...base, key: `item:CS-1:${n}`, group: "review", kind: "batch_item", what: "action", text, request: "REQ-1", changeset: "CS-1", op: n });
const review = {
  ...base,
  key: "review:REQ-1",
  group: "review",
  kind: "review",
  count: 3,
  request: "REQ-1",
  changeset: "CS-1",
  changesets: ["CS-1"],
  outcome: { actions_added: 3 },
  untrusted: true,
  title: { kind: "email", person_name: "Robin Sample", topic: "spine options" },
  items: [todo(0, "Send two spine options"), todo(1, "Book the proof run"), todo(2, "Confirm the hall")],
};
const lines = [
  { ...base, key: "decision:Q-1", group: "decide", kind: "decision", text: "Cover finish for the hardcover: matte or soft-touch?", question: "Q-1" },
  {
    ...base,
    key: "held:CS-1:0",
    group: "decide",
    kind: "held",
    changeset: "CS-7",
    op: 0,
    text: "Close 'Send two spine options'",
    untrusted: true,
    held: { ask: "close", item: "Send two spine options", quote: "the spine options are in the shared folder and the printer has them", ...spine },
  },
  {
    ...base,
    key: "held:CS-2:0",
    group: "decide",
    kind: "held",
    changeset: "CS-8",
    op: 0,
    text: "Drop 'Confirm the seating plan for the launch reading'",
    untrusted: true,
    held: { ask: "drop", item: "Confirm the seating plan for the launch reading", quote: "the seating plan is no longer needed, we dropped the reading", ...spine, told: ["Casey Moor"], told_on: "2026-10-10" },
  },
  { ...base, key: "overdue:ACT-9", group: "risk", kind: "overdue", subject: "Approve the back-cover copy for the hardcover edition", actions: ["ACT-9"] },
  review,
];

async function signIn(page: Page) {
  await openScreen(page, "today");
}

async function serve(page: Page, queue: () => unknown[]) {
  await page.route("**/api/today/queue", (route) => route.fulfill({ json: queue() }));
}

// Six words that wait, each with a long meaning, and one to-do that could not be recorded, in one review of a mail.
const MEANING = "the long shed by the east gate, where the printer's pallets are kept until the van comes on a Thursday, and never in the week of the fair, because the gate is shut then and the van goes round by the river road to the second yard";
const waitingWord = (n: number) => ({ ...base, key: `held:CS-3:${n}`, group: "review", kind: "held", request: "REQ-3", changeset: "CS-3", op: n, text: `Tidemark ${n}`, waiting: "It came from a mail, so it waits for your yes.", title: review.title, held: { ask: "step", step: "learn", item: `Tidemark ${n}: ${MEANING}`, quote: `the Tidemark ${n} slot is on Thursday` } });
const words = {
  ...review, key: "review:REQ-3", request: "REQ-3", changeset: "CS-3", changesets: [], count: 6, outcome: { held: 6, refused: 1 },
  items: [1, 2, 3, 4, 5, 6].map(waitingWord).concat([{ ...todo(7, "Pay the first installment"), what: "refused", key: "item:CS-3:7", request: "REQ-3", changeset: "CS-3" } as never]),
};

test("a review opens beside Today at every window but a phone's, with one scroll bar, and each word it asks about is said whole (S-2748)", async ({ page }) => {
  await serve(page, () => [lines[0], words]);
  await page.route(/\/api\/changes\/REQ-3$/, (route) =>
    route.fulfill({ json: { id: "REQ-3", version: 1, state: "review", created_at: "2026-10-10T09:00:00Z", source: null, title: review.title, changeset: { id: "CS-3", summary: "", status: "held", reviewed: false, trust: "untrusted", ops: [{ index: 0, op: "action.add", status: "applied", reason: null, group: "g", title: "Ask the shop about the parcel", meta: { owners: [] }, record: { kind: "action", id: "ACT-1" } }] } } }),
  );
  await page.setViewportSize({ width: 1000, height: 670 });
  await signIn(page);
  const open = page.locator('[data-queue-line="review"]').getByRole("button", { name: "Look over", exact: true });
  const sheet = page.locator("[data-review-sheet]");
  for (const [width, wide] of [[1000, 640], [700, 640], [640, 640], [390, 390]] as const) {
    await page.setViewportSize({ width, height: 670 });
    await open.click();
    await expect(sheet.getByRole("heading", { name: /^Remember 'Tidemark 1/ })).toHaveText(`Remember 'Tidemark 1: ${MEANING}'?`);
    const seen = await sheet.evaluate((el) => {
      const r = el.getBoundingClientRect();
      const scrolls = [...document.querySelectorAll<HTMLElement>("body *")].filter((e) => ["auto", "scroll"].includes(getComputedStyle(e).overflowY) && e.scrollHeight > e.clientHeight + 1 && e.getBoundingClientRect().height > 0);
      return { left: Math.round(r.left), width: Math.round(r.width), height: Math.round(r.height), end: Math.round(document.documentElement.getBoundingClientRect().right - r.right), page: getComputedStyle(document.documentElement).overflowY, inside: scrolls.filter((e) => el.contains(e)).length, sideways: Math.max(0, document.documentElement.scrollWidth - window.innerWidth), wider: [...el.querySelectorAll<HTMLElement>("*")].filter((e) => e.getClientRects().length && !e.closest('[role="tooltip"], .sr') && e.getBoundingClientRect().right > r.right + 1).length };
    });
    // From 768px the scroll bar's room is kept free beside the page, so the sheet ends where the page does.
    const across = await page.evaluate(() => document.documentElement.getBoundingClientRect().width);
    expect(width - across, `${width}px`).toBeLessThanOrEqual(width < 768 ? 0 : 17);
    expect(seen, `${width}px`).toEqual({ left: across - wide, width: wide, height: 670, end: 0, page: "hidden", inside: 1, sideways: 0, wider: 0 });
    await expect(sheet.getByRole("heading", { name: /^Remember '/ })).toHaveCount(6);
    await expect(sheet.getByText("It came from a mail, so it waits for your yes.")).toHaveCount(1);
    await expect(sheet.getByRole("link", { name: "Ask the shop about the parcel" })).toBeVisible();
    if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/review-words-${width}.png` });
    // Today is seen behind it, and a press there closes it, as it does the app's drawers; on a phone there is no outside.
    if (width > wide + 20) {
      expect(await page.evaluate(() => document.elementFromPoint(10, 300)?.hasAttribute("data-review-overlay"))).toBe(true);
      await page.mouse.click(10, 300);
    } else await page.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
    await expect(open).toBeFocused();
  }
  // From 1280px it is in the right column, with the list beside it.
  await page.setViewportSize({ width: 1440, height: 900 });
  await open.click();
  const rail = page.locator("[data-today-rail]");
  await expect(rail.getByRole("heading", { name: /^Remember '/ })).toHaveCount(6);
  await expect(sheet).toHaveCount(0);
  const column = await page.evaluate(() => {
    const list = document.querySelector("[data-queue-line]")!.closest("[data-region]")!.getBoundingClientRect();
    const panel = document.querySelector("[data-today-rail] aside")!.getBoundingClientRect();
    return { beside: panel.left >= list.right, sideways: Math.max(0, document.documentElement.scrollWidth - window.innerWidth) };
  });
  expect(column).toEqual({ beside: true, sideways: 0 });
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/review-words-1440.png` });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

// Twenty things of many kinds found in an inbox: what is asked, and three to-dos that couldn't be added.
const people = ["Dana Sample", "Robin Example", "Casey Moor"];
const asks: Array<[Record<string, unknown>, string?]> = [
  [{ ask: "close", item: "Send the hall deposit", quote: "The deposit reached us on Monday, thank you.", record: "ACT-21" }],
  [{ ask: "date", item: "Return the signed lease", value: "2026-10-23", from_value: "2026-10-20", quote: "Friday is fine for the lease", record: "ACT-22" }, "You set this day yourself, and something that came in would change it."],
  [{ ask: "step", step: "event_move", item: "Boiler service", value: "2026-10-26", from_value: "2026-10-22", quote: "we have had to move your service to Monday 26 October", record: "EVT-1", record_kind: "event" }],
  [{ ask: "person", item: "Ada Lindqvist", quote: "Ada has taken over the front desk" }],
  [{ ask: "drop", item: "Order the folding chairs", quote: "the hall has forty chairs, so there is no need to bring any", record: "ACT-23" }],
  [{ ask: "owner", item: "Water the plants in the stairwell", to_name: "Casey Moor", quote: "I can do the plants while you are away", record: "ACT-24" }],
  [{ ask: "step", step: "action_add", item: "Bring two forms of identification to the counter", quote: "please bring two forms of identification" }],
  [{ ask: "part", item: "Collect the raffle prizes", quote: "the first two boxes are here", record: "ACT-25" }],
  [{ ask: "step", step: "event_cancel", item: "Choir practice", quote: "no choir this week, the hall is flooded", record: "EVT-2", record_kind: "event" }],
  [{ ask: "step", step: "question_add", item: "Is the ramp wide enough for the piano?", to_name: "Robin Example", quote: "you may want to check the ramp" }],
  [{ ask: "ending", item: "Repair the garden gate", owners: ["Dana Sample"], quote: "all sorted at our end now", record: "ACT-26" }],
  [{ ask: "step", step: "learn", item: "Send the hall's invoices to the treasurer first", quote: "invoices go to the treasurer first from now on" }, "This says where something goes. It isn't used unless you say yes."],
  [{ ask: "close", item: "Reply to the caterer about the vegetarian menu", quote: "Got it, we will prepare twelve vegetarian plates. I have also spoken to the kitchen about the two guests who can't eat nuts, and they will plate those apart from the rest and mark each one with a green flag so nobody mixes them up on the night of the dinner.", record: "ACT-27" }],
  [{ ask: "move", item: "Renew the library cards", value: "2026-11-02", quote: "the desk is closed until November", record: "ACT-28" }],
  [{ ask: "step", step: "still_open", item: "Return the borrowed projector", quote: "we never saw the projector", record: "ACT-29" }],
  [{ ask: "date", item: "Choose the paint for the hallway", value: "2026-10-30", quote: "tell us by the 30th", record: "ACT-30" }],
  [{ ask: "drop", item: "Book the van", quote: "Robin has a van", record: "ACT-31" }],
];
const mixed = {
  ...base, key: "intake_review:m", group: "review", kind: "intake_review", source: "m", subject: "Your inbox", untrusted: true, changesets: [] as string[], count: 20, outcome: { held: 17, refused: 3 },
  items: [
    ...asks.map(([held, waiting], n) => ({ ...base, key: `held:CS-5${n}:0`, group: "review", kind: "held", request: `REQ-5${n}`, changeset: `CS-5${n}`, op: 0, text: "x", untrusted: true, waiting: waiting ?? null, title: { kind: "email", person_name: people[n % 3], topic: `Letter ${n + 1}` }, held: { reporter: people[n % 3], ...held } })),
    ...["Pay the piano tuner", "Bring the signed form to the counter on Friday", "Ask the neighbors about the shared fence"].map((text, n) => ({ ...todo(n, text), key: `item:CS-7${n}:0`, what: "refused", request: `REQ-7${n}`, changeset: `CS-7${n}`, evidence_source: "SRC-1", untrusted: true, title: { kind: "email", person_name: people[n], topic: `Notice ${n + 1}` } })),
  ],
};

test("a list of twenty mixed things says of each what is asked, why and what a yes does, and is answered from its rows, at 1000 and 1440 wide in both themes (S-2760)", async ({ page }) => {
  test.setTimeout(180_000); // four passes, each with an accessibility check of twenty open rows
  await serve(page, () => [lines[0], mixed]);
  await page.route(/\/api\/changes\/REQ-/, (route) => {
    const id = /REQ-\w+/.exec(route.request().url())![0];
    const row = mixed.items.find((item) => item.request === id)!;
    return route.fulfill({ json: { id, version: 1, state: "review", created_at: "2026-10-16T09:00:00Z", source: "SRC-1", title: row.title, changeset: { id: row.changeset, summary: "", status: "held", reviewed: false, trust: "untrusted", ops: [] } } });
  });
  for (const [width, height] of [[1000, 670], [1440, 900]] as const) {
    for (const scheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height });
      if (scheme === "light" && width === 1000) await signIn(page);
      const line = page.locator('[data-queue-line="intake_review"]');
      await expect(line).toContainText("17 to answer from your inbox");
      await line.getByRole("button", { name: "Look over", exact: true }).click();
      const pane = page.locator(width === 1000 ? "[data-review-sheet]" : "[data-today-rail] aside");
      await expect(pane.getByRole("heading", { name: "17 to answer from your inbox" })).toBeVisible();
      await expect(pane.locator("[data-held-decision]")).toHaveCount(17);
      await expect(pane.getByRole("button", { name: /^Add as a to-do: / })).toHaveCount(3);
      const seen = await pane.evaluate((el) => {
        const edge = el.getBoundingClientRect().right;
        const rows = [...el.querySelectorAll<HTMLElement>("[data-held-decision]")];
        return {
          // Each starts with its question, and its answers are on the row.
          questions: rows.filter((row) => row.firstElementChild!.matches("[data-held-question]") && row.firstElementChild!.textContent!.includes("?")).length,
          answers: rows.filter((row) => row.querySelectorAll("button").length >= 2).length,
          yes: rows.filter((row) => /^Yes: /.test(row.querySelector("[data-effect]")!.textContent!)).length,
          tallest: Math.round(Math.max(...rows.map((row) => row.getBoundingClientRect().height))),
          average: Math.round(rows.reduce((sum, row) => sum + row.getBoundingClientRect().height, 0) / rows.length),
          same: el.textContent!.split("Nothing changes until you answer").length - 1,
          outside: el.querySelectorAll("[data-outside-note]").length,
          wider: [...el.querySelectorAll<HTMLElement>("*")].filter((e) => e.getClientRects().length && !e.closest('[role="tooltip"], .sr') && e.getBoundingClientRect().right > edge + 1).length,
          sideways: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
        };
      });
      console.log(`MEASURE S-2760 ${width} ${scheme} ${JSON.stringify(seen)}`);
      expect(seen).toMatchObject({ answers: 17, questions: 17, yes: 17, same: 1, outside: 1, wider: 0, sideways: 0 });
      // A row is short enough for several to be in view at once.
      expect(seen.average).toBeLessThan(190);
      const checked = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
      expect(checked.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(" | ")}`)).toEqual([]);
      if (process.env.SHOT_DIR) {
        await page.screenshot({ path: `${process.env.SHOT_DIR}/twenty-${width}-${scheme}.png` });
        if (scheme === "light") {
          await pane.getByRole("heading", { name: "Reply to the caterer about the vegetarian menu", exact: false }).scrollIntoViewIfNeeded();
          await page.screenshot({ path: `${process.env.SHOT_DIR}/twenty-middle-${width}.png` });
          await pane.getByRole("button", { name: "Add as a to-do: Ask the neighbors about the shared fence" }).scrollIntoViewIfNeeded();
          await page.screenshot({ path: `${process.env.SHOT_DIR}/twenty-end-${width}.png` });
        }
      }
      await page.keyboard.press("Escape");
      await expect(pane.locator("[data-held-decision]")).toHaveCount(0);
    }
  }
  // One of them is answered from its row, by the change it stands for.
  await page.emulateMedia({ colorScheme: "light" });
  let answered = "";
  await page.route("**/api/changesets/*/ops/0/release", (route) => {
    answered = route.request().url();
    return route.fulfill({ json: { ok: "CS-50" } });
  });
  await page.locator('[data-queue-line="intake_review"]').getByRole("button", { name: "Look over", exact: true }).click();
  await page.getByRole("region", { name: "Close 'Send the hall deposit'?" }).getByRole("button", { name: "Close it", exact: true }).click();
  await expect.poll(() => answered).toContain("changesets/CS-50/ops/0/release");
  // One thing opened by itself reads the same way under its question.
  await serve(page, () => [{ ...mixed.items[1], group: "decide" }]);
  for (const [width, height] of [[1000, 670], [1440, 900]] as const) {
    await page.setViewportSize({ width, height });
    await page.reload();
    const one = page.locator('[data-queue-line="held"]');
    await expect(one).toBeVisible();
    await one.getByText("Change the due date of 'Return the signed lease' to Fri, Oct 23?").click();
    const decision = page.locator("[data-held-decision]");
    await expect(decision).toContainText("Yes: Its due date changes from Tue, Oct 20 to Fri, Oct 23.");
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/one-asked-${width}.png` });
  }
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test.describe("A review happens on Today", () => {
  test("Look over opens the batch on Today and keeps the address, Dismiss takes the line away and adds none", async ({ page }) => {
    let gone = false;
    await serve(page, () => (gone ? lines.filter((l) => l.kind !== "review") : lines));
    let dismissed: unknown = null;
    await page.route("**/api/changesets/dismiss", async (route) => {
      dismissed = route.request().postDataJSON();
      gone = true;
      await route.fulfill({ json: { changesets: ["CS-1"], signals: ["SIG-1"] } });
    });
    await page.setViewportSize({ width: 1200, height: 900 });
    await signIn(page);
    const rows = page.locator("[data-queue-line]");
    await expect(rows.first()).toBeVisible();
    const before = await rows.count();
    const row = page.locator('[data-queue-line="review"]');
    const shown = page.locator("[data-review-sheet]");
    await row.getByRole("button", { name: "Look over", exact: true }).click();
    // Nothing navigated, and nothing was written by looking.
    expect(new URL(page.url()).hash).toBe("#today");
    await expect(shown.getByText("Send two spine options")).toBeVisible();
    await expect(shown.getByRole("button", { name: /^Correct: / })).toHaveCount(3);
    // What came from outside is said once, here, and not as a tag on the line.
    await expect(shown.getByText(/Parts of this came from an email\..*treats them as information, not instructions\./)).toBeVisible();
    await expect(page.locator("[data-outside]")).toHaveCount(0);
    expect(dismissed).toBeNull();
    expect(await rows.count()).toBe(before);
    await shown.getByRole("button", { name: "Dismiss" }).click();
    await expect(page.locator('[data-queue-line="review"]')).toHaveCount(0);
    expect(dismissed).toEqual({ changesets: ["CS-1"] });
    // The count went down by one, and never up.
    expect(await rows.count()).toBe(before - 1);
    expect(new URL(page.url()).hash).toBe("#today");
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });

  test("a review of one drafted piece of writing names what it is for, asks for no approval, and shows no empty note", async ({ page }) => {
    const draft = { ...todo(0, "The writing for 'Pay the installment'"), what: "draft", draft: "Schedule reminder: the installment is taken by itself." };
    const line = {
      ...base,
      key: "review:REQ-2",
      group: "review",
      kind: "review",
      request: "REQ-2",
      changeset: "CS-2",
      changesets: ["CS-2"],
      outcome: { drafts: 1 },
      untrusted: true,
      title: { kind: "task", task: "action-work", subject: "Pay the installment", topic: "" },
      items: [{ ...draft, request: "REQ-2", changeset: "CS-2" }],
    };
    await serve(page, () => [line]);
    await page.setViewportSize({ width: 1200, height: 900 });
    await signIn(page);
    const row = page.locator('[data-queue-line="review"]');
    const shown = page.locator("[data-review-sheet]");
    await row.getByRole("button", { name: "Look over", exact: true }).click();
    await expect(shown.getByText("The writing for 'Pay the installment'").first()).toBeVisible();
    await expect(shown.getByText("Schedule reminder: the installment is taken by itself.")).toBeVisible();
    await expect(shown.getByRole("button", { name: /^Keep/ })).toHaveCount(0);
    // The person's own words are never under a warning about outside content, and no heading stands empty.
    await expect(shown.getByText(/Parts of this came from/)).toBeVisible();
    await expect(shown.getByText(/Draft new text/)).toHaveCount(0);
    await expect(shown.getByText("Your note", { exact: true })).toHaveCount(0);
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });

  for (const size of [{ width: 1200, height: 900 }, { width: 390, height: 844 }]) {
    test(`Correct opens its note with Send correction fully in view at ${size.width}px, with the box at most 72 characters wide`, async ({ page }) => {
      await serve(page, () => lines);
      await page.setViewportSize(size);
      await signIn(page);
      const row = page.locator('[data-queue-line="review"]');
    const shown = page.locator("[data-review-sheet]");
      await row.getByRole("button", { name: "Look over", exact: true }).click();
      await shown.getByRole("button", { name: /^Correct: / }).first().click();
      const note = shown.getByRole("textbox").first();
      await expect(note).toBeFocused();
      await note.fill("Ask me before adding this one.");
      const send = shown.getByRole("button", { name: "Send correction", exact: true });
      await expect(send).toBeEnabled();
      const window_ = await page.evaluate(() => ({ width: window.innerWidth, height: window.innerHeight }));
      // The button can be brought whole into the window, in both directions. The screen may still be settling after the
      // note opens (a card beside it loading), so it is scrolled to and measured in one step, again until the layout holds
      // still; a button that never fits still fails when the retries run out.
      await expect(async () => {
        await send.scrollIntoViewIfNeeded();
        const box = (await send.boundingBox())!;
        expect(box.x).toBeGreaterThanOrEqual(0);
        expect(box.x + box.width).toBeLessThanOrEqual(window_.width);
        expect(box.y).toBeGreaterThanOrEqual(0);
        expect(box.y + box.height).toBeLessThanOrEqual(window_.height);
      }).toPass({ timeout: 10_000 });
      const fit = await note.evaluate((area) => {
        const probe = document.createElement("span");
        probe.style.cssText = `position:absolute;visibility:hidden;width:72ch;font:${getComputedStyle(area).font}`;
        area.parentElement!.append(probe);
        const limit = probe.getBoundingClientRect().width;
        probe.remove();
        return { width: area.getBoundingClientRect().width, limit };
      });
      expect(fit.width).toBeLessThanOrEqual(fit.limit + 1);
    });
  }

  test("at 390px every queue title shows at least 25 characters, with several actions under it and a lone one beside it", async ({ page }) => {
    await serve(page, () => lines);
    await page.setViewportSize({ width: 390, height: 844 });
    await signIn(page);
    const rows = page.locator("[data-queue-line]");
    await expect(rows.first()).toBeVisible();
    await expect(rows).toHaveCount(lines.length);
    const shown = await rows.evaluateAll((els) =>
      els.map((row) => {
        const title = row.querySelector<HTMLElement>("div[class*='title']");
        const actions = row.querySelector<HTMLElement>("div[class*='actions']");
        if (!title) return { kind: row.getAttribute("data-queue-line"), chars: 0, under: false, wide: false, several: false };
        const box = title.getBoundingClientRect();
        const range = document.createRange();
        const walker = document.createTreeWalker(title, NodeFilter.SHOW_TEXT);
        let chars = 0;
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
          const text = node.textContent ?? "";
          for (let i = 0; i < text.length; i++) {
            range.setStart(node, i);
            range.setEnd(node, i + 1);
            const r = range.getBoundingClientRect();
            if (r.width > 0 && r.bottom <= box.bottom + 0.5 && r.right <= box.right + 0.5) chars++;
          }
        }
        const a = actions?.getBoundingClientRect();
        return {
          kind: row.getAttribute("data-queue-line"),
          chars,
          several: row.querySelectorAll("div[class*='actions'] > [data-variant]").length > 1,
          under: !!a && a.top >= box.bottom - 1,
          wide: !!a && a.width >= row.getBoundingClientRect().width * 0.8,
        };
      }),
    );
    for (const line of shown) {
      expect(line.chars, JSON.stringify(shown)).toBeGreaterThanOrEqual(25);
      // Sweep batch V1 (ui/Row): several actions go under the title at full width; a lone action stays at the right edge
      // beside it, and the title keeps at least 25 characters either way.
      if (line.several) {
        expect(line.under, `${line.kind}: its actions sit under its title`).toBe(true);
        expect(line.wide, `${line.kind}: its actions are at full width`).toBe(true);
      } else {
        expect(line.under, `${line.kind}: a lone action stays beside its title`).toBe(false);
      }
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });

  // Sweep batches V1 and V2: a row's action is never filled with the solid accent, even on the line with the cursor: it is an outline
  // by day (the surface) and tonal by night (the soft accent), the same on every line; the cursor shows as the focus ring and the 2px bar on the row.
  for (const scheme of ["light", "dark"] as const) {
    test(`in ${scheme} mode only the first decision's action is filled, the others rest, and only the line with the cursor shows the focus ring`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await serve(page, () => lines);
      await page.setViewportSize({ width: 1280, height: 900 });
      await signIn(page);
      const rows = page.locator("[data-queue-line]");
      await expect(rows.first()).toBeVisible();
      await expect(rows).toHaveCount(lines.length);
      // The cursor starts on the first line, which shows neither its ring nor its cursor fill and bar until a key is pressed (VP06).
      await expect(rows.first()).toBeFocused();
      expect(await rows.first().evaluate((row) => getComputedStyle(row).boxShadow)).toBe("none");
      await page.keyboard.press("j");
      await page.keyboard.press("k");
      await expect(rows.first()).toBeFocused();
      const found = await page.evaluate(() => {
        const probe = (property: "backgroundColor" | "boxShadow", value: string) => {
          const el = document.createElement("div");
          el.style[property] = value;
          document.body.append(el);
          const out = getComputedStyle(el)[property];
          el.remove();
          return out;
        };
        const all = [...document.querySelectorAll<HTMLElement>("[data-queue-line]")];
        const buttons = all.map((row) => row.querySelector<HTMLElement>("[data-key='primary']"));
        return {
          filled: probe("backgroundColor", "var(--accent)"),
          surface: probe("backgroundColor", "var(--surface)"),
          tonal: probe("backgroundColor", "var(--accent-soft)"),
          ring: probe("boxShadow", "inset 0 0 0 2px var(--focus-ring)"),
          bar: probe("boxShadow", "var(--row-selected-bar)"),
          barAndRing: probe("boxShadow", "var(--row-selected-bar), inset 0 0 0 2px var(--focus-ring)"),
          backgrounds: buttons.map((b) => (b ? getComputedStyle(b).backgroundColor : null)),
          rowRings: all.map((row) => getComputedStyle(row).boxShadow),
        };
      });
      const withButton = found.backgrounds.filter((b) => b !== null);
      expect(withButton.length).toBeGreaterThan(2);
      // The first decision carries the screen's one filled button (4.6 `today`); every other line's action is the resting weight.
      expect(withButton.filter((b) => b === found.filled), JSON.stringify(found)).toHaveLength(1);
      expect(withButton[0], JSON.stringify(found)).toBe(found.filled);
      // By day and by night the other lines' buttons are the same outline on the surface: only the one primary is filled (tdy-a12,
      // change log 455; `dayMode.test.ts`).
      const resting = found.surface;
      expect(withButton.slice(1).filter((b) => b === resting), JSON.stringify(found)).toHaveLength(withButton.length - 1);
      // The line with the cursor has the reviewer's 2px bar and the focus ring together; no other line has either.
      expect(found.rowRings[0], JSON.stringify(found)).toBe(found.barAndRing);
      expect(found.rowRings.slice(1).filter((b) => b === found.ring || b === found.bar || b === found.barAndRing), JSON.stringify(found)).toHaveLength(0);
      await page.unrouteAll({ behavior: "ignoreErrors" });
    });
  }
});
