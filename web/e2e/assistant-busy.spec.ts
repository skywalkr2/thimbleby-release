// The header says when the assistant is working (S-0526): a moving ring and words while a run is going, with nothing to poll
// (the status arrives over the live stream), and the resting dot again once it ends. The server holds a run that was handed a
// note saying so until the test releases it.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";
import { laidOut } from "./overflow";

const LOADED = { timeout: 20_000 };

/** The page as it is drawn at its new width. */
const drawn = (page: Page) => page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));

async function assistantName(page: Page): Promise<string> {
  const response = await page.request.get("api/runtime-config");
  expect(response.ok()).toBe(true);
  return (await response.json()).assistant_name;
}

// A run left holding (a failed test) is let go, and a release no hold used is dropped, so the next try starts from rest.
test.afterEach(async ({ page }) => {
  await page.request.post("__e2e/release?reset=1");
});

test("a run in hand shows in the header as a moving ring and words, and the header rests when it ends", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page);
  const name = await assistantName(page);
  const line = page.getByRole("banner").getByRole("button", { name: new RegExp(`^${name}`) });
  await expect(line).toBeVisible(LOADED);
  await expect(line).not.toHaveAttribute("data-busy", "");
  await expect(line).toHaveAccessibleName(`${name}: Working`);

  const handed = await page.request.post("api/handin", { data: { note: `Hold the assistant while it reads this (${Date.now()}).` } });
  expect(handed.ok()).toBe(true);

  // The server tells the page the work began: the ring, the words and an accessible name that says the state in words.
  await expect(line).toHaveAttribute("data-busy", "", LOADED);
  await expect(line).toHaveAccessibleName(new RegExp(`^${name}: (Reading|Working on something|Sorting|Drafting)`));
  const ring = line.locator("[data-working]");
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await expect(ring).toBeVisible();
  await expect(line.locator("[data-indicator]")).toHaveCount(0);
  await expect(line.locator("[data-doing]")).toBeVisible();
  expect(await ring.evaluate((el) => getComputedStyle(el).animationName)).not.toBe("none");

  // The row stays one row and the page never scrolls sideways, whatever the width.
  for (const width of [1440, 1100, 900, 390]) {
    await page.setViewportSize({ width, height: 800 });
    await laidOut(page);
    await drawn(page);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `at ${width}px`).toBeLessThanOrEqual(0);
    // Where the header has the line (it is left to the status chip on a narrow window), it stays one row.
    // Read in one step: the header may swap the line for the chip while the window changes.
    const heights = await line.evaluateAll((els) => els.map((el) => el.getBoundingClientRect().height));
    for (const height of heights) expect(height, `at ${width}px`).toBeLessThan(56);
  }
  await page.setViewportSize({ width: 1440, height: 900 });

  // With reduced motion the ring stands still: the words still say what is going on.
  await page.emulateMedia({ reducedMotion: "reduce" });
  expect(await ring.evaluate((el) => getComputedStyle(el).animationName)).toBe("none");

  // The popover says it too, in words.
  await line.click();
  const dialog = page.getByRole("dialog", { name: name });
  await expect(dialog.locator("[data-section='working']")).toBeVisible();
  await page.keyboard.press("Escape");

  const released = await page.request.post("__e2e/release");
  expect(released.ok()).toBe(true);
  await expect(line).not.toHaveAttribute("data-busy", "", LOADED);
  await expect(line.locator("[data-indicator]")).toBeVisible();
  await expect(line).toHaveAccessibleName(`${name}: Working`);
});

// S-0540: the line shows wherever it fits with the search field kept at least 320px wide, not only from 1440, and no word "Live" is on screen.
test("the header shows the assistant's line at 1280, 1366 and 1440 with the search field at least 320px wide, and never says Live", async ({ page }) => {
  for (const width of [1280, 1366, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page);
    const name = await assistantName(page);
    const header = page.getByRole("banner");
    const line = header.getByRole("button", { name: new RegExp(`^${name}`) });
    await expect(line, `the line at ${width}px`).toBeVisible(LOADED);
    const ask = header.locator("[data-header-ask]");
    expect((await ask.boundingBox())!.width, `search field at ${width}px`).toBeGreaterThanOrEqual(320);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `sideways at ${width}px`).toBeLessThanOrEqual(0);
    // The chip says one of its plain states ("All good", or what needs a look); the word "Live" is nowhere.
    await expect(header.getByRole("button", { name: /^App status: (?!Live)/ })).toBeVisible();
    await expect(page.getByText(/^Live$/)).toHaveCount(0);
  }
});

