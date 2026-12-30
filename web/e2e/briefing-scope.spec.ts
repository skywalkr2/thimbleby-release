// The briefing's side scope, end to end in a browser (S-0932, design 6.32 and 7.7): with the job picked, nothing of the other side
// shows in Today's briefing card or on the briefing page (its changed meeting, the consequence that names its entry, a clash of
// the job's meeting with its entry, its waiting calendar, a waiting source that serves no side); with All picked, all of it does; and an Everything answer that arrives after
// the job was picked is never drawn under the job. The server (`--brief-scope`) holds a job beside Personal, three watched sources
// (the job's mail, a calendar for Personal, a spare one for no side) and a meeting moved overnight on each side, the job's now
// overlapping a Personal entry; /__e2e/brief-scope says what they are called. Pictures only when a capture folder is given (SHOT_DIR).
import { expect, type Page, type Route } from "@playwright/test";
import { test } from "./test";
import { openScreen, PAGE_LOAD } from "./open-screen";
import { expectPicked, pickSide } from "./side-pick";
import { openFullBriefing } from "./journey-helpers";

interface Seeded {
  enabled: boolean;
  sides: { personal: { id: string; name: string }; job: { id: string; name: string } };
  meetings: { job: string; personal: string; dentist: string };
  sources: Record<string, string>;
  events: { job: string; personal: string };
}

/** What the briefing says of a clash: a count of them, or two meetings that overlap. */
const CLASH = /\bclash(es)? today|overlap/i;

let seeded: Seeded;
let sources: { mail: string; calendar: string; spare: string };

test.beforeEach(async ({ page }) => {
  seeded = await (await page.request.get("/__e2e/brief-scope")).json();
  expect(seeded.enabled).toBe(true);
  const [mail, calendar, spare] = Object.keys(seeded.sources);
  sources = { mail, calendar, spare };
});

const card = (page: Page) => page.locator("[data-brief]");
const label = (id: string) => seeded.sources[id];
/** What is on the page that is not the briefing's own header or the side filter. */
const body = (page: Page) => page.locator("[data-briefing]");
const rail = (page: Page) => page.locator("[data-briefing-state]");

/** A picture of the page when a capture folder is given. */
const shot = async (page: Page, name: string) => {
  if (!process.env.SHOT_DIR) return;
  await page.screenshot({ path: `${process.env.SHOT_DIR}/${process.env.SHOT_TAG ?? "after"}-briefing-scope-${name}.png`, fullPage: true });
};

/** On a phone the morning card is folded to its title (and folds again when the side changes); a person unfolds it to read it. */
async function unfold(page: Page) {
  await expect(card(page).getByRole("heading", { level: 2, name: /^(Morning|Afternoon) brief$/ })).toBeVisible(PAGE_LOAD);
  const toggle = card(page).getByRole("button", { name: /^(Morning|Afternoon) brief$/ });
  if ((await toggle.count()) > 0 && (await toggle.getAttribute("aria-expanded")) === "false") await toggle.click();
}
async function openCard(page: Page) {
  await openScreen(page, "today");
  await unfold(page);
  await expect(card(page).locator("[data-brief-sentence]")).toBeVisible(PAGE_LOAD);
}
async function readTheBriefing(page: Page) {
  await openFullBriefing(page);
  await expect(page.getByRole("heading", { level: 1, name: "Daily briefing" })).toBeVisible(PAGE_LOAD);
  await expect(body(page)).toBeVisible(PAGE_LOAD);
}

