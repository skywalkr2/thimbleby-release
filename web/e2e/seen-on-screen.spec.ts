// What a person met on their first looks at the installed app, each measured where it was seen (design 7.1, 7.4, 7.7, 7.14): the status
// word whole at every size of text, no hole in a to-do's or an area's page, Today opening with every line closed, a payment that is only
// acknowledged, a day said once, the brief's first sentence, the way to older mail, and a question offered to the assistant before
// "Nothing found". The server is the side filter's, which holds a job, a business and Personal; this only reads it, and what it needs beside
// that is served by the test.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { laidOut } from "./overflow";
import { openScreen } from "./open-screen";
import { pickSide } from "./side-pick";

const LOADED = { timeout: 20_000 };
/** The window sizes the header is read at, and what the installed window's zoom at each text size leaves the page of them. */
const WINDOWS = [1024, 1290, 1440];
const TEXT_SIZES = { normal: 1, larger: 1.5, largest: 2 };
/** The longest words the status chip can say, and an everyday one. */
const STATUS = ["All good", "2 accounts need a look", "Getting your day ready…", "Restart to read older mail", "A connection needs attention", "Backup waiting for your answer", "Waiting for an internet connection"];

const measured = (what: string, value: unknown) => console.log(`${what}: ${JSON.stringify(value)}`);

const read = <T,>(page: Page, path: string): Promise<T> => page.evaluate(async (at) => (await fetch(`/api/${at}`, { headers: { Authorization: "Bearer e2e-token" } })).json(), path) as Promise<T>;

const inHeader = (page: Page, word: string) =>
  page.evaluate(async (say) => {
    const el = document.querySelector<HTMLElement>("[data-status-word]")!;
    el.firstChild!.nodeValue = say;
    const two = () => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done())));
    await two();
    await two();
    const boxes = [...document.querySelectorAll<HTMLElement>("body header > *")].map((kid) => kid.getBoundingClientRect()).filter((box) => box.width > 0);
    return {
      word: el.scrollWidth,
      room: el.clientWidth,
      search: Math.round(document.querySelector("[data-header-ask]")?.getBoundingClientRect().width ?? 0),
      outside: Math.max(0, Math.round(Math.max(...boxes.map((box) => box.right)) - window.innerWidth)),
      over: boxes.slice(1).filter((box, i) => box.left < boxes[i].right - 1).length,
    };
  }, word);

test("at each text size Settings offers and in a window 1024, 1290 and 1440 wide the status word is whole, and the search field is what gives way (S-3239)", async ({ page }) => {
  test.setTimeout(180_000);
  await openScreen(page);
  await expect(page.locator("[data-status-word]")).toBeVisible(LOADED);
  for (const [size, zoom] of Object.entries(TEXT_SIZES)) {
    for (const wide of WINDOWS) {
      const width = Math.floor(wide / zoom);
      await page.setViewportSize({ width, height: 700 });
      const rows = [];
      for (const word of STATUS) {
        const row = await inHeader(page, word);
        rows.push(`${row.word}/${row.room} search ${row.search}`);
        expect.soft(row.word, `${size} text, a ${wide} window (${width}px of page), "${word}" is whole`).toBeLessThanOrEqual(row.room);
        expect.soft({ outside: row.outside, over: row.over }, `${size} text, a ${wide} window, "${word}": every control inside the window and none over another`).toEqual({ outside: 0, over: 0 });
      }
      measured(`${size} text at ${wide} (${width}px)`, rows);
    }
  }
  // The field that gave way is one to type in as soon as the cursor is in it, and nothing leaves the window for it.
  for (const width of [860, 683, 645]) {
    await page.setViewportSize({ width, height: 700 });
    await inHeader(page, STATUS[STATUS.length - 1]);
    const field = page.getByRole("banner").getByRole("searchbox");
    await field.focus();
    await field.fill("the school trip");
    const row = await inHeader(page, STATUS[STATUS.length - 1]);
    measured(`typing at ${width}px`, row);
    expect.soft(row.search, `${width}px: the field being typed in`).toBeGreaterThanOrEqual(170);
    expect.soft({ outside: row.outside, over: row.over }, `${width}px, typing`).toEqual({ outside: 0, over: 0 });
    await field.fill("");
    await field.blur();
  }
});

