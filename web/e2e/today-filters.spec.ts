// Today keeps to what the person does (design 7.7), in a browser: an open line to ask someone else never takes the cursor from a field the
// person is typing in, whatever arrives; choosing a side or an area with a line open shows that choice's lines, none of the others as
// settled and none as new; and Look over at what came in while away closes the
// line that is open and shows it. The queue is served by the test, and what arrives comes
// with the live stream's next hello, which makes the page ask again; it shares the server of Today's capacity. Pictures only when a capture folder
// is given (SHOT_DIR).
import { expect, type Page } from "@playwright/test";
import { serverNow, test } from "./test";
import { openScreen, PAGE_LOAD } from "./open-screen";
import { pickSide } from "./side-pick";

type Line = Record<string, unknown> & { key: string; question?: string; side?: string };
const base = { untrusted: false, unpriced: 0, actions: [] as string[], questions: [] as string[], outcome: {}, count: 1 };
const JOB = { project: "PRJ-press", kind: "job", name: "Harborview Press", removable: false, filed: 0 };
const PERSONAL = "PRJ-personal";
const decision = (n: number, over: Partial<Line> = {}): Line => ({ ...base, key: `decision:Q-${n}`, group: "decide", kind: "decision", text: `Cover finish ${n}: matte or soft-touch?`, question: `Q-${n}`, ...over });
const escalate: Line = { ...base, key: "escalate:PER-2:Q-8", group: "decide", kind: "escalate", person: "PER-2", person_name: "Robin Sample", text: "Is the index final?", count: 2, waiting_days: 5, questions: ["Q-8"] };

const question = (n: number) => ({ id: `Q-${n}`, title: `Cover finish ${n}: matte or soft-touch?`, text: "", links: [], kind: "decision", status: "open", sent: null, waiting_days: null, chase_due: false, chases: 0, about: null, options: [] });
const own = (lines: Line[]) => [{ person: "PER-1", name: "Pat Example", is_pm: true, questions: lines.filter((l) => l.question).map((l) => question(Number(l.question!.slice(2)))), actions: [], message: "", to_send: 0 }];

async function serve(page: Page, lines: Line[]) {
  const state = { lines, asked: 0 };
  await page.route("**/api/setup/business", (route) => route.fulfill({ json: { business: true, name: "Pat Example", personal: PERSONAL, sides: [JOB], chosen: null } }));
  await page.route("**/api/today/queue**", (route) => {
    state.asked += 1;
    const side = new URL(route.request().url()).searchParams.get("side");
    return route.fulfill({ json: state.lines.filter((l) => !side || !l.side || l.side === side) });
  });
  await page.route("**/api/events", (route) => route.fulfill({ status: 200, contentType: "text/event-stream", body: "event: hello\ndata: {}\n\n" }));
  await page.route("**/api/followups", (route) => route.fulfill({ json: own(state.lines) }));
  return {
    /** New lines are there, and the page has asked for them (twice, so the first answer has been drawn). */
    async arrive(added: Line[]) {
      state.lines = [...added, ...state.lines];
      const asked = state.asked;
      await expect.poll(() => state.asked, { message: "the queue was asked for again", ...PAGE_LOAD }).toBeGreaterThan(asked + 1);
    },
  };
}