test("where the search field would be under 320px the line leaves the header and the status chip keeps the word", async ({ page }) => {
  await page.setViewportSize({ width: 1000, height: 900 });
  await openScreen(page);
  const name = await assistantName(page);
  const header = page.getByRole("banner");
  await expect(header.getByRole("button", { name: /^App status/ })).toBeVisible(LOADED);
  await expect(header.getByRole("button", { name: new RegExp(`^${name}`) })).toHaveCount(0);
});

// S-2754: work that starts and ends moves nothing in the header: the room for what the line says is kept, and longer words are cut there.
test("what the assistant is doing comes and goes without moving the search field, Filter by side or the status, at every width the line is drawn (S-2754)", async ({ page }) => {
  test.setTimeout(90_000);
  const WIDTHS = [1680, 1440, 1366, 1280, 1200, 1144, 1100, 1024, 900, 768];
  // A side, so Filter by side is in the header.
  expect((await page.request.post("api/setup/business", { data: { name: "Example Imprint", kind: "business", summary: "Example Imprint is a small independent publisher." } })).ok()).toBe(true);
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page);
  const name = await assistantName(page);
  const line = page.getByRole("banner").getByRole("button", { name: new RegExp(`^${name}`) });
  await expect(line).toBeVisible(LOADED);
  const read = async () => {
    const at: Record<number, { parts: string; line: boolean }> = {};
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      await drawn(page);
      at[width] = await page.evaluate(() => {
        const header = document.querySelector("header")!;
        const box = (s: string) => {
          const r = header.querySelector(s)?.getBoundingClientRect();
          return r ? `${s} ${r.left.toFixed(1)}+${r.width.toFixed(1)}` : `${s} -`;
        };
        return { parts: ["[data-header-ask]", "[data-side-select]", "[data-status]"].map(box).join(" | "), line: !!header.querySelector("[data-line-slot]") };
      });
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    return at;
  };
  const rest = await read();
  // The line is drawn at the wide ones, and the parts measured are there.
  expect(WIDTHS.filter((width) => rest[width].line).length).toBeGreaterThan(3);
  expect(rest[1440].parts).not.toContain(" -");

  const handed = await page.request.post("api/handin", { data: { note: `Hold the assistant while it reads this long note about nothing much at all (${Date.now()}).` } });
  expect(handed.ok()).toBe(true);
  await expect(line).toHaveAttribute("data-busy", "", LOADED);
  const doing = line.locator("[data-doing]");
  await expect(doing).toBeVisible();
  expect(await read()).toEqual(rest);
  // What is cut can be read whole: the words on hover are all of them.
  expect(await doing.getAttribute("title")).toBe((await doing.textContent())!.trim());
  await page.setViewportSize({ width: WIDTHS.filter((width) => rest[width].line).at(-1)!, height: 900 });
  expect(await doing.evaluate((el) => el.getBoundingClientRect().right <= el.closest("header")!.getBoundingClientRect().right)).toBe(true);
  await page.setViewportSize({ width: 1440, height: 900 });

  expect((await page.request.post("__e2e/release")).ok()).toBe(true);
  await expect(line).not.toHaveAttribute("data-busy", "", LOADED);
  expect(await read()).toEqual(rest);
});

