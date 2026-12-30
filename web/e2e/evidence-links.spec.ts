// Evidence links (design 7.5, 7.14): a quoted line opens the saved input it came from, and one that may not be opened stays
// closed and says why, showing nothing of it. The evidence is made by the server's `--evidence` flag; /__e2e/evidence names it.
import { expect, type Locator, type Page } from "@playwright/test";
import { test } from "./test";
import { pickSide } from "./side-pick";

const LOADED = { timeout: 20_000 };

interface Evidence {
  quote: string;
  source_title: string;
  todo: { id: string; text: string };
  forgotten_quote: string;
  removed_quote: string;
}

async function openAsk(page: Page) {
  const field = page.getByRole("banner").getByRole("searchbox");
  await field.click();
  await page.getByRole("list", { name: "Results" }).getByRole("button", { name: /^Ask / }).click();
  const dialog = page.getByRole("dialog", { name: /^Ask / }).or(page.getByRole("complementary", { name: /^Ask / }));
  await expect(dialog).toBeVisible(LOADED);
  return dialog;
}

const go = (page: Page, hash: string) =>
  page.evaluate((to) => {
    window.location.hash = to;
  }, hash);

test.describe("Evidence links", () => {
  let evidence: Evidence;
  test.beforeAll(async ({ request }) => {
    evidence = (await (await request.get("__e2e/evidence")).json()) as Evidence;
  });
  test.beforeEach(async ({ page }) => {
    await page.goto("?token=e2e-token#today");
    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
  });

  test("a quoted line opens its saved input with the title and the quote, and Close puts the cursor back", async ({ page }) => {
    const dialog = await openAsk(page);
    const cite = dialog.getByRole("button", { name: `“${evidence.quote}”` });
    await cite.click();
    const reader = page.getByRole("dialog", { name: "Where it came from" });
    await expect(reader.getByText(evidence.source_title).first()).toBeVisible(LOADED);
    await page.keyboard.press("Escape");
    await expect(reader).toHaveCount(0);
    await expect(cite).toBeFocused();
  });

  test("a quoted line of a to-do names the to-do and opens it, and one from the guide says so (S-2813)", async ({ page }) => {
    const dialog = await openAsk(page);
    const lines = dialog.locator("[data-cites] > li");
    await expect(lines.filter({ hasText: "Backups run on a schedule" })).toContainText("From the guide, so there is nothing to open.");
    const line = lines.filter({ hasText: "From the to-do" });
    await expect(line).toHaveCount(1);
    await line.getByRole("link").click();
    await expect.poll(() => page.url()).toContain(evidence.todo.id);
    await expect(page.getByRole("heading", { name: evidence.todo.text.split(/\s+/).slice(0, 3).join(" ") }).first()).toBeVisible(LOADED);
  });

  test("a link to evidence that was forgotten or removed stays closed with the reason and Close returns to where it was", async ({ page }) => {
    const dialog = await openAsk(page);
    for (const [quote, gap, reason] of [
      [evidence.forgotten_quote, "forgotten", /was forgotten/],
      [evidence.removed_quote, "removed", /text was removed/],
    ] as const) {
      const cite = dialog.getByRole("button", { name: `“${quote}”` });
      await cite.click();
      const reader = page.getByRole("dialog", { name: "Where it came from" });
      const note = reader.locator(`[data-source-gap='${gap}']`);
      await expect(note).toBeVisible(LOADED);
      await expect(note).toContainText(reason);
      // Nothing of the input is shown: not its title, not its words.
      await expect(reader.getByText(quote)).toHaveCount(0);
      await reader.getByRole("button", { name: "Close" }).click();
      await expect(reader).toHaveCount(0);
      await expect(cite).toBeFocused();
    }
  });

  // The ways a person is sent to a line of Today: a link that names a line the list holds (a count's, a briefing's), and a link from
  // another screen that is answered once Today has loaded. The server (`--sides --evidence`, at its clock) holds a question on each
  // side and a clash of two meetings on the business side; the side filter is set to another side, so each target is hidden. A
  // link here is the app's own request (`reveal-row`, what every such link sends), made while the cursor is on a line.
  test("a counted line, a folded line and a delayed line open their exact targets, and under a hiding side filter the offer names that side", async ({ page, request }) => {
    test.setTimeout(240_000);
    const headers = { Authorization: "Bearer e2e-token" };
    type Line = { key: string; kind: string; group: string; side: string | null; count: number; text: string | null; other: string | null; question: string | null; holds: string[]; event_page: string | null; other_event_page: string | null };
    const sides = (await (await request.get("__e2e/sides")).json()) as { sides: Record<"personal" | "job" | "business", { id: string; name: string }>; questions: Record<"personal" | "job" | "business", string> };
    const queue = (await (await request.get("api/today/queue", { headers })).json()) as Line[];
    const clash = queue.find((l) => l.kind === "clash" && l.side === sides.sides.business.id)!;
    const asked = queue.find((l) => l.question && l.side === sides.sides.business.id)!;
    const mine = queue.find((l) => l.question && l.side === sides.sides.personal.id)!;
    // What the run starts from, kept with its result so a run is seen to begin at the seed: the clashes in the queue and the stored pick.
    const startPick = await page.evaluate(() => window.localStorage.getItem("cockpit:side-filter"));
    test.info().annotations.push({ type: "seed", description: JSON.stringify({ clashes: queue.filter((l) => l.kind === "clash").map((l) => l.key), pick: startPick, queue: queue.map((l) => l.key) }) });
    const home = sides.sides.personal.name;
    const away = sides.sides.business.name;
    await page.setViewportSize({ width: 1280, height: 460 });
    const line = (key: string) => page.locator(`[data-line-key="${key}"]`);
    const reveal = (type: string, id: string) =>
      page.evaluate((detail) => window.dispatchEvent(new CustomEvent("reveal-row", { detail, cancelable: true })), { type, id });
    const offer = async () => {
      await expect(page.getByText(`That is on the ${away} side, which the filter is hiding.`)).toBeVisible(LOADED);
      // The offer is that one side, never All.
      await expect(page.getByRole("button", { name: `Show ${away}` })).toBeVisible();
      await expect(page.getByRole("button", { name: /^Show All/ })).toHaveCount(0);
    };

    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
    // The clash is behind the fold: the first clash of the list (across two sides) stays a row of its own and the business side's
    // clashes fold under it, so the target is not drawn until the fold is opened.
    const fold = page.locator("[data-clashes-fold]");
    const foldIsShut = async () => {
      await expect(fold).toHaveAttribute("aria-expanded", "false", LOADED);
      await expect(line(clash.key)).toHaveCount(0);
    };
    expect(queue.filter((l) => l.kind === "clash" && l.group === "risk").length).toBeGreaterThanOrEqual(3);
    expect(queue.filter((l) => l.kind === "clash")[0].key).not.toBe(clash.key);
    await foldIsShut();
    await pickSide(page, home);
    await expect(line(clash.key)).toHaveCount(0, LOADED);
    await expect(line(mine.key)).toBeVisible(LOADED);

    // Back after taking the offer puts the side, the selected line, the scroll and the cursor back. The cursor is on a line of this
    // side, which is scrolled into place first so that a scroll of zero can't pass by accident.
    const from = line(mine.key);
    await from.click();
    await expect(from).toHaveAttribute("data-selected", "", LOADED);
    await page.evaluate(() => window.scrollTo(0, 120));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(40);
    const scrolled = await page.evaluate(() => window.scrollY);
    await from.focus();

    // A counted line: the clash of two meetings holds exactly those two, and the cursor goes to it.
    expect(clash.count).toBe(2);
    await reveal("line", clash.key);
    await offer();
    await page.getByRole("button", { name: `Show ${away}` }).click();
    await expect(line(clash.key)).toBeFocused(LOADED);
    await expect(line(clash.key)).toHaveAttribute("data-queue-line", "clash");
    await expect(line(mine.key)).toHaveCount(0);
    // The panel it opens holds exactly the clash's two meetings, and each can be opened from its menu.
    const panel = page.locator("[data-clash-panel]");
    await expect(panel.getByRole("group")).toHaveCount(2, LOADED);
    await panel.getByRole("button", { name: "More actions for The clash" }).click();
    await expect(page.getByRole("menuitem", { name: /^Open / })).toHaveCount(2);
    await page.keyboard.press("Escape");

    // Back: the pick before the switch returns, the line that was selected is selected again, the scroll and the cursor with it.
    await page.goBack();
    await expect(page.getByRole("button", { name: `Filter by side: ${home}` })).toBeVisible(LOADED);
    await expect(line(mine.key)).toHaveAttribute("data-selected", "", LOADED);
    await expect(line(mine.key)).toBeFocused(LOADED);
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(scrolled - 40);
    await expect(line(clash.key)).toHaveCount(0);

    // A folded line, by keyboard alone (Tab, Enter and the browser's Back; no click and no focus call). The window is reloaded each time
    // so the fold is shut as it is when Today opens, and the cursor is taken to each control with Tab.
    await page.setViewportSize({ width: 1440, height: 900 });
    // A control by its name and the row it stands in: two rows can each have an Answer button.
    const describe = () =>
      page.evaluate(() => {
        const at = document.activeElement as HTMLElement | null;
        return at ? `${at.tagName}|${at.getAttribute("aria-label") ?? at.textContent?.trim().slice(0, 60) ?? ""}|${at.closest("[data-line-key]")?.getAttribute("data-line-key") ?? ""}` : "none";
      });
    const tabTo = async (control: Locator) => {
      for (let n = 0; n < 200 && !(await control.evaluate((el) => el === document.activeElement)); n++) await page.keyboard.press("Tab");
      await expect(control).toBeFocused();
    };
    const frames = (count: number) =>
      page.evaluate((n) => new Promise<void>((done) => { let seen = 0; const tick = () => (++seen >= n ? done() : requestAnimationFrame(tick)); requestAnimationFrame(tick); }), count);
    // After the cursor is on something, one Tab moves it on at once, and it is still there once Today's frame loop (90 frames) is over.
    const tabOnAndHold = async (from: string) => {
      await page.keyboard.press("Tab");
      const next = await describe();
      expect(next, "Tab moves the cursor on").not.toBe(from);
      expect(next, "the next control is not the page").not.toMatch(/^BODY\|/);
      await frames(120);
      expect(await describe(), "the cursor is still on the next control after 120 frames").toBe(next);
    };

    // The business side's briefing links to its clashes (the count of them is the link), whose first is behind Today's fold: the link opens
    // the fold, the clash has the cursor, and a Tab at once moves on and stays on.
    await page.reload();
    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
    await pickSide(page, away);
    await foldIsShut();
    const card = page.locator("[data-brief]");
    const opener = card.getByRole("button", { name: /^\d+ clash(es)? today$/ });
    // What is already on Today comes last in the briefing, so on a full day it is with the rest, one press away.
    const rest = card.getByRole("button", { name: /^Show \d+ more$/ });
    await expect(opener.or(rest).first()).toBeVisible(LOADED);
    if ((await opener.count()) === 0) {
      await tabTo(rest);
      await page.keyboard.press("Enter");
    }
    await expect(opener).toBeVisible(LOADED);
    await tabTo(opener);
    await page.keyboard.press("Enter");
    await expect(line(clash.key)).toBeFocused(LOADED);
    await expect(fold).toHaveCount(0);
    await tabOnAndHold(await describe());

    // Under a hiding side filter the offer is taken with the keyboard and Back puts the cursor on the control it was on. The cursor is
    // on a line of Today's own side, reached with Tab; the request for the folded clash is the app's own (what a link sends).
    await page.reload();
    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
    await pickSide(page, home);
    await expect(line(mine.key)).toBeVisible(LOADED);
    const mineButton = line(mine.key).locator('[data-key="primary"]');
    await tabTo(mineButton);
    await reveal("line", clash.holds[0]);
    await offer();
    await tabTo(page.getByRole("button", { name: `Show ${away}` }));
    await page.keyboard.press("Enter");
    await expect(line(clash.key)).toBeFocused(LOADED);
    await page.goBack();
    await expect(line(clash.key)).toHaveCount(0, LOADED);
    await expect(mineButton).toBeFocused(LOADED);
    await tabOnAndHold(await describe());

    // A question's line, asked for by its id (the link of an answer or a to-do's question).
    await reveal("question", asked.question!);
    await offer();
    await page.getByRole("button", { name: `Show ${away}` }).click();
    await expect(line(asked.key)).toBeFocused(LOADED);
    await expect(line(asked.key)).toHaveAttribute("data-line-key", asked.key);
    await page.goBack();
    await expect(line(asked.key)).toHaveCount(0, LOADED);

    // A delayed line: the request is made from another screen and answered once Today has loaded. The pick is changed from
    // another window (a stored pick this page was not told of), so it is Today that finds the line hidden.
    await go(page, "work/open");
    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
    await pickSide(page, "All");
    // The request comes from the question's own page (its row answers in place now): the link there opens its line on Today.
    await page.evaluate((side) => window.localStorage.setItem("cockpit:side-filter", side), sides.sides.personal.id);
    await page.goto(`?token=e2e-token#records/question/${asked.question!}`);
    await page.getByRole("link", { name: "Answer on Today" }).click();
    await expect(page).toHaveURL(/#today$/, LOADED);
    await offer();
    await page.getByRole("button", { name: `Show ${away}` }).click();
    await expect(line(asked.key)).toBeFocused(LOADED);
    await expect(line(asked.key)).toHaveAttribute("data-line-key", asked.key);
    // Back takes the switch back first (the pick before it returns); the screen it came from is one Back further.
    await page.goBack();
    await expect(line(asked.key)).toHaveCount(0, LOADED);
    expect(await page.evaluate(() => window.localStorage.getItem("cockpit:side-filter"))).toBe(sides.sides.personal.id);
  });
});
