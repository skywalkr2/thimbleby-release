// The briefing page, in a browser (S-0932, design 6.32 and 7.7): Today's card says the day in one sentence and opens the page; the
// page says what changed, what follows from it, what can be prepared next and what the briefing rests on, on a quiet day and on a
// busy one; a delayed source recovering and a background update while the person types each wait behind "Show updated
// briefing" and keep the person's place; and opening or reopening the page or a meeting's prep asks nothing of the assistant and
// writes nothing but the one mark the card already makes (that the morning brief was shown).
//
// The brief and Today's queue are served by the test, so each day is exactly the day it names; the meeting is the entry the meetings
// server seeded (so the prep is the server's own, read by rules). A background update is the live stream's next hello, which makes the
// page ask again, the way coming back to the window or another window's change does. Pictures only when a capture folder is given
// (SHOT_DIR).
import { expect, type Page } from "@playwright/test";
import { serverNow, test } from "./test";
import { momentAt } from "./clock";
import { openScreen } from "./open-screen";
import { checkAccessibility, collectProblems } from "./journey-helpers";

interface Seeded {
  enabled: boolean;
  guest: { id: string; name: string };
  coming: { id: string; title: string };
  promise: { id: string; text: string };
}
const seeded = async (page: Page): Promise<Seeded> => (await page.request.get("/__e2e/meetings")).json();

type Json = Record<string, unknown>;
// Times are written against the server's own moment, which is the page's, so "5 minutes ago" is that on the screen.
let NOW = Date.parse(momentAt);
const minutesAgo = (n: number) => new Date(NOW - n * 60_000).toISOString();
const later = (n: number) => new Date(NOW + n * 60_000).toISOString();

const line = (over: Json): Json => ({ ready: false, you: false, on_today_line: false, statement: "confirmed", subjects: [], related: [], ...over });
const source = (over: Json): Json => ({ unprocessed: 0, tied_older: 0, ...over });
const mail = () => source({ source: "SRC-mail", label: "Mail", status: "current", last_checked_at: minutesAgo(5) });
const ready = () => ({ state: "ready", sources: [mail()], gaps: [], checked_by: minutesAgo(5), unprocessed: 0, new_unprocessed: 0 });
const calendarHeld = () => source({ source: "SRC-cal", label: "Studio calendar", status: "waiting", last_checked_at: minutesAgo(26 * 60), why: "check_throttled", until: later(20) });
const held = () => ({ state: "preparing", sources: [mail(), calendarHeld()], gaps: ["SRC-cal"], checked_by: minutesAgo(26 * 60), unprocessed: 0, new_unprocessed: 0 });
const never = () => ({ state: "preparing", sources: [mail(), source({ source: "SRC-cal", label: "Studio calendar", status: "waiting" })], gaps: ["SRC-cal"], checked_by: minutesAgo(5), unprocessed: 0, new_unprocessed: 0 });

const today = () => new Date(NOW).toISOString().slice(0, 10);
const brief = (over: Json): Json => ({
  form: "morning",
  day: today(),
  forms: ["morning"],
  quiet: false,
  afternoon_from_hour: 12,
  on_today: 0,
  revision: "r1",
  prepared_at: minutesAgo(3),
  coverage: ready(),
  sections: [],
  goals: null,
  message: null,
  ...over,
});

const QUESTION = "decision:Q-1";
const decision = (key: string): Json => ({ untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, count: 1, key, group: "decide", kind: "decision", text: "Accept the printer's later date?", question: "Q-1" });
const filler = (n: number): Json => ({ ...decision(`decision:Q-${100 + n}`), text: `Cover finish ${n}: matte or soft-touch?`, question: `Q-${100 + n}` });

