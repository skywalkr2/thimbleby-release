// A background arrival while the person is typing in a line leaves the page as it was (design 7.7; S-0933): the selected line,
// the typed words, the cursor and the list's scroll position stay put, and the new line waits behind "Show 1 new item" in the count line. The
// queue is served by the test, and the arrival is the live stream's next hello, which makes the page ask again; it shares the server of
// Today's capacity. Pictures only when a capture folder is given (SHOT_DIR).
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";

const base = { untrusted: false, unpriced: 0, actions: [] as string[], questions: [] as string[], outcome: {}, count: 1 };
const decision = (n: number) => ({ ...base, key: `decision:Q-${n}`, group: "decide", kind: "decision", text: `Cover finish ${n}: matte or soft-touch?`, question: `Q-${n}` });
const first = Array.from({ length: 20 }, (_, n) => decision(n + 1));
const arrival = decision(99);

const question = (n: number) => ({ id: `Q-${n}`, title: `Cover finish ${n}: matte or soft-touch?`, text: "", links: [], kind: "decision", status: "open", sent: null, waiting_days: null, chase_due: false, chases: 0, about: null, options: [] });
const followups = (lines: unknown[]) => [{ person: "PER-1", name: "Pat Example", is_pm: true, questions: (lines as { question: string }[]).map((l) => question(Number(l.question.slice(2)))), actions: [], message: "", to_send: 0 }];

/** A side whose name makes Today's count line ("20 things on the … side need you") nearly fill a 390px window. */
const SIDE = { project: "PRJ-steady", kind: "business", name: "Harborview Print and Bindery Co", removable: false, filed: 0 };

// The count line starts with the day's date, so its width decides how near the line is to wrapping. The page reads one fixed day,
// so the line is as near to wrapping on every day the test runs. Only the date moves: timers and the live stream keep real time.
const DAY = "2026-12-02T10:00:00";

async function serve(page: Page, side = false) {
  await page.addInitScript((day) => {
    const Real = Date;
    const shift = new Real(day).getTime() - Real.now();
    class Fixed extends Real {
      constructor(...args: unknown[]) {
        super(...((args.length ? args : [Real.now() + shift]) as [number]));
      }
      static now() {
        return Real.now() + shift;
      }
    }
    globalThis.Date = Fixed as DateConstructor;
  }, DAY);
  const state = { lines: (side ? first.map((line) => ({ ...line, side: SIDE.project })) : first) as unknown[], asked: 0 };
  if (side) {
    await page.addInitScript((id) => window.localStorage.setItem("cockpit:side-filter", id), SIDE.project);
    await page.route("**/api/setup/business", (route) =>
      route.fulfill({ json: { business: true, name: "Pat Example", personal: "PRJ-personal", sides: [SIDE], chosen: null } }),
    );
  }
  await page.route("**/api/today/queue**", (route) => {
    state.asked += 1;
    return route.fulfill({ json: state.lines });
  });
  // The live stream says "hello" each time it connects, and the page then asks for everything again; served as a stream that ends
  // at once, it reconnects every few seconds, so each reconnect is one background update of the same kind a server's change brings.
  await page.route("**/api/events", (route) => route.fulfill({ status: 200, contentType: "text/event-stream", body: "event: hello\ndata: {}\n\n" }));
  await page.route("**/api/followups", (route) => route.fulfill({ json: followups(state.lines) }));
  // No brief to read, so every line of the long list shows and the page is scrolled to one far down it.
  await page.route(/\/api\/brief(\?.*)?$/, (route) => route.fulfill({ json: { form: null, day: DAY.slice(0, 10), forms: [], quiet: true, afternoon_from_hour: 12, evening_from: "17:00", on_today: 0, sections: [], goals: null, message: null } }));
  return state;
}

/** The scrolled thing: the nearest scrolling ancestor of the queue, else the page. */
const scrollOf = (page: Page) =>
  page.evaluate(() => {
    let el: HTMLElement | null = document.querySelector("[data-queue-line]");
    while (el && el !== document.body) {
      const o = getComputedStyle(el).overflowY;
      if ((o === "auto" || o === "scroll") && el.scrollHeight > el.clientHeight) return Math.round(el.scrollTop);
      el = el.parentElement;
    }
    return Math.round(window.scrollY);
  });