test("a to-do's page and an area's page have no hole between their parts, stacked or side by side (S-3240)", async ({ page }) => {
  test.setTimeout(120_000);
  await openScreen(page);
  const todo = (await read<{ actions: { id: string }[] }>(page, "open-items")).actions[0];
  const projects = await read<{ id: string }[]>(page, "projects");
  expect(todo).toBeTruthy();
  for (const width of [1440, 1024, 390]) {
    await page.setViewportSize({ width, height: 900 });
    for (const at of [`records/action/${todo.id}`, ...projects.slice(0, 4).map((p) => `records/project/${p.id}`)]) {
      await openScreen(page, at);
      await expect(page.locator(".record-main")).toBeVisible(LOADED);
      const holes = await page.evaluate(() => {
        // Every drawn piece of the page's text and controls, top to bottom: the largest stretch with none in it.
        const grid = document.querySelector(".record-grid")!;
        const gap = parseFloat(getComputedStyle(document.querySelector(".record-main")!).rowGap);
        const parts = [...document.querySelectorAll<HTMLElement>(".record-main > *, .record-side")].filter((part) => part.getBoundingClientRect().height > 0);
        const empty = [...document.querySelectorAll<HTMLElement>(".record-main > *")].filter((part) => getComputedStyle(part).display !== "none" && getComputedStyle(part).position !== "absolute" && part.getBoundingClientRect().height === 0).length;
        const main = parts.filter((part) => part.parentElement!.classList.contains("record-main")).map((part) => part.getBoundingClientRect());
        return {
          gap,
          empty,
          above: Math.round(Math.min(...parts.map((part) => part.getBoundingClientRect().top)) - grid.getBoundingClientRect().top),
          mainAbove: Math.round(main[0].top - document.querySelector(".record-main")!.getBoundingClientRect().top),
          between: Math.max(0, ...main.slice(1).map((box, i) => Math.round(box.top - main[i].bottom))),
        };
      });
      measured(`${at} at ${width}`, holes);
      expect.soft(holes.empty, `${at} at ${width}: no part with nothing in it takes a gap`).toBe(0);
      expect.soft([holes.above, holes.mainAbove], `${at} at ${width}: the page starts right under its name`).toEqual([0, 0]);
      expect.soft(holes.between, `${at} at ${width}: one gap between two parts`).toBeLessThanOrEqual(Math.ceil(holes.gap) + 1);
    }
  }
});

const plain = { untrusted: false, unpriced: 0, actions: [] as string[], questions: [] as string[], outcome: {}, count: 1 };
const DRAFT = "The parcel of bulbs can be collected on Friday.";
const BILL = { ...plain, key: "date_reminder:FACT-90", group: "review", kind: "date_reminder", state: "bill", asks: "act", text: "The piano teacher's invoice", fact: "FACT-90", due: "2026-10-22", ways: ["done", "later", "not_needed"], snooze_days: [] };
const LINES = [
  { ...plain, key: "reply:ACT-91", group: "review", kind: "reply", actions: ["ACT-91"], text: "Tell Osric Pell when to collect", subject: "Collecting the bulbs", person: "PER-91", person_name: "Osric Pell", reply: DRAFT, reply_reviewed: false },
  { ...plain, key: "reminder_digest:quiet", group: "review", kind: "reminder_digest", count: 1, reminders: [{ action: "ACT-92", text: "Water the seedlings", at: "2026-10-18T21:30:00-04:00" }], snoozes: [] },
  BILL,
  { ...BILL, key: "date_reminder:FACT-93", fact: "FACT-93", state: "deadline", asks: "nothing", text: "The seed offer ends on October 22", project: "PRJ-garden", project_name: "Garden", area: "PRJ-garden", area_name: "Garden" },
];
const QUIET = { form: "morning", day: "2026-10-20", forms: ["morning"], quiet: false, afternoon_from_hour: 12, evening_from: "17:00", on_today: 0, revision: "r1", goals: null, message: null, sections: [] as unknown[] };

async function serve(page: Page, lines: unknown[], brief: unknown = { ...QUIET, form: null, forms: [], quiet: true }) {
  const state = { lines };
  await page.route("**/api/today/queue**", (route) => route.fulfill({ json: state.lines }));
  await page.route(/\/api\/brief(\?.*)?$/, (route) => route.fulfill({ json: brief }));
  return state;
}