/** A day with a moved meeting, the clash it makes, a promise to prepare for and a decision on Today. */
function busy(found: Seeded, over: Json = {}): Json {
  return brief({
    sections: [
      {
        key: "changed",
        more: 0,
        lines: [
          line({
            key: "invitation:EVT-moved:moved",
            kind: "invitation",
            change: "moved",
            text: "Proof review",
            day: today(),
            at: "15:00",
            from_day: today(),
            from_at: "10:00",
            link: { kind: "event", id: found.coming.id },
            related: [line({ key: "consequence:EVT-moved:EVT-clash:clash_made", kind: "consequence", statement: "consequence", change: "clash_made", text: "Proof review", other: "Dentist", at: "15:00", day: today() })],
          }),
        ],
      },
      {
        key: "prepare",
        more: 0,
        lines: [
          line({
            key: `prepare:${found.coming.id}:${today()}`,
            kind: "prepare",
            statement: "consequence",
            text: found.coming.title,
            day: today(),
            at: "10:00",
            count: 1,
            link: { kind: "event", id: found.coming.id },
            related: [line({ key: `commitment:${found.coming.id}:${found.promise.id}`, kind: "commitment", change: "promised_by", person: found.guest.id, person_name: found.guest.name, text: found.promise.text, day: today(), link: { kind: "action", id: found.promise.id } })],
          }),
        ],
      },
      { key: "yes", more: 0, lines: [line({ key: `yes:${QUESTION}`, kind: "yes", statement: "proposed", queue: QUESTION, text: "Accept the printer's later date?" })] },
    ],
    ...over,
  });
}

interface State {
  brief: Json;
  asked: number;
  queue: Json[];
}