// S-1118: the note about learning from older mail follows the reading of older mail. When a request ends (the batch's way of
// finishing) the note is read again and changes to say the reading is done, with no reload. The note's answer is served by the
// test, switched when the batch ends; the request is a real one handed in, so the server tells the page by its own live stream.
// (The hand-in also names other kinds, so this proves the flow in a browser; that a request alone reads the note again is proven by
// `web/src/lib/live.test.tsx`.)
test("the note about learning from older mail changes when the batch ends, without a reload", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  let notice: Record<string, unknown> = { active: true, state: "reading", read: 40, of: 100, reason: null, until: null, why: null };
  await page.route("**/api/today/learning", (route) => route.fulfill({ json: notice }));
  await openScreen(page);
  const note = page.locator("[data-learning-notice]");
  await expect(note).toContainText("is still learning from your older mail", LOADED);
  await expect(note).toContainText("40 of 100 messages read.");

  // The batch ends: the server's answer changes, and a request ending is what tells the page.
  notice = { active: true, state: "done", read: 100, of: 100, reason: null, until: null, why: null };
  const handed = await page.request.post("api/handin", { data: { note: `A note that ends the batch (${Date.now()}).` } });
  expect(handed.ok()).toBe(true);
  await expect(note).toContainText("Your older mail is read for the days you chose.", LOADED);
  await expect(note).not.toContainText("still learning");
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

// The reported path (S-2992): a correction typed on an opened to-do said nothing of being worked on, then that nothing could be
// learned from it while the change was still being made. Followed from sending it to what came of it, and back again with Undo.
test("a correction typed on a to-do is followed on it from sending to what it changed, with Undo", async ({ page }, info) => {
  const noSideways = async (at: string) => {
    for (const width of [1440, 900, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await laidOut(page);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `${at} at ${width}px`).toBeLessThanOrEqual(0);
      await page.screenshot({ path: info.outputPath(`correction-${at}-${width}.png`) });
    }
    await page.setViewportSize({ width: 1440, height: 900 });
  };
  const me = ((await (await page.request.get("api/people")).json()) as Array<{ id: string; is_pm: boolean }>).find((p) => p.is_pm)!.id;
  const stamp = Date.now();
  const form = `the envelopes ${stamp}`;
  const text = `Send the harvest supper letters ${stamp}`;
  expect((await page.request.post("api/todos", { data: { text, owners: [me] } })).ok()).toBe(true);
  const open = (await (await page.request.get("api/open-items")).json()) as { actions: Array<{ id: string; text: string }> };
  const todo = open.actions.find((a) => a.text === text)!;
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, `records/action/${todo.id}`);

  await page.locator("[data-correct]").click();
  await page.locator("form").getByRole("textbox").first().fill(`Please send back the form for ${form}. Hold the assistant while it reads this.`);
  await page.locator("form").getByRole("button", { name: /^(Send correction|Ask for the change)$/ }).click();
  const line = page.locator("[data-correction]");
  await expect(line).toHaveAttribute("data-correction-state", "working", LOADED);
  await expect(line).toContainText(`You said: Please send back the form for ${form}`);
  await expect(line.getByRole("status")).toContainText("is working on it.");
  await expect(page.locator("[data-learned-nothing]")).toHaveCount(0);
  await noSideways("working");

  // The change and the learning each hold until they are let go.
  await expect
    .poll(async () => {
      await page.request.post("__e2e/release?reset=1");
      return line.getAttribute("data-correction-state");
    }, LOADED)
    .toBe("changed");
  await expect(line).toContainText(`Added a to-do \u00b7 Send back the form for ${form}`);
  await expect
    .poll(async () => {
      await page.request.post("__e2e/release?reset=1");
      return line.locator("[data-learned-nothing]").count();
    }, LOADED)
    .toBe(1);
  // It added another to-do and left this one as it was, so the line doesn't say that this one was changed.
  await expect(line.locator("[data-learned-nothing]")).toHaveText("Nothing in it to learn for future to-dos.");
  await noSideways("changed");

  await line.getByRole("button", { name: /^Undo/ }).click();
  await expect(line).toHaveAttribute("data-correction-state", "undone", LOADED);
  await expect(line).toContainText("You undid what this changed.");
  const left = (await (await page.request.get("api/open-items")).json()) as { actions: Array<{ text: string }> };
  expect(left.actions.some((a) => a.text.includes(`form for ${form}`))).toBe(false);
});
