// The panes the shell opens beside or over a screen (design 7.1, 7.13): Hand something in as a drawer, Ask as a pane on a
// wide screen and a dialog below it, the stages board, and the phone's review mode.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen, screenReady } from "./open-screen";

/** Opens Ask the way a person does: whatever is open (Ask from an earlier width) is closed first, then the header's search
 * field (on a phone, the bar's Search button first) and its Ask row. */
async function openAsk(page: Page) {
  const open = page.getByRole("dialog").or(page.getByRole("complementary", { name: /^Ask / }));
  for (let i = 0; i < 3 && (await open.count()) > 0; i++) await page.keyboard.press("Escape");
  await expect(open).toHaveCount(0);
  const field = page.getByRole("banner").getByRole("searchbox");
  const phone = page.getByRole("button", { name: "Search", exact: true }).first();
  await expect(field.or(phone)).toBeVisible();
  if (!(await field.isVisible())) await phone.click();
  await page.getByRole("searchbox").first().click();
  await page.getByRole("list", { name: "Results" }).getByRole("button", { name: /^Ask / }).click();
}

/** Opens the app the way a bookmark does: the address names the screen, so the app starts on it. */
async function signIn(page: Page, hash = "") {
  await openScreen(page, hash);
}

/** Where the page ends on the right: the window's edge, less the room kept free for the scroll bar. */
async function rightEdge(page: Page): Promise<number> {
  const [edge, across] = await page.evaluate(() => [document.documentElement.getBoundingClientRect().right, window.innerWidth]);
  expect(across - edge, "only a scroll bar's room is left beside the page").toBeLessThanOrEqual(17);
  return edge;
}

const noSidewaysScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);

test("the text pointer stands over a place to type and nowhere else (S-3188)", async ({ page }) => {
  const pointer = (at: string) => page.locator(at).first().evaluate((el) => getComputedStyle(el).cursor);
  for (const screen of ["today", "schedule", "work/open", "records/people", "settings"]) {
    await signIn(page, screen);
    await expect(page.locator("main h1")).toBeVisible();
    // The browser draws "auto" as the text pointer over words.
    const over = await page.evaluate(() =>
      [...document.querySelectorAll<HTMLElement>("body *")]
        .filter((el) => el.offsetParent && [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent?.trim()))
        .filter((el) => !el.closest("a, input, textarea, [contenteditable='true']"))
        .filter((el) => ["auto", "text"].includes(getComputedStyle(el).cursor))
        .map((el) => `${el.tagName} ${el.textContent!.trim().slice(0, 40)}`),
    );
    expect(over, screen).toEqual([]);
  }
  expect(await pointer("[data-search-field]")).toBe("text");
});