for (const width of [1440, 1024, 390]) {
  test(`Today opens with every line closed at ${width}px, a payment has Got it, and an offer that ends is no deadline (S-3226, S-3240, S-3242)`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const state = await serve(page, LINES);
    const put: string[] = [];
    await page.route("**/api/date-reminders/put-away", (route) => {
      put.push(route.request().postData() ?? "");
      state.lines = LINES.filter((line) => line.key !== BILL.key);
      return route.fulfill({ json: { signal: "SIG-90", until: null } });
    });
    await openScreen(page);
    const row = (key: string) => page.locator(`[data-line-key="${key}"]`);
    await expect(row("reply:ACT-91")).toBeVisible(LOADED);
    await expect(page.locator("[data-queue-line] [data-inset], [data-queue-line] [aria-expanded='true']")).toHaveCount(0);
    await expect(page.getByText(DRAFT)).toHaveCount(0);
    await expect(page.getByText("Water the seedlings")).toHaveCount(0);
    const heights = await page.locator("[data-queue-line]").evaluateAll((all) => all.map((el) => [el.getAttribute("data-line-key"), Math.round(el.getBoundingClientRect().height)]));
    measured(`closed lines at ${width}`, heights);
    await page.screenshot({ path: info.outputPath(`today-closed-${width}.png`) });

    // Opened by the person, the line shows its draft under it.
    await row("reply:ACT-91").getByRole("button", { name: "Read the reply" }).click();
    await expect(row("reply:ACT-91").getByText(DRAFT)).toBeVisible();
    await row("reply:ACT-91").getByRole("button", { name: "Hide details" }).click();

    // What ends by itself is no deadline of the person's, says its day once, and names its area once.
    const offer = row("date_reminder:FACT-93");
    expect(((await offer.innerText()).match(/Oct(ober)? 22/g) ?? []).length).toBe(1);
    expect(((await offer.innerText()).match(/Garden/g) ?? []).length).toBe(1);
    await expect(offer).not.toContainText(/deadline/i);

    // A payment is acknowledged in one press, with Undo, and is not said to be done.
    await expect(row(BILL.key).getByRole("button", { name: "It's done" })).toHaveCount(0);
    await row(BILL.key).getByRole("button", { name: "Got it" }).click();
    await expect(page.getByText("You won’t be reminded of this payment again.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Undo" }).first()).toBeVisible();
    await expect(row(BILL.key)).toHaveCount(0);
    expect(put).toHaveLength(1);
    await page.screenshot({ path: info.outputPath(`today-got-it-${width}.png`) });
  });
}

test("the brief opens with a whole sentence, the way back to it closes up beside the count, and older mail has its button (S-3237)", async ({ page }, info) => {
  await page.setViewportSize({ width: 1290, height: 850 });
  const part = { ready: false, you: false, closed: false, on_today_line: false, statement: "confirmed", key: "since:CS-1:0", kind: "news", state: "part", text: "Send the inside proofs", detail: "The cover proofs.", person_name: "Maud Orrin", link: { kind: "action", id: "ACT-94" } };
  await serve(page, LINES, { ...QUIET, sections: [{ key: "changed", more: 0, lines: [part] }] });
  const sources = [{ id: "studio", label: "Studio mail", connector: "made-up", connector_label: "Mail", enabled: true, every_minutes: 15, items: 9, reads: ["mail"], last: { outcome: "baseline", started_at: "2026-10-20T07:40:00Z", new: 0, changed: 0, removed: 0 }, read_at: "2026-10-20T07:40:00Z", failures: 0, problem: null, looked_back_to: "2026-10-05", look_back_choices: [30, 90] }];
  await page.route(/\/api\/watch(\?.*)?$/, (route) => route.fulfill({ json: sources }));
  await openScreen(page);
  await expect(page.getByText("Part is done: The cover proofs. Still to do: Send the inside proofs.")).toBeVisible(LOADED);
  await page.screenshot({ path: info.outputPath("brief-1290.png") });
  // Closed, the brief's name follows the count with one separator's room.
  await page.getByRole("button", { name: "Done reading" }).click();
  const back = page.locator("[data-brief-link]");
  await expect(back).toBeVisible(LOADED);
  await laidOut(page);
  const gaps = await page.evaluate(() => {
    const link = document.querySelector<HTMLElement>("[data-brief-link]")!;
    const at = link.getBoundingClientRect();
    // The nearest drawn words to its left on the same line.
    const walk = document.createTreeWalker(document.querySelector("main")!, NodeFilter.SHOW_TEXT);
    let near = -Infinity;
    while (walk.nextNode()) {
      if (link.contains(walk.currentNode) || !(walk.currentNode.textContent ?? "").replace(/[·\s]/g, "")) continue;
      const range = document.createRange();
      range.selectNodeContents(walk.currentNode);
      for (const box of range.getClientRects()) if (Math.abs(box.top + box.height / 2 - (at.top + at.height / 2)) < 8 && box.right <= at.left + 1) near = Math.max(near, box.right);
    }
    return Math.round(at.left - near);
  });
  measured("the brief's name after the words before it", gaps);
  expect(gaps).toBeLessThan(28);

  // The button that reads older mail stands on the line that says it wasn't read, and goes to that source.
  await page.getByRole("button", { name: /^App status: / }).click();
  const unread = page.locator('[data-coverage="looked"]');
  await expect(unread).toContainText("has not been read yet");
  await page.screenshot({ path: info.outputPath("older-mail-1290.png") });
  await unread.getByRole("link", { name: "Read older mail" }).click();
  await expect.poll(() => page.evaluate(() => location.hash)).toContain("connections");
});