const drawn = (page: Page) => page.locator("[data-queue-list=needs] [data-line-key]").evaluateAll((rows) => rows.map((row) => row.getAttribute("data-line-key")));
const keys = (lines: Line[]) => lines.map((l) => l.key);
const noneSettledOrNew = async (page: Page) => {
  await expect(page.getByText(/settled elsewhere/i)).toHaveCount(0);
  await expect(page.locator("[data-new-lines]")).toHaveCount(0);
};
const shot = async (page: Page, name: string) => {
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/${process.env.SHOT_TAG ?? "after"}-${name}.png` });
};
const openLine = async (page: Page, line: Line) => {
  const row = page.locator(`[data-line-key="${line.key}"]`);
  await row.getByRole("button", { name: "Answer" }).click();
  await expect(row.locator("[data-inset]")).toBeVisible();
};

test("an open line to ask someone else never takes the cursor from the goals being typed, and Pick who takes it once", async ({ page, baseURL }) => {
  const day = new Date(await serverNow(baseURL!)).toISOString().slice(0, 10);
  const goals = { first: day, last: day, confirmed: false, goals: [], proposed: [], proposed_sides: [], fewest: 1, most: 5, offer: "none", offer_estimate_usd: null, can_offer: false, editable: true };
  await page.route(/\/api\/brief(\?.*)?$/, (route) => route.fulfill({ json: { form: "monday", day, forms: ["monday", "morning"], quiet: false, afternoon_from_hour: 12, on_today: 0, revision: "r1", prepared_at: `${day}T08:00:00Z`, coverage: { state: "ready", sources: [], gaps: [], checked_by: null, unprocessed: 0, new_unprocessed: 0 }, sections: [], goals, message: null } }));
  const queue = await serve(page, [escalate]);
  await page.setViewportSize({ width: 1720, height: 960 });
  await openScreen(page, "today");
  // The person asks for the list of people: it has the cursor, and once they have gone on to their goals it is left there.
  const row = page.locator(`[data-line-key="${escalate.key}"]`);
  const people = row.locator("[data-inset]").getByRole("combobox", { name: "Ask instead" });
  await row.getByRole("button", { name: "Pick who" }).click(PAGE_LOAD);
  await expect(people).toBeFocused();
  const card = page.locator("[data-brief=monday]");
  await card.getByRole("button", { name: "Set goals" }).click();
  const goal = card.getByRole("textbox", { name: "Goal 1" });
  await expect(goal).toBeFocused();
  await page.keyboard.type("Ship the ");
  await queue.arrive([decision(1)]);
  await page.keyboard.type("proof");
  await shot(page, "typing-beside-1720");
  await expect(goal).toHaveValue("Ship the proof");
  await expect(goal).toBeFocused();
  await expect(people).toHaveAttribute("aria-expanded", "false");
  // Asked for again, it has the cursor again, and once they have gone back to their goals it is left there.
  await row.getByRole("button", { name: "Close", exact: true }).click();
  await expect(people).toHaveCount(0);
  await row.getByRole("button", { name: "Pick who" }).click();
  await expect(people).toBeFocused();
  await goal.click();
  await queue.arrive([decision(2)]);
  await expect(goal).toBeFocused();
});

test("with a line open at 1366, choosing an area and going back to all of them never calls open work settled or new", async ({ page }) => {
  const health = decision(1, { area: "PRJ-10", area_name: "Health" });
  const lines = [health, decision(2, { area: "PRJ-11", area_name: "Garden" }), decision(3)];
  await serve(page, lines);
  await page.setViewportSize({ width: 1366, height: 900 });
  await openScreen(page, "today");
  await expect.poll(() => drawn(page)).toEqual(keys(lines));
  await openLine(page, health);
  const areas = page.getByRole("radiogroup", { name: "Which area" });
  await areas.getByText("Health", { exact: true }).click();
  await expect.poll(() => drawn(page)).toEqual([health.key]);
  await shot(page, "area-open-line-1366");
  await noneSettledOrNew(page);
  await areas.getByText("All areas", { exact: true }).click();
  await expect.poll(() => drawn(page)).toEqual(keys(lines));
  await noneSettledOrNew(page);
});

test("with a line open at 1366 and something new waiting, going from one side to All shows every line, none as new", async ({ page }) => {
  const mine = [decision(1, { side: JOB.project }), decision(2, { side: JOB.project })];
  const theirs = [decision(3, { side: PERSONAL }), decision(4, { side: PERSONAL })];
  const queue = await serve(page, [...mine, ...theirs]);
  await page.setViewportSize({ width: 1366, height: 900 });
  await openScreen(page, "today");
  await pickSide(page, JOB.name);
  await expect.poll(() => drawn(page)).toEqual(keys(mine));
  await openLine(page, mine[0]);
  const late = decision(9, { side: JOB.project });
  await queue.arrive([late]);
  await expect(page.locator("[data-new-lines]")).toBeAttached();
  expect(await drawn(page)).toEqual(keys(mine));
  await pickSide(page, "All");
  await expect.poll(() => drawn(page)).toEqual(keys([late, ...mine, ...theirs]));
  await shot(page, "side-to-all-1366");
  await noneSettledOrNew(page);
  // And to the other choice, with the line still open.
  await pickSide(page, "Personal");
  await expect.poll(() => drawn(page)).toEqual(keys(theirs));
  await noneSettledOrNew(page);
});

test("Look over closes the line open at 1366, so what came in is on screen with the cursor on its note", async ({ page, baseURL }) => {
  const now = await serverNow(baseURL!);
  const at = (hours: number) => new Date(now - hours * 3_600_000).toISOString();
  const away: Line = { ...base, key: "away", group: "decide", kind: "away", count: 1, at: at(10), since: at(1) };
  const mail = { snapshot: "SNP-1", source: "SRC-mail", title: "Parcel to collect", received: at(5), version: 1, sides: [], also_in: [] };
  await page.route("**/api/today/arrived*", (route) => route.fulfill({ json: { items: [mail], total: 1, mailboxes: [{ source: "SRC-mail", count: 1 }], left_out: 0, set_aside: 0 } }));
  await serve(page, [away, decision(1)]);
  await page.setViewportSize({ width: 1366, height: 900 });
  await openScreen(page, "today");
  await openLine(page, decision(1));
  await page.getByRole("button", { name: "Look over" }).click();
  const note = page.locator("[data-came-in-window]");
  await expect(note).toBeVisible();
  await expect(note).toBeFocused();
  await expect(page.locator("[data-inset]")).toHaveCount(0);
  await expect(page.getByText("Parcel to collect")).toBeVisible();
  await shot(page, "look-over-1366");
});