const scrollTo = (page: Page, key: string) =>
  page.evaluate((k) => {
    const target = document.querySelector(`[data-line-key="${CSS.escape(k)}"]`) as HTMLElement;
    target.scrollIntoView({ block: "center" });
  }, key);

const snapshot = (page: Page, key: string) =>
  page.evaluate((k) => {
    const row = document.querySelector(`[data-line-key="${CSS.escape(k)}"]`);
    const active = document.activeElement as HTMLElement | null;
    // What is open under the line, and how many lines are open.
    const opened = row?.querySelector("[data-inset]");
    return {
      focused: active ? `${active.tagName}|${active.getAttribute("aria-label") ?? active.getAttribute("name") ?? ""}|${active.closest("[data-line-key]")?.getAttribute("data-line-key") ?? ""}` : "",
      text: active instanceof HTMLTextAreaElement || active instanceof HTMLInputElement ? active.value : null,
      rowTop: row ? Math.round(row.getBoundingClientRect().top) : null,
      opened: opened ? `${Math.round(opened.getBoundingClientRect().height)}|${opened.textContent ?? ""}` : null,
      openLines: document.querySelectorAll("[data-inset]").length,
      rows: document.querySelectorAll("[data-queue-line]").length,
      // The count line's words, without the lines a narrow window puts under it in the same subtitle.
      countText: (() => {
        const line = document.querySelector("[data-new-slot]")?.parentElement?.cloneNode(true) as HTMLElement | undefined;
        line?.querySelectorAll("[data-what-was-done]").forEach((el) => el.remove());
        return line?.textContent ?? "";
      })(),
      // The count line's height without the room "N new" holds: shorter than with it when adding "· 1 new" is what wraps the line.
      countBare: (() => {
        const room = document.querySelector<HTMLElement>("[data-new-room]");
        const line = document.querySelector("[data-new-slot]")?.parentElement;
        if (!room || !line) return -1;
        room.style.display = "none";
        const height = Math.round(line.getBoundingClientRect().height);
        room.style.display = "";
        return height;
      })(),
      // Today's count line ("… · 20 things need you"), where "Show N new" is drawn.
      countLine: Math.round(document.querySelector("[data-new-slot]")?.parentElement?.getBoundingClientRect().height ?? -1),
    };
  }, key);