/** Serves the brief and Today's queue; the live stream says "hello" and ends, so it reconnects every few seconds and each reconnect is one background update. */
async function serve(page: Page, state: State) {
  await page.route(/\/api\/brief(\?.*)?$/, (route) => {
    state.asked += 1;
    return route.fulfill({ json: state.brief });
  });
  await page.route("**/api/today/queue**", (route) => route.fulfill({ json: state.queue }));
  await page.route("**/api/followups", (route) => route.fulfill({ json: [] }));
  // A person with two sides, so the side selector is drawn in the header.
  await page.route("**/api/setup/business**", (route) =>
    route.fulfill({
      json: {
        business: true,
        name: "Northwind Clinic",
        personal: "PRJ-0",
        sides: [
          { project: "PRJ-1", kind: "business", name: "Northwind Clinic", removable: false, filed: 0 },
          { project: "PRJ-2", kind: "job", name: "Lantern Row Studio", removable: false, filed: 0 },
        ],
        chosen: null,
      },
    }),
  );
  await page.route("**/api/views", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/events", (route) => route.fulfill({ status: 200, contentType: "text/event-stream", body: "event: hello\ndata: {}\n\n" }));
}

/** A picture of the whole page, and on a phone also of what the window shows first (the bottom bar covers nothing in the whole-page one). */
const shot = async (page: Page, name: string) => {
  if (!process.env.SHOT_DIR) return;
  const path = (suffix: string) => `${process.env.SHOT_DIR}/${process.env.SHOT_TAG ?? "after"}-${name}${suffix}.png`;
  const size = page.viewportSize() ?? { width: 1440, height: 900 };
  if (size.width >= 640) return void (await page.screenshot({ path: path(""), fullPage: true }));
  await page.screenshot({ path: path("-viewport"), fullPage: false });
  // The whole page: the window is made as tall as the page, so the bar at the bottom covers nothing.
  const height = await page.evaluate(() => document.documentElement.scrollHeight);
  await page.setViewportSize({ width: size.width, height });
  await page.screenshot({ path: path(""), fullPage: false });
  await page.setViewportSize(size);
};

const heading = (page: Page) => page.getByRole("heading", { level: 1, name: "Daily briefing" });
const opened = async (page: Page) => {
  await expect(heading(page)).toBeVisible();
  await expect(page.locator("[data-briefing]")).toBeVisible();
};

/** The key of the Today line that holds the cursor. */
const cursorLine = (page: Page) => page.evaluate(() => document.activeElement?.closest("[data-line-key]")?.getAttribute("data-line-key") ?? "");

test.describe("the briefing page", () => {
  test.beforeEach(async ({ baseURL }) => {
    NOW = await serverNow(baseURL as string);
  });

  test("a day verified quiet says so plainly and on what it rests, with no empty section and nothing to prepare", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    await serve(page, { brief: brief({ quiet: true, revision: "q1" }), asked: 0, queue: [] });
    await page.setViewportSize({ width: 1440, height: 900 });
    await openScreen(page, "today");
    const card = page.locator("[data-brief]");
    await expect(card.locator("[data-brief-sentence]")).toContainText(/^No decisions need you right now\. Based on Mail, checked by /);
    await card.getByRole("button", { name: "Read the briefing" }).click();
    await opened(page);
    await expect(page.locator("[data-briefing-quiet]")).toHaveText(/^No decisions need you right now\. Based on Mail, checked by /);
    await expect(page.locator("[data-briefing-quiet]")).toHaveAttribute("data-briefing-quiet", "quiet");
    // No part is drawn empty, and no coverage warning is drawn over a day that is verified.
    await expect(page.locator("[data-part]")).toHaveCount(0);
    await expect(page.locator("[data-coverage]")).toHaveCount(0);
    await expect(page.locator("[data-briefing-state]")).not.toContainText("Prepared at");
    await expect(page.locator("[data-page-header]")).toContainText("Prepared at");
    // No separator dangles at the end of the subtitle.
    expect(((await page.locator("[data-page-header] p").first().innerText()) ?? "").trim().endsWith("·")).toBe(false);
    await shot(page, "briefing-quiet-1440");
    await checkAccessibility(page);
    expect(problems).toEqual([]);
  });

  test("a quiet day whose calendar is still waiting for its first check is Limited coverage and never quiet", async ({ page }) => {
    await serve(page, { brief: brief({ quiet: false, coverage: never(), revision: "w1" }), asked: 0, queue: [] });
    await page.setViewportSize({ width: 1440, height: 900 });
    await openScreen(page, "today");
    await expect(page.locator("[data-brief-sentence]")).toContainText("Not up to date: Studio calendar.");
    await expect(page.locator("[data-brief-sentence]")).not.toContainText("No decisions need you");
    await page.locator("[data-brief]").getByRole("button", { name: "Read the briefing" }).click();
    await opened(page);
    const gap = page.locator('[data-briefing-state] [data-source="SRC-cal"]');
    await expect(gap).toContainText("Studio calendar");
    await expect(gap).toContainText("Waiting");
    await expect(gap).toContainText("Never checked");
    await expect(page.locator("[data-briefing-quiet]")).toHaveAttribute("data-briefing-quiet", "waiting");
    await expect(page.locator("[data-briefing]")).not.toContainText("No decisions need you");
    await shot(page, "briefing-limited-1440");
  });

  test("the busy day: the moved meeting and its clash, the commitment to prepare for with its preparation, and the decision through Today's own line", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const found = await seeded(page);
    expect(found.enabled).toBe(true);
    await serve(page, { brief: busy(found), asked: 0, queue: [decision(QUESTION), ...[1, 2, 3].map(filler)] });
    await page.setViewportSize({ width: 1440, height: 900 });
    await openScreen(page, "today");
    // Today's card says the first change with what follows from it.
    await expect(page.locator("[data-brief-sentence]")).toContainText(/Possible consequence: Proof review now overlaps Dentist/);
    await page.locator("[data-brief]").getByRole("button", { name: "Read the briefing" }).click();
    await opened(page);
    // The cursor is on the page's heading when it opens.
    await expect(heading(page)).toBeFocused();

    // The consequence leads, with the confirmed change under it; what to prepare and the decision follow, in that order.
    const moved = page.locator('[data-lead][data-line="invitation:EVT-moved:moved"]');
    await expect(moved).toContainText("Confirmed change");
    await expect(moved.locator("[data-consequence]")).toContainText("Proof review now overlaps Dentist at");
    const tops = await page.evaluate(() => ["[data-lead]", '[data-part="coming"]', '[data-part="decision"]'].map((q) => Math.round(document.querySelector(q)?.getBoundingClientRect().top ?? -1)));
    expect(tops[0]).toBeLessThan(tops[1]);
    expect(tops[1]).toBeLessThan(tops[2]);
    const coming = page.locator('[data-part="coming"]');
    await expect(coming).toContainText(found.coming.title);
    await expect(coming).toContainText(found.promise.text);
    await shot(page, "briefing-busy-1440");
    await checkAccessibility(page);

    // The decision is Today's: one control to the row, and no second Approve on the page.
    const proposal = page.locator(`[data-line="yes:${QUESTION}"]`);
    await expect(proposal).toContainText("Proposed");
    await expect(proposal.getByRole("button")).toHaveCount(1);
    await expect(page.getByRole("button", { name: /approve|send|keep/i })).toHaveCount(0);
    await proposal.getByRole("button", { name: /See the decision/ }).click();
    await expect(page.getByRole("heading", { level: 1 })).not.toHaveText("Daily briefing");
    await expect.poll(() => cursorLine(page)).toBe(QUESTION);
    expect(problems).toEqual([]);
  });

  test("opening and reopening the briefing and a meeting's prep asks nothing of the assistant and writes nothing but the card's own mark", async ({ page }) => {
    const found = await seeded(page);
    const writes: string[] = [];
    page.on("request", (request) => {
      // Signing the page in is the harness's own write, not the page's.
      const path = new URL(request.url()).pathname;
      if (request.method() !== "GET" && path.includes("/api/") && !path.endsWith("/api/session")) writes.push(`${request.method()} ${path}`);
    });
    await serve(page, { brief: busy(found), asked: 0, queue: [decision(QUESTION)] });
    await page.setViewportSize({ width: 1440, height: 900 });
    await openScreen(page, "today");
    for (let round = 0; round < 2; round += 1) {
      await page.locator("[data-brief]").getByRole("button", { name: "Read the briefing" }).click();
      await opened(page);
      await page.locator('[data-part="coming"]').getByRole("button", { name: /Open preparation/ }).click();
      await expect(page.getByRole("region", { name: "Before the meeting" })).toBeVisible();
      await page.getByRole("link", { name: "Back to Daily briefing" }).click();
      await opened(page);
      await page.getByRole("link", { name: "Back to Today" }).click();
      await expect(page.locator("[data-brief]")).toBeVisible();
    }
    // The only write is the mark that the morning brief was shown, made by the card on Today, once for the day; the page itself writes
    // nothing, and no request goes to the assistant (nothing is asked, drafted or handed over).
    expect(writes.filter((w) => w !== "POST /api/brief/seen")).toEqual([]);
    expect(writes.filter((w) => w === "POST /api/brief/seen").length).toBeLessThanOrEqual(1);
  });

  test("a meeting's prep opened from the briefing says what is known and where it stops, and goes back to the briefing", async ({ page }) => {
    const found = await seeded(page);
    let availability = "";
    await page.route("**/api/meetings/*/prep**", async (route) => {
      const real = await route.fetch();
      const body = await real.json();
      availability = body.known?.availability ?? "nobody";
      body.known = { time: "checked", checked_at: minutesAgo(26 * 60), source: "Studio calendar", source_status: "waiting", agenda: body.known?.agenda ?? "unknown", availability: body.known?.availability ?? "nobody" };
      await route.fulfill({ response: real, json: body });
    });
    await serve(page, { brief: busy(found), asked: 0, queue: [] });
    await openScreen(page, "briefing");
    await page.locator('[data-part="coming"]').getByRole("button", { name: /Open preparation/ }).click();
    const known = page.getByRole("list", { name: "What is known" });
    await expect(known).toContainText("Time and attendees · last checked");
    await expect(known).toContainText("Studio calendar is behind, so this may have changed.");
    await expect(known).not.toContainText("Time and attendees · checked");
    await expect(known).toContainText("Agenda · not known");
    // Availability is the server's own, never overwritten by the test.
    if (availability === "known") await expect(known).toContainText("Availability · everyone has answered");
    else if (availability === "unknown") await expect(known).toContainText("Availability · someone hasn't answered");
    else await expect(known).not.toContainText("Availability");
    await shot(page, "meeting-prep-from-briefing-1440");
    await page.getByRole("link", { name: "Back to Daily briefing" }).click();
    await opened(page);
  });

  test("a delayed source recovering: the gap is held with its last good check and retry time, then Show updated briefing, and pressed, the gap is gone and the change appears once", async ({ page }) => {
    const found = await seeded(page);
    const state: State = { brief: busy(found, { coverage: held(), revision: "held" }), asked: 0, queue: [] };
    await serve(page, state);
    await page.setViewportSize({ width: 1440, height: 900 });
    await openScreen(page, "briefing");
    const gap = page.locator('[data-briefing-state] [data-source="SRC-cal"]');
    // On a desktop the gap is in the side panel, and the main column holds no coverage box nor summary.
    await expect(page.locator("[data-coverage], [data-gap-summary]")).toHaveCount(0);
    await expect(gap).toContainText("Last checked");
    await expect(gap).toContainText("The service asked to slow down, so reading waits. Next try");
    await shot(page, "briefing-held-1440");
    const top = await page.locator('[data-part="matters"]').evaluate((el) => Math.round(el.getBoundingClientRect().top));

    // The calendar recovers: its check succeeds and a new meeting change comes in with it.
    const recovered = busy(found, { coverage: ready(), revision: "recovered" });
    (recovered.sections as Json[])[0] = {
      key: "changed",
      more: 0,
      lines: [line({ key: "invitation:EVT-venue:moved", kind: "invitation", change: "moved", text: "Venue visit", day: today(), at: "15:00", from_day: today(), from_at: "13:00" })],
    };
    state.brief = recovered;
    const before = state.asked;
    await expect.poll(() => state.asked, { message: "the brief was asked for again" }).toBeGreaterThan(before);
    const show = page.getByRole("button", { name: "Show updated briefing" });
    await expect(show).toBeVisible();
    // Nothing under the person moved or changed: the gap is still there, the new change is not.
    await expect(gap).toBeVisible();
    await expect(page.locator('[data-line="invitation:EVT-venue:moved"]')).toHaveCount(0);
    expect(await page.locator('[data-part="matters"]').evaluate((el) => Math.round(el.getBoundingClientRect().top))).toBe(top);

    await show.click();
    await expect(page.locator("[data-briefing-state] [data-gap]")).toHaveCount(0);
    await expect(page.locator('[data-line="invitation:EVT-venue:moved"]')).toHaveCount(1);
    await expect(page.getByRole("button", { name: "Show updated briefing" })).toHaveCount(0);
    await shot(page, "briefing-recovered-1440");
  });

  test("a background update while the person types in the week's goals leaves the words, the cursor and the page's place, and waits for Show updated briefing", async ({ page }) => {
    const goals = { first: today(), last: today(), confirmed: false, goals: [], proposed: [], proposed_sides: [], fewest: 1, most: 5, offer: "none", can_offer: false };
    const many = Array.from({ length: 24 }, (_, n) => line({ key: `news:${n}`, kind: "requested_action", text: `Bring document ${n}`, person_name: "Pat Example" }));
    const base = brief({ form: "monday", forms: ["monday", "morning"], goals, sections: [{ key: "changed", more: 0, lines: many }], revision: "m1" });
    const state: State = { brief: base, asked: 0, queue: [] };
    await serve(page, state);
    await page.setViewportSize({ width: 1024, height: 700 });
    await openScreen(page, "briefing");
    await page.getByRole("button", { name: "Set goals" }).click();
    const box = page.getByRole("textbox", { name: "Goal 1" });
    await expect(box).toBeFocused();
    await box.fill("Ship the proof");
    await page.evaluate(() => window.scrollTo(0, 240));
    const placed = await page.evaluate(() => Math.round(window.scrollY));
    expect(placed).toBeGreaterThan(0);

    state.brief = { ...base, revision: "m2", coverage: held() };
    const before = state.asked;
    await expect.poll(() => state.asked).toBeGreaterThan(before);
    await expect(page.getByRole("button", { name: "Show updated briefing" })).toBeVisible();
    await expect(box).toHaveValue("Ship the proof");
    await expect(box).toBeFocused();
    expect(await page.evaluate(() => Math.round(window.scrollY))).toBe(placed);
    await expect(page.locator("[data-coverage]")).toHaveCount(0);
  });

  test("Back to Today returns to the place Today was left, with the cursor on its heading", async ({ page }) => {
    await serve(page, { brief: brief({ quiet: true, revision: "q1" }), asked: 0, queue: Array.from({ length: 30 }, (_, n) => filler(n + 1)) });
    await page.setViewportSize({ width: 390, height: 800 });
    await openScreen(page, "today");
    const card = page.locator("[data-brief]");
    // On a phone the card is one line until it is unfolded.
    await card.getByRole("button", { name: /brief/i }).first().click();
    const read = card.getByRole("button", { name: "Read the briefing" });
    await read.scrollIntoViewIfNeeded();
    const place = await page.evaluate(() => Math.round(window.scrollY));
    expect(place).toBeGreaterThan(200);
    await read.click();
    await opened(page);
    await expect(heading(page)).toBeFocused();
    await page.getByRole("link", { name: "Back to Today" }).click();
    await expect(page.locator("[data-brief]")).toBeVisible();
    await expect.poll(() => page.evaluate(() => Math.round(window.scrollY))).toBeGreaterThan(place - 4);
    expect(await page.evaluate(() => Math.round(window.scrollY))).toBeLessThan(place + 4);
  });

  for (const size of [
    { width: 1440, height: 900, columns: 2 },
    { width: 1024, height: 768, columns: 2 },
    { width: 390, height: 844, columns: 1 },
  ]) {
    test(`at ${size.width}px the page has no sideways scroll, its columns ${size.columns === 2 ? "sit side by side" : "stack"}, and the keyboard reaches the decision`, async ({ page }) => {
      const found = await seeded(page);
      await serve(page, { brief: busy(found, { coverage: held() }), asked: 0, queue: [decision(QUESTION)] });
      await page.setViewportSize({ width: size.width, height: size.height });
      await openScreen(page, "briefing");
      await expect(page.locator("[data-briefing-state]")).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
      // The one control that chooses the side is on the page at every width: in the app's header, or the strip under it on a phone.
      await expect(page.getByRole("button", { name: /^Filter by side: / })).toBeVisible();
      // A material gap is one summary near the top on a phone, and sits in the side panel alone beside the page.
      const summary = page.locator("[data-gap-summary]");
      if (size.columns === 1) {
        await expect(summary).toContainText("Studio calendar is waiting.");
        const lead = await page.evaluate(() => Math.round(document.querySelector("[data-lead] h2")?.getBoundingClientRect().top ?? -1));
        expect(lead).toBeGreaterThan(0);
        expect(lead).toBeLessThan(844);
        await shot(page, "briefing-held-390-first");
        await summary.getByRole("button", { name: "Source coverage" }).click();
        await expect(page.getByRole("heading", { level: 2, name: "Source coverage" })).toBeFocused();
      } else await expect(summary).toHaveCount(0);
      const boxes = await page.evaluate(() => {
        const main = document.querySelector("[data-briefing] > div:last-child > div:first-child")?.getBoundingClientRect();
        const rail = document.querySelector("[data-briefing-state]")?.getBoundingClientRect();
        return { mainRight: main?.right ?? 0, mainBottom: main?.bottom ?? 0, railLeft: rail?.left ?? 0, railTop: rail?.top ?? 0 };
      });
      if (size.columns === 2) expect(boxes.railLeft).toBeGreaterThanOrEqual(boxes.mainRight - 1);
      else expect(boxes.railTop).toBeGreaterThanOrEqual(boxes.mainBottom - 1);
      // Tab reaches the decision's one control.
      await page.locator("h1").first().focus();
      let reached = false;
      for (let n = 0; n < 40 && !reached; n += 1) {
        await page.keyboard.press("Tab");
        reached = await page.evaluate(() => (document.activeElement?.textContent ?? "").includes("See the decision"));
      }
      expect(reached).toBe(true);
      await shot(page, `briefing-held-${size.width}`);
    });
  }

  test("on a phone the busy and the quiet day read in order, and the selector stays drawn while a chosen briefing loads", async ({ page }) => {
    const found = await seeded(page);
    const state: State = { brief: busy(found), asked: 0, queue: [decision(QUESTION)] };
    await serve(page, state);
    await page.setViewportSize({ width: 390, height: 844 });
    await openScreen(page, "briefing");
    await expect(page.locator("[data-gap-summary]")).toHaveCount(0);
    await shot(page, "briefing-busy-390");
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);

    state.brief = brief({ quiet: true, revision: "q1" });
    await page.reload();
    await opened(page);
    await expect(page.locator("[data-briefing-quiet]")).toHaveAttribute("data-briefing-quiet", "quiet");
    await shot(page, "briefing-quiet-390");

    // The title and the side's control are drawn while the brief is still being read.
    await page.route(/\/api\/brief(\?.*)?$/, () => undefined);
    await page.reload();
    await expect(heading(page)).toBeVisible();
    await expect(page.getByRole("button", { name: /^Filter by side: / })).toBeVisible();
  });

  test("at 1024px the busy day shows the side panel headed Source coverage, with no Prepared at in it", async ({ page }) => {
    const found = await seeded(page);
    await serve(page, { brief: busy(found), asked: 0, queue: [decision(QUESTION)] });
    await page.setViewportSize({ width: 1024, height: 768 });
    await openScreen(page, "briefing");
    await expect(page.getByRole("heading", { level: 2, name: "Source coverage" })).toBeVisible();
    await expect(page.locator("[data-briefing-state]")).not.toContainText("Prepared at");
    await expect(page.locator('[data-lead]')).toContainText("moved from");
    await shot(page, "briefing-busy-1024");
  });
});