test.describe("Hand something in", () => {
  test("is a drawer from the right, about 640px wide, with Today still showing, and the box at most 72 characters wide", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await signIn(page);
    await page.getByRole("button", { name: "Hand something in" }).first().click();
    const drawer = page.getByRole("dialog", { name: "Hand something in" });
    await expect(drawer).toBeVisible();
    const box = (await drawer.boundingBox())!;
    expect(box.x + box.width).toBeGreaterThanOrEqual((await rightEdge(page)) - 1);
    expect(box.width).toBeGreaterThan(560);
    expect(box.width).toBeLessThanOrEqual(641);
    await expect(drawer.getByLabel("Paste or type it here")).toBeFocused();
    // Today is behind it, not gone.
    await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeVisible();
    const field = (await drawer.getByLabel("Paste or type it here").boundingBox())!;
    expect(field.width).toBeLessThanOrEqual(box.width);
    await page.keyboard.press("Escape");
    await expect(drawer).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Hand something in" }).first()).toBeFocused();
  });

  test("handing something in takes three interactions, and the box is at most 72 characters wide", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await signIn(page);
    let handed = 0;
    page.on("request", (request) => {
      if (request.method() === "POST" && request.url().endsWith("/api/handin/sheet")) handed += 1;
    });
    // One: open it. Two: put the words in. Three: hand it in. Nothing else is asked before the request goes.
    await page.getByRole("button", { name: "Hand something in" }).first().click();
    const drawer = page.getByRole("dialog", { name: "Hand something in" });
    const box = drawer.getByLabel("Paste or type it here");
    await expect(box).toBeFocused();
    const measured = await box.evaluate((area) => {
      const probe = document.createElement("span");
      probe.style.cssText = `position:absolute;visibility:hidden;width:72ch;font:${getComputedStyle(area).font}`;
      area.parentElement!.append(probe);
      const limit = probe.getBoundingClientRect().width;
      probe.remove();
      return { width: area.getBoundingClientRect().width, limit };
    });
    expect(measured.width).toBeLessThanOrEqual(measured.limit + 1);
    await box.fill("Robin will send the index by Friday.");
    await drawer.getByRole("button", { name: "Hand in", exact: true }).click();
    await expect.poll(() => handed).toBe(1);
  });

  test("the X, Escape, a click outside and Back each close it at once with a pasted mail in it, and it is there when it is opened again (S-2842)", async ({ page }, info) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await signIn(page);
    const drawer = page.getByRole("dialog", { name: "Hand something in" });
    const box = drawer.getByLabel("Paste or type it here");
    const opener = page.getByRole("button", { name: "Hand something in" }).first();
    const mail = "From: Dana Lark\nSubject: Proofs\nWhen do the proofs go out?";
    await opener.click();
    await box.evaluate((area: HTMLTextAreaElement, words) => {
      area.focus();
      document.execCommand("insertText", false, words); // brought in at once, as a paste is
    }, mail);
    const ways: Array<[string, () => Promise<unknown>]> = [
      ["the X", () => drawer.getByRole("button", { name: "Close" }).click()],
      ["Escape", () => page.keyboard.press("Escape")],
      ["a click outside", () => page.mouse.click(200, 450)],
      ["Back", () => page.goBack()],
    ];
    for (const [way, close] of ways) {
      await expect(box, way).toHaveValue(mail);
      await close();
      await expect(drawer, way).toHaveCount(0);
      const said = page.locator("[data-toast]").filter({ hasText: "What you had is kept." });
      await expect(said, way).toBeVisible();
      if (way === "the X") await page.screenshot({ path: info.outputPath("handin-kept.png") });
      await opener.click();
      await expect(said, way).toHaveCount(0);
    }
    await expect(box).toHaveValue(mail);
    await drawer.getByRole("button", { name: "Cancel" }).click();
    await opener.click();
    await expect(box).toHaveValue("");
  });

  for (const [width, height] of [[1440, 900], [390, 844]]) {
    test(`at ${width}px any other sheet with words in it asks under the X where it is seen, and a second X closes it (S-2842)`, async ({ page }, info) => {
      await page.setViewportSize({ width, height });
      await signIn(page, "records/people");
      const opener = page.getByRole("button", { name: "Add", exact: true });
      await opener.click();
      await page.getByRole("menuitem", { name: "Person", exact: true }).click();
      const drawer = page.getByRole("dialog", { name: "Add a person" });
      const box = drawer.getByLabel("Full name");
      await box.fill("Dana Lark");
      const close = drawer.getByRole("button", { name: "Close" });
      await close.click();
      const ask = drawer.getByRole("alert");
      await expect(ask).toContainText("Discard what you typed?");
      // The question sits just under the X, above the form, on a surface of its own, never at the foot out of sight.
      const x = (await close.boundingBox())!;
      const question = (await ask.boundingBox())!;
      expect(question.y).toBeGreaterThan(x.y);
      expect(question.y - (x.y + x.height)).toBeLessThan(80);
      expect(question.y).toBeLessThan((await box.boundingBox())!.y);
      const surface = (selector: string) => drawer.locator(selector).evaluate((el) => getComputedStyle(el).backgroundColor);
      expect(await surface("[data-drawer-guard]")).not.toBe(await drawer.evaluate((el) => getComputedStyle(el.closest("[data-overlay]")!).backgroundColor));
      expect(await noSidewaysScroll(page)).toBeLessThanOrEqual(0);
      await page.screenshot({ path: info.outputPath(`sheet-asks-${width}.png`) });
      await expect(drawer.getByRole("button", { name: "Keep editing" })).toBeFocused();
      await drawer.getByRole("button", { name: "Keep editing" }).click();
      await expect(box).toBeFocused();
      await close.click();
      await expect(ask).toBeVisible();
      // A press of its own, later than a double click: the question has been seen.
      await expect(async () => {
        await close.click({ timeout: 1000 });
        await expect(drawer).toHaveCount(0, { timeout: 200 });
      }).toPass();
      await expect(opener).toBeFocused();
    });
  }

  test("is a full-screen sheet on a phone, with no sideways scrolling", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await signIn(page);
    await page.getByRole("navigation", { name: "Views" }).getByRole("button", { name: "Hand something in" }).click();
    const sheet = page.getByRole("dialog", { name: "Hand something in" });
    await expect(sheet).toBeVisible();
    const box = (await sheet.boundingBox())!;
    expect(Math.round(box.width)).toBe(390);
    expect(await noSidewaysScroll(page)).toBeLessThanOrEqual(0);
  });
});