test.describe("the briefing under a side", () => {
  test("with the job picked, Today's card and the briefing page hold nothing of the other side", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openCard(page);
    await pickSide(page, seeded.sides.job.name);
    await expectPicked(page, seeded.sides.job.name);
    const sentence = card(page).locator("[data-brief-sentence]");
    await expect(sentence).toBeVisible(PAGE_LOAD);
    await expect(card(page)).toHaveAttribute("data-brief", "morning");
    // The card, its one sentence included, names none of the other side's entries or the sources that do not serve the job.
    for (const text of [seeded.meetings.personal, seeded.meetings.dentist, label(sources.calendar), label(sources.spare)]) {
      await expect(card(page), `the card hides "${text}"`).not.toContainText(text);
    }
    // The job's meeting overlaps only a Personal entry, so under the job there is no clash: not counted, not named.
    await expect(card(page), "the card counts no clash with another side's entry").not.toContainText(CLASH);
    await readTheBriefing(page);
    await expectPicked(page, seeded.sides.job.name);
    // The job's own moved meeting shows, with the briefing built from the job's scope alone.
    await expect(body(page).getByText(seeded.meetings.job).first()).toBeVisible(PAGE_LOAD);
    for (const text of [seeded.meetings.personal, seeded.meetings.dentist, label(sources.calendar), label(sources.spare)]) {
      await expect(page.locator("main"), `the page hides "${text}"`).not.toContainText(text);
    }
    await expect(page.locator("[data-consequence]")).toHaveCount(0);
    await expect(page.locator("main"), "the page counts no clash with another side's entry").not.toContainText(CLASH);
    // The panel holds only the job's mail: no Personal calendar, no spare source.
    await expect(rail(page).locator("[data-source]")).toHaveCount(1);
    await expect(rail(page).locator(`[data-source="${sources.mail}"]`)).toContainText(label(sources.mail));
    await expect(page.locator("[data-gap-summary]")).toHaveCount(0);
    await expect(rail(page).locator("[data-gap]")).toHaveCount(0);
    await shot(page, "job-1440");
  });

  test("with the job picked, a phone shows no gap note for a source of another side", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await openCard(page);
    await pickSide(page, seeded.sides.job.name);
    await expectPicked(page, seeded.sides.job.name);
    await unfold(page);
    await expect(card(page).locator("[data-brief-sentence]")).toBeVisible(PAGE_LOAD);
    await expect(card(page).locator("[data-brief-gap]")).toHaveCount(0);
    await expect(card(page)).not.toContainText(label(sources.calendar));
    await readTheBriefing(page);
    await expect(body(page).getByText(seeded.meetings.job).first()).toBeVisible(PAGE_LOAD);
    await expect(page.locator("[data-gap-summary]")).toHaveCount(0);
    for (const text of [label(sources.calendar), label(sources.spare)]) {
      await expect(page.locator("main"), `the phone page hides "${text}"`).not.toContainText(text);
    }
    await shot(page, "job-390");
  });

  test("with All picked the whole picture shows: both moved meetings, the consequence naming the dentist, both waiting sources", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openCard(page);
    await pickSide(page, "All");
    await expectPicked(page, "All");
    await readTheBriefing(page);
    await expectPicked(page, "All");
    await expect(body(page).getByText(seeded.meetings.job).first()).toBeVisible(PAGE_LOAD);
    await expect(body(page).getByText(seeded.meetings.personal).first()).toBeVisible(PAGE_LOAD);
    await expect(page.locator("[data-consequence]").filter({ hasText: seeded.meetings.dentist }).first()).toBeVisible(PAGE_LOAD);
    // Under All the overlap with the Personal entry is a clash today.
    await expect(body(page).getByText(/\b1 clash today\b/)).toBeVisible(PAGE_LOAD);
    for (const id of Object.values(sources)) {
      await expect(rail(page).locator(`[data-source="${id}"]`), `coverage lists ${label(id)}`).toContainText(label(id));
    }
    for (const id of [sources.calendar, sources.spare]) await expect(rail(page).locator(`[data-source="${id}"]`)).toHaveAttribute("data-status", "waiting");
    await shot(page, "all-1440");
  });

  test("with All picked, a phone says the two waiting sources in its gap note, and Today's card counts them", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await openCard(page);
    await pickSide(page, "All");
    await expectPicked(page, "All");
    // The card counts them under its title; the page it opens names them.
    await expect(card(page).locator("[data-brief-gap]")).toHaveText("Not up to date: 2 of 3 sources");
    await readTheBriefing(page);
    const note = page.locator("[data-gap-summary]");
    await expect(note).toBeVisible(PAGE_LOAD);
    await expect(note).toContainText(label(sources.calendar));
    await expect(note).toContainText(label(sources.spare));
    await shot(page, "all-390");
  });

  test("picking the job in the briefing's own selector shows the job's brief and the Everything content goes", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openScreen(page, "briefing");
    await pickSide(page, "All");
    await expect(body(page).getByText(seeded.meetings.personal).first()).toBeVisible(PAGE_LOAD);
    await expect(rail(page).locator("[data-source]")).toHaveCount(3);
    await pickSide(page, seeded.sides.job.name);
    await expectPicked(page, seeded.sides.job.name);
    await expect(rail(page).locator("[data-source]")).toHaveCount(1, PAGE_LOAD);
    await expect(body(page).getByText(seeded.meetings.job).first()).toBeVisible(PAGE_LOAD);
    for (const text of [seeded.meetings.personal, seeded.meetings.dentist, label(sources.calendar), label(sources.spare)]) {
      await expect(page.locator("main"), `the page hides "${text}"`).not.toContainText(text);
    }
    await expect(page.locator("[data-consequence]")).toHaveCount(0);
    await expect(page.locator("main"), "All's clash with the Personal entry goes with it").not.toContainText(CLASH);
  });
});

test.describe("a late Everything answer", () => {
  test("is never drawn under the job, whenever it arrives", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    // The request for Everything (no side in it) is held until the job has been picked and its own answer has been drawn.
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => (release = resolve));
    let held: Route | null = null;
    const heldAsked = new Promise<void>((resolve) => {
      void page.route(/\/api\/brief(\?(?!.*\bside=).*)?$/, async (route) => {
        held = route;
        resolve();
        await gate;
        await route.continue();
      });
    });
    await page.goto("?token=e2e-token#briefing");
    await heldAsked;
    expect(held).not.toBeNull();
    await pickSide(page, seeded.sides.job.name);
    await expectPicked(page, seeded.sides.job.name);
    // The job's own brief is drawn while the Everything answer is still on its way.
    await expect(body(page).getByText(seeded.meetings.job).first()).toBeVisible(PAGE_LOAD);
    const nothingFromEverything = async () => {
      for (const text of [seeded.meetings.personal, seeded.meetings.dentist, label(sources.calendar), label(sources.spare)]) {
        await expect(page.locator("main"), `nothing of Everything: "${text}"`).not.toContainText(text);
      }
      await expect(rail(page).locator("[data-source]")).toHaveCount(1);
      await expect(page.locator("main"), "nothing of Everything: its clash").not.toContainText(CLASH);
    };
    await nothingFromEverything();
    // Now the held answer arrives, after the job's own: it is not drawn under the job.
    const answered = page.waitForResponse((r) => /\/api\/brief(\?(?!.*\bside=).*)?$/.test(r.url()) && r.status() === 200);
    release();
    await answered;
    await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
    await nothingFromEverything();
    await expect(body(page).getByText(seeded.meetings.job).first()).toBeVisible();
    await expect(page.locator("[data-update]")).toHaveCount(0);
    await shot(page, "late-everything-under-job");
  });
});
