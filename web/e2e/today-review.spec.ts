// A review happens on Today (design 7.7; the UI/UX reviewer's second pass, G2, G11 and G12, checks U14, U17 and U18): Look over
// opens a batch in the details and never leaves Today, All looks good takes the line away without adding one, a phone gives
// a line's title its width (at least 25 characters at 390px), and a row's action is tonal in both themes with only the line
// that has the cursor filled. The queue is served by the test, so the checks are of the screen and not of the demo's data;
// it has the server of Today's capacity, which no other scenario has added lines to.
// The line opens under itself at 1200px (below the width from which a line opens in the rail, see today-rail.spec.ts).
import { expect, type Page } from "@playwright/test";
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

test.describe("A review happens on Today", () => {
  test("Look over opens the batch on Today and keeps the address, All looks good takes the line away and adds none", async ({ page }) => {
    let gone = false;
    await serve(page, () => (gone ? lines.filter((l) => l.kind !== "review") : lines));
    let confirmed: unknown = null;
    await page.route("**/api/changesets/confirm", async (route) => {
      confirmed = route.request().postDataJSON();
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
    expect(confirmed).toBeNull();
    expect(await rows.count()).toBe(before);
    await shown.getByRole("button", { name: /^Keep (it|all \d+)$/ }).click();
    await expect(page.locator('[data-queue-line="review"]')).toHaveCount(0);
    expect(confirmed).toEqual({ changesets: ["CS-1"] });
    // The count went down by one, and never up.
    expect(await rows.count()).toBe(before - 1);
    expect(new URL(page.url()).hash).toBe("#today");
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });

  test("a review of one drafted piece of writing names what it is for, says what Keep does, and shows no empty note", async ({ page }) => {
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
    await expect(shown.getByRole("button", { name: "Keep this draft", exact: true })).toBeVisible();
    await expect(shown.getByText(/Keeping marks it as looked over.*nothing is sent/)).toBeVisible();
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