test("To-dos and its panel stand side by side on a wide window, with no more room between them than between two cards (S-3148)", async ({ page }) => {
  for (const width of [1440, 1920, 2560]) {
    await page.setViewportSize({ width, height: 1000 });
    await signIn(page, "#work/open");
    const split = page.locator("main [data-split]").first();
    const list = split.locator("[data-row-list]").first();
    const pane = split.locator("[data-detail-pane]");
    // The first to-do is open beside the list as the screen opens.
    await expect(list).toBeVisible();
    await expect(pane).toBeVisible();
    const at = (await list.boundingBox())!;
    const beside = (await pane.boundingBox())!;
    expect(beside.x - (at.x + at.width), `between the list and its panel at ${width}px`).toBeLessThanOrEqual(25);
    // The list is as wide as it was before the panel took the room left, and the panel stays a width to read.
    expect(at.width).toBeGreaterThanOrEqual(width >= 1920 ? 755 : 690);
    expect(beside.width).toBeLessThanOrEqual(721);
    expect(await noSidewaysScroll(page)).toBeLessThanOrEqual(0);
  }
});

test.describe("Ask", () => {
  for (const width of [1024, 1440, 1920]) {
    test(`is a pane over the screen's right edge at ${width}px: the page is not moved, the cursor is in the question, Escape closes it`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await signIn(page);
      const opener = page.getByRole("banner").getByRole("searchbox");
      // The pane is an overlay on the right edge (the drawer's width and surface): the page behind it is not moved or narrowed.
      const before = (await page.getByRole("main").boundingBox())!;
      await openAsk(page);
      const pane = page.getByRole("complementary", { name: /^Ask / });
      await expect(pane).toBeVisible();
      await expect(page.getByRole("dialog")).toHaveCount(0);
      await expect(pane.getByLabel("Your question")).toBeFocused();
      const paneBox = (await pane.boundingBox())!;
      expect(paneBox.x + paneBox.width).toBeGreaterThanOrEqual((await rightEdge(page)) - 1);
      expect(paneBox.width).toBeGreaterThanOrEqual(419);
      expect(paneBox.width).toBeLessThanOrEqual(601);
      // The work stays where it was and reachable: the content keeps its place and width, and a link outside the pane still works.
      const main = (await page.getByRole("main").boundingBox())!;
      expect(Math.abs(main.x - before.x)).toBeLessThanOrEqual(1);
      expect(Math.abs(main.width - before.width)).toBeLessThanOrEqual(1);
      expect(await noSidewaysScroll(page)).toBeLessThanOrEqual(0);
      await page.getByRole("navigation", { name: "Views" }).getByRole("link", { name: /^People/ }).click();
      await expect(page.getByRole("heading", { level: 1, name: "People" })).toBeVisible();
      await expect(pane).toBeVisible();
      await pane.getByLabel("Your question").click();
      await page.keyboard.press("Escape");
      await expect(pane).toHaveCount(0);
      await expect(opener).toBeFocused();
    });
  }

  for (const width of [1440, 1920]) {
    test(`Ask stays open across a side-menu link at ${width}px, Back closes it once and stays on the screen, a second Back goes to the screen before`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await signIn(page);
      const today = page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ });
      await expect(today).toBeVisible();
      await openAsk(page);
      const pane = page.getByRole("complementary", { name: /^Ask / });
      await expect(pane).toBeVisible();
      await page.getByRole("navigation", { name: "Views" }).getByRole("link", { name: /^People/ }).click();
      const people = page.getByRole("heading", { level: 1, name: "People" });
      await expect(people).toBeVisible();
      // The link is a move to another screen, not the browser's Back: Ask is still open beside it.
      await expect(pane).toBeVisible();
      await page.goBack();
      await expect(pane).toHaveCount(0);
      await expect(people).toBeVisible();
      await page.goBack();
      await expect(today).toBeVisible();
      await expect(pane).toHaveCount(0);
      expect(new URL(page.url()).hash).toBe("");
    });

    test(`Escape from the People heading after a side-menu link closes Ask at ${width}px, leaves People visible and the cursor on its heading`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await signIn(page);
      await openAsk(page);
      const pane = page.getByRole("complementary", { name: /^Ask / });
      await expect(pane).toBeVisible();
      await page.getByRole("navigation", { name: "Views" }).getByRole("link", { name: /^People/ }).click();
      const people = page.getByRole("heading", { level: 1, name: "People" });
      await expect(people).toBeVisible();
      await expect(pane).toBeVisible();
      // The cursor is placed on the heading (a screen opens with it there), then Escape is pressed from it.
      await people.focus();
      await expect(people).toBeFocused();
      await page.keyboard.press("Escape");
      await expect(pane).toHaveCount(0);
      await expect(people).toBeVisible();
      await expect(people).toBeFocused();
    });

    test(`Escape from Settings with a topic of Advanced opened closes Ask at ${width}px: an open disclosure has no use for the key`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await signIn(page);
      await openAsk(page);
      const pane = page.getByRole("complementary", { name: /^Ask / });
      await expect(pane).toBeVisible();
      // Advanced always lists the same four topics, each a toggle that opens its group in place (the cursor stays on the button).
      await page.evaluate(() => {
        window.location.hash = "settings/advanced";
      });
      const toggle = page.locator(".settings-topic .topic-toggle").first();
      await expect(toggle).toBeVisible();
      await expect(pane).toBeVisible();
      await toggle.click();
      await expect(toggle).toHaveAttribute("aria-expanded", "true");
      await expect(pane).toBeVisible();
      // The cursor is on the toggle that was just opened (Settings' heading takes no cursor), and Escape is pressed from there.
      await expect(toggle).toBeFocused();
      await page.keyboard.press("Escape");
      await expect(pane).toHaveCount(0);
      await expect(toggle).toBeFocused();
      await expect(toggle).toHaveAttribute("aria-expanded", "true");
    });

    test(`a drawer opened over Ask closes first on Back, then Ask, at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await signIn(page);
      await openAsk(page);
      const pane = page.getByRole("complementary", { name: /^Ask / });
      await expect(pane).toBeVisible();
      await page.getByRole("button", { name: "Hand something in" }).first().click();
      const drawer = page.getByRole("dialog", { name: "Hand something in" });
      await expect(drawer).toBeVisible();
      await page.goBack();
      await expect(drawer).toHaveCount(0);
      await expect(pane).toBeVisible();
      await page.goBack();
      await expect(pane).toHaveCount(0);
    });
  }

  test("a question sent from the search box is answered under itself; one that ends with no answer says so, and Ask again sends it once more (S-3185)", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await signIn(page);
    const pane = page.locator("[data-ask-pane]");
    const send = async (question: string) => {
      const field = page.getByRole("banner").getByRole("searchbox");
      await field.fill(question);
      await field.press("Enter");
      return pane.getByRole("listitem", { name: question });
    };
    // Each try asks its own words, so a second try doesn't meet the first one's rows.
    const mark = `${test.info().project.name} ${test.info().retry} ${test.info().repeatEachIndex}`;
    // Each answer is background work the server does in its own time, so its row is waited for longer than a screen is.
    const WORKED = { timeout: 25_000 };
    // The stand-in answers a question that has these words, from the guide; it files any other as a note.
    const answered = await send(`How do I set up backups? Then ask me back about ${mark}`);
    await expect(answered.first().getByText("Based on")).toBeVisible(WORKED);
    const words = `Please leave me without an answer for ${mark}?`;
    const left = await send(words);
    await expect(left.first().getByText("No answer", { exact: true })).toBeVisible(WORKED);
    await expect(left.first().getByText("finished without writing an answer")).toBeVisible();
    await expect(left.first().getByText("Ready to review")).toHaveCount(0);
    await left.first().getByRole("button", { name: "Ask again" }).click();
    // The question stands once, under its latest try, with the one way to ask again and what came of the earlier try in it (S-3205).
    await left.getByRole("button", { name: "1 earlier try" }).click();
    await expect(left.locator("[data-earlier-tries]").getByText("finished without writing an answer")).toBeVisible();
    await expect(left.getByText("finished without writing an answer")).toHaveCount(2, WORKED);
    await expect(left.getByRole("button", { name: "Ask again" })).toHaveCount(1);
    await expect(left).toHaveCount(1);
  });

  test("the list under the search box opens what is pressed where a pressed button takes no focus, as in the Mac app (S-3186)", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await signIn(page);
    // The Mac app's engine: a press on a button moves the cursor to nothing, unless the page refuses the press.
    await page.evaluate(() =>
      window.addEventListener("mousedown", (e) => {
        if (e.defaultPrevented || !(e.target as Element).closest("button")) return;
        e.preventDefault();
        (document.activeElement as HTMLElement | null)?.blur();
      }),
    );
    const field = page.getByRole("banner").getByRole("searchbox");
    await field.click();
    await page.getByRole("list", { name: "Results" }).getByRole("button", { name: /^Ask .*earlier answers$/ }).click();
    await expect(page.locator("[data-ask-pane]")).toBeVisible();
    await page.keyboard.press("Escape");
    await field.fill("backup");
    const row = page.getByRole("list", { name: "Results" }).getByRole("button").first();
    await row.click();
    await expect(page.getByRole("list", { name: "Results" })).toHaveCount(0);
    await expect(page).not.toHaveURL(/#\/?today$/);
  });

  test("Escape pressed the moment the pointer comes back from a side-menu link still closes the pane", async ({ page }) => {
    // An Escape sent as the pointer comes back from the side menu to the pane must reach the pane the cursor is in.
    await page.setViewportSize({ width: 1440, height: 900 });
    // The menu gains the entries the add-ons provide when their list is read (the entries below move down by one row). The pointer
    // must rest on a link that stays where it is, so the test starts once that read is in and drawn.
    const panelsRead = page.waitForResponse((r) => r.url().includes("/api/panels"));
    await signIn(page);
    await (await panelsRead).finished();
    await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
    await openAsk(page);
    const pane = page.getByRole("complementary", { name: /^Ask / });
    await expect(pane.getByLabel("Your question")).toBeFocused();
    const link = page.getByRole("navigation", { name: "Views" }).getByRole("link", { name: /^People/ });
    await link.click();
    await expect(page.getByRole("heading", { level: 1, name: "People" })).toBeVisible();
    // The pointer rests on another link of the menu (placed there in one jump, which opens no tooltip: a tooltip opens on a pointer that
    // moves over the link), so nothing opens that could take the Escape below, and an open tooltip closes first on Escape in any case.
    await page.getByRole("navigation", { name: "Views" }).getByRole("link", { name: /^Projects/ }).hover();
    // The pointer arrives at the field and Escape follows in the same moment (what a busy page does to the order of things: the key is
    // handled before the draw that the pointer leaving the link caused), so the two are sent in one step.
    await page.evaluate(() => {
      const field = document.querySelector<HTMLTextAreaElement>("[data-ask-pane] textarea")!;
      field.dispatchEvent(new PointerEvent("pointerover", { bubbles: true, pointerType: "mouse", pointerId: 1 }));
      field.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    });
    await expect(pane).toHaveCount(0);
  });

  test("is full height under the header with its buttons at the bottom edge, the same at 1024px and 1440px", async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 900 });
    await signIn(page);
    for (const width of [1024, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await openAsk(page);
      const pane = page.getByRole("complementary", { name: /^Ask / });
      await expect(pane).toBeVisible();
      const paneBox = (await pane.boundingBox())!;
      const header = (await page.getByRole("banner").boundingBox())!;
      expect(Math.abs(paneBox.y - (header.y + header.height)), `${width}px: the pane starts under the header`).toBeLessThanOrEqual(2);
      expect(Math.abs(paneBox.y + paneBox.height - 900), `${width}px: the pane reaches the bottom of the window`).toBeLessThanOrEqual(2);
      const footer = (await pane.getByRole("button", { name: "Ask", exact: true }).boundingBox())!;
      expect(footer.y + footer.height, `${width}px: the Ask button is at the bottom edge`).toBeGreaterThan(900 - 80);
      expect(footer.y + footer.height).toBeLessThanOrEqual(900);
      await page.keyboard.press("Escape");
      await expect(pane).toHaveCount(0);
    }
  });

  test("is a dialog below 1024px", async ({ page }) => {
    await page.setViewportSize({ width: 900, height: 800 });
    await signIn(page);
    await openAsk(page);
    await expect(page.getByRole("dialog", { name: /^Ask / })).toBeVisible();
    await expect(page.getByRole("complementary", { name: /^Ask / })).toHaveCount(0);
  });
});

test.describe("the stages board", () => {
  test("has a column for each stage, fills the width with no sideways scrolling, and a card moves by the key and its menu", async ({ page }) => {
    for (const width of [1024, 1440, 1920]) {
      await page.setViewportSize({ width, height: 900 });
      await signIn(page, "work/stages");
      await expect(page.getByRole("heading", { level: 1, name: "Stages" })).toBeVisible();
      await page.getByRole("radio", { name: "Board" }).check();
      // The board is drawn from the same reads as the list: waits for the page's ready mark, not for a number of seconds.
      await screenReady(page);
      const board = page.getByRole("group", { name: /, by stage$/ }).first();
      await expect(board).toBeVisible();
      await expect(board.getByRole("heading", { level: 3 }).first()).toBeVisible();
      expect(await noSidewaysScroll(page)).toBeLessThanOrEqual(0);
      const frame = (await board.boundingBox())!;
      expect(frame.x + frame.width).toBeLessThanOrEqual(width);
    }
    // The move key, with the cursor on a card, opens that card's menu.
    const card = page.getByRole("group", { name: /, by stage$/ }).first().getByRole("listitem").first();
    await card.focus();
    await page.keyboard.press("m");
    await expect(page.getByRole("menu")).toBeVisible();
    await expect(page.getByRole("menuitem", { name: "History" })).toBeVisible();
    await page.keyboard.press("Escape");
  });

  test("on a phone the list is the start, one row for each item", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await signIn(page, "work/stages");
    await expect(page.getByRole("heading", { level: 1, name: "Stages" })).toBeVisible();
    await expect(page.getByRole("group", { name: /, by stage$/ })).toHaveCount(0);
    expect(await noSidewaysScroll(page)).toBeLessThanOrEqual(0);
  });
});

/** A wait's own reads are marked as background reads, as the page marks its own: a screen's read holds the assistant's work for a
 * moment, so a poll that counted as a screen would hold what it waits for. */
const QUIET = { headers: { "X-Thimbleby-Read": "background" } };

/** Hands in a note, so a change waits for a look whatever the other tests did before: the server's stand-in assistant files
 * it, and the change is in the list once the server says it is waiting for review. */
async function somethingToLookAt(page: Page) {
  const handed = await page.request.post("api/handin", { data: { note: `Check the proof copies before the phone review (${Date.now()}).` } });
  expect(handed.ok()).toBe(true);
  await expect
    .poll(async () => ((await (await page.request.get("api/changes", QUIET)).json()) as Array<{ state: string }>).some((c) => c.state === "review"), { timeout: 30_000 })
    .toBe(true);
}

/** Hands in a known check-in through the demo API so the test has fresh messages waiting regardless of shared-server state. */
async function somethingToSend(page: Page, baseURL: string) {
  // Review mode is for going through several people: with one, Follow-ups shows their messages in place.
  const sections = async () => ((await (await page.request.get("api/followups", QUIET)).json()) as Array<{ is_pm: boolean; to_send: number }>).filter((s) => !s.is_pm);
  const sentBefore = (await sections()).reduce((total, section) => total + section.to_send, 0);
  const cases = (await (await page.request.get(`${new URL(baseURL).origin}/__e2e/cases`)).json()) as Array<{ id: string; pasted?: string }>;
  const notes = cases.find((c) => c.id === "production-checkin");
  if (!notes?.pasted) throw new Error("The phone review test data is missing.");
  const handed = await page.request.post("api/handin", { data: { pasted: `${notes.pasted}\n(Phone review setup ${Date.now()}).` } });
  expect(handed.ok()).toBe(true);
  await expect
    .poll(async () => {
      const current = await sections();
      return current.filter((section) => section.to_send > 0).length >= 2 && current.reduce((total, section) => total + section.to_send, 0) > sentBefore;
    }, { timeout: 30_000 })
    .toBe(true);
}

/** Opens a screen after something was handed in, from a fresh load, so its list starts with what the server holds. */
async function openFresh(page: Page, hash: string) {
  await page.evaluate((h) => {
    window.location.hash = h;
  }, hash);
  await page.reload();
}

test.describe("the phone's review mode", () => {
  test("What changed is the history: it has no review mode on a phone, and no row asks for an approval", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await signIn(page);
    await somethingToLookAt(page);
    await openFresh(page, "work/changed");
    await expect(page.getByRole("heading", { level: 2, name: "What changed" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Review one at a time" })).toHaveCount(0);
    for (const name of ["Looks good", "Try again", "Choose another account", "Dismiss", "Correct"]) await expect(page.getByRole("main").getByRole("button", { name, exact: true })).toHaveCount(0);
    expect(await noSidewaysScroll(page)).toBeLessThanOrEqual(0);
  });

  test("goes through the messages waiting to be sent one person at a time, with the message's own Copy and Next across the bottom", async ({ page, baseURL }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await signIn(page);
    const sentBefore = ((await (await page.request.get("api/followups")).json()) as Array<{ is_pm: boolean; to_send: number }>)
      .filter((section) => !section.is_pm)
      .reduce((total, section) => total + section.to_send, 0);
    await somethingToSend(page, baseURL!);
    const sentAfter = ((await (await page.request.get("api/followups")).json()) as Array<{ is_pm: boolean; to_send: number }>)
      .filter((section) => !section.is_pm)
      .reduce((total, section) => total + section.to_send, 0);
    expect(sentAfter).toBeGreaterThan(sentBefore);
    await openFresh(page, "work/followups");
    await expect(page.getByRole("heading", { level: 1, name: "Follow-ups" })).toBeVisible();
    await expect(page.getByRole("status", { name: "Loading…" }), "Follow-ups should finish loading before its rows are checked").toHaveCount(0, { timeout: 20_000 });
    const rows = await page
      .getByRole("main")
      .getByRole("list")
      .first()
      .getByRole("listitem")
      .evaluateAll((items) =>
        items.map((item) => ({
          name: item.getAttribute("aria-label"),
          text: item.textContent?.trim() ?? "",
        })),
      );
    const otherPeople = rows.filter((row) => row.name && row.name !== "You");
    expect(otherPeople, `Follow-ups list needs a person other than you; rows shown: ${JSON.stringify(rows)}`).not.toHaveLength(0);

    const filterGroup = page.getByRole("group", { name: "Show" });
    const selectedFilters = await filterGroup.getByRole("button").evaluateAll((buttons) =>
      buttons.filter((button) => button.getAttribute("aria-pressed") === "true").map((button) => button.textContent?.trim().replace(/\s*\d+\+?$/, "")),
    );
    expect(selectedFilters, `Follow-ups filter should be To send; selected filters: ${JSON.stringify(selectedFilters)}`).toEqual(["To send"]);

    const start = page.getByRole("button", { name: "Send one at a time" });
    await expect(start).toBeVisible();
    await start.click();
    // One person at a time: their message, with its own Copy, and only Next in the bar.
    await expect(page.getByRole("textbox", { name: /^Message to / })).toBeVisible();
    await expect(page.getByRole("button", { name: "Copy message" }).last()).toBeVisible();
    const bar = page.getByRole("group", { name: "What to do with this one" });
    await expect(bar).toBeVisible();
    await expect(bar.getByRole("button", { name: "Next" })).toBeVisible();
    await expect(bar.getByRole("button", { name: "Looks good" })).toHaveCount(0);
    expect(await noSidewaysScroll(page)).toBeLessThanOrEqual(0);
    await page.getByRole("button", { name: "Back to the list" }).click();
    await expect(start).toBeVisible();
  });
});