for (const width of [1440, 390]) {
  test(`a question in the search field is offered to the assistant above what was not found, and Ask says what is missing only when pressed, at ${width}px (S-3236)`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 850 });
    await page.route(/\/api\/search(\?.*)?$/, (route) => route.fulfill({ json: { query: "", results: [], groups: [], total: 0 } }));
    const answered = { id: "REQ-95", question: "Where are the bulbs kept?", state: "done", waiting: null, created_at: "2026-10-20T10:30:00+00:00", changeset: null, answer: { text: "They are in the shed.", cites: [] }, proposals: [], reports: [], version: 1, waiting_for_go: false, reviewed: false, ops: [] };
    await page.route(/\/api\/asks(\?.*)?$/, (route) => route.fulfill({ json: [answered] }));
    await openScreen(page);
    if (width < 640) await page.locator("[data-ask-button]").click();
    const field = page.getByRole("searchbox").first();
    await field.fill("Where are Maud's zinnias?");
    const none = page.getByText("Nothing found for", { exact: false });
    await expect(none).toBeVisible(LOADED);
    const ask = page.getByRole("button", { name: /^Ask / }).filter({ hasText: "zinnias" });
    const [askBox, noneBox] = [await ask.boundingBox(), await none.boundingBox()];
    measured(`the way to ask and "Nothing found" at ${width}`, [askBox?.y, noneBox?.y]);
    expect(askBox!.y + askBox!.height).toBeLessThanOrEqual(noneBox!.y + 1);
    await page.screenshot({ path: info.outputPath(`search-question-${width}.png`) });

    await ask.click();
    const box = page.getByLabel("Your question");
    await expect(box).toBeVisible(LOADED);
    await box.fill("");
    await expect(page.getByText("Write a question first.")).toHaveCount(0);
    // "Correct it" stands on one line with the answer's other buttons.
    const group = page.getByRole("group", { name: "Did this answer help?" }).first();
    await expect(group).toBeVisible(LOADED);
    const middles = await group.getByRole("button").evaluateAll((all) => all.map((el) => [el.textContent, Math.round(el.getBoundingClientRect().top + el.getBoundingClientRect().height / 2)] as const));
    measured(`the answer's buttons at ${width}`, middles);
    expect(middles.map(([name]) => name)).toContain("Correct it");
    expect(new Set(middles.map(([, y]) => y)).size).toBe(1);
    await page.screenshot({ path: info.outputPath(`ask-answer-${width}.png`) });
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    await expect(page.getByText("Write a question first.")).toBeVisible();
  });
}

test("each number in the menu is the side's that is chosen, and All brings the whole numbers back (S-3209)", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page);
  const { sides } = await page.evaluate(async () => (await fetch("/__e2e/sides")).json()) as { sides: Record<"personal" | "job" | "business", { id: string; name: string }> };
  const waiting = await read<Record<"followups" | "open", { total: number; sides: { side: string; count: number }[] }>>(page, "waiting");
  const says = async (view: string) => Number((await page.locator(`nav a[data-view='${view}'] [data-nav-count]`).first().textContent({ timeout: 1000 }).catch(() => "0")) || 0);
  const expected = (part: "followups" | "open", side?: string) => (side ? (waiting[part].sides.find((s) => s.side === side)?.count ?? 0) : waiting[part].total);
  expect(new Set([sides.job, sides.business, sides.personal].map((side) => expected("open", side.id))).size, "the sides' numbers differ, so one shown for another would be seen").toBeGreaterThan(1);
  for (const side of [sides.job, sides.business, sides.personal, null]) {
    await pickSide(page, side?.name ?? "All");
    await expect.poll(async () => [await says("work/followups"), await says("work/open")], { message: side?.name ?? "All", ...LOADED }).toEqual([expected("followups", side?.id), expected("open", side?.id)]);
  }
  measured("the counts", waiting.open);
});