const shot = async (page: Page, name: string) => {
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/${process.env.SHOT_TAG ?? "after"}-${name}.png` });
};

async function arrives(page: Page, size: { width: number; height: number; wide: boolean; side?: boolean }) {
  {
    const state = await serve(page, size.side);
    await page.setViewportSize({ width: size.width, height: size.height });
    await openScreen(page, "today");
    await expect(page.locator("[data-queue-line]").first()).toBeVisible();
    const key = "decision:Q-12";
    await scrollTo(page, key);
    const row = page.locator(`[data-line-key="${key}"]`);
    // Select the line, which opens its answer box under it.
    await row.getByText("Cover finish 12").first().click();
    const box = row.locator("[data-inset]").getByRole("textbox", { name: "Your answer" });
    // Choosing the line opens its answer: the box is waited for, never pressed for a second time while the line is opening.
    await expect(box).toBeVisible();
    await box.click();
    await box.fill("Soft-touch, because of the fingerprints");
    await expect(box).toBeFocused();
    const scrolled = await scrollOf(page);
    expect(scrolled, "the list is scrolled before the arrival").toBeGreaterThan(0);
    const before = { ...(await snapshot(page, key)), scroll: scrolled };
    await shot(page, `steady-${size.width}-before`);

    // One background update: a new line, ranked first, and the page asks again as it does on coming back to the window.
    state.lines = [size.side ? { ...arrival, side: SIDE.project } : arrival, ...state.lines];
    const asked = state.asked;
    await expect.poll(() => state.asked, { message: "the queue was asked for again" }).toBeGreaterThan(asked + 0);
    // "Show 1 new item" is in Today's count line, above the list: it may be out of view while the person works farther down. Its
    // name carries the exact count; on a phone its words are a fixed "New".
    await expect(page.locator("[data-new-slot]").getByRole("button", { name: "Show 1 new item" })).toBeAttached();
    if (!size.wide) await expect(page.locator("[data-new-slot]").getByRole("button", { name: "Show 1 new item" })).toHaveText("New");
    await expect(page.locator(`[data-line-key="${arrival.key}"]`)).toHaveCount(0);

    const after = { ...(await snapshot(page, key)), scroll: await scrollOf(page) };
    console.log(`STEADY ${size.width} before ${JSON.stringify(before)} after ${JSON.stringify(after)}`);
    await shot(page, `steady-${size.width}-after`);
    expect(after.focused, "the cursor").toBe(before.focused);
    expect(after.text, "the typed words").toBe(before.text);
    expect(before.openLines, "one line is open").toBe(1);
    expect(after.opened, "what is open under the line").toBe(before.opened);
    expect(after.openLines, "the same one line is open").toBe(1);
    expect(after.rows, "the rows on screen").toBe(before.rows);
    expect(Math.abs(after.scroll - before.scroll), "the list's scroll position").toBeLessThanOrEqual(1);
    expect(Math.abs((after.rowTop ?? 0) - (before.rowTop ?? 0)), "the selected row's place on screen").toBeLessThanOrEqual(1);
    expect(after.countLine, "the count line keeps its height").toBe(before.countLine);
    if (size.side) {
      // The side's count line is close to wrapping: without the room "N new" holds it is shorter, so "· 1 new" is what wraps
      // it; the room is held before the arrival, and the side's name is still there in full after it.
      expect(before.countText, "the count line names the side").toContain(SIDE.name);
      expect(before.countBare, "the count line wraps only because of '· 1 new'").toBeLessThan(before.countLine);
      expect(after.countText, "the side's name stays whole").toContain(SIDE.name);
    }
    if (!size.wide) {
      // The count grows from 1 to 10 while the person keeps typing: nine more lines arrive, and the count line, the cursor, the
      // words, the row and the scroll stay as they were before the first arrival.
      state.lines = [...Array.from({ length: 9 }, (_, n) => ({ ...decision(100 + n), ...(size.side ? { side: SIDE.project } : {}) })), ...state.lines];
      const again = state.asked;
      await expect.poll(() => state.asked, { message: "the queue was asked for again" }).toBeGreaterThan(again + 0);
      await expect(page.locator("[data-new-slot]").getByRole("button", { name: "Show 10 new items" })).toBeAttached();
      const ten = { ...(await snapshot(page, key)), scroll: await scrollOf(page) };
      console.log(`STEADY ${size.width} ten ${JSON.stringify(ten)}`);
      await shot(page, `steady-${size.width}-ten`);
      // On a phone the line says a fixed "New" whatever the count; the exact count is the control's name and the announcement.
      expect(ten.countText, "the count line says New").toMatch(/ · New$/);
      expect(ten.countText, "no count in the line's own words").not.toContain("10 new");
      await expect(page.getByRole("status").filter({ hasText: "10 new lines" })).toBeAttached();
      if (size.side) expect(ten.countText, "the side's name stays whole at 10").toContain(SIDE.name);
      expect(ten.countLine, "the count line keeps its height at 10").toBe(before.countLine);
      expect(ten.focused, "the cursor at 10").toBe(before.focused);
      expect(ten.text, "the typed words at 10").toBe(before.text);
      expect(ten.rows, "the rows on screen at 10").toBe(before.rows);
      expect(Math.abs((ten.rowTop ?? 0) - (before.rowTop ?? 0)), "the selected row's place on screen at 10").toBeLessThanOrEqual(1);
      expect(Math.abs(ten.scroll - before.scroll), "the list's scroll position at 10").toBeLessThanOrEqual(1);
    }
    await expect(box).toHaveValue("Soft-touch, because of the fingerprints");
  }
}

test("at 1680px a background arrival during an edit moves nothing: the line, the words, the cursor and the scroll stay", async ({ page }) => {
  await arrives(page, { width: 1680, height: 900, wide: true });
});

test("at 390px background arrivals from 0 to 1 to 10 new during an edit move nothing: the line, the words, the cursor, the header and the scroll stay", async ({ page }) => {
  await arrives(page, { width: 390, height: 844, wide: false });
});

test("at 390px under a named side whose count line nearly wraps, background arrivals from 0 to 1 to 10 new keep the header's height and move nothing", async ({ page }) => {
  await arrives(page, { width: 390, height: 844, wide: false, side: true });
});
