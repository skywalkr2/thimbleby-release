// Every list that grows with use comes in pages (design 7.5, S-2993). Each list is given sixty rows and walked two pages on and two pages
// back at three widths: every row is on one page, the page is never wider than the window, and the foot says the page. The way back from a
// row, a reload and a search are then tried as a person does them. The lists are answered here, so the walk is of the screens and not of
// the demo's data; it runs on the layout project's server. SHOT_DIR keeps a picture of each list.
import { expect, type Page } from "@playwright/test";
import { momentAt } from "./clock";
import { openScreen, PAGE_LOAD, screenReady } from "./open-screen";
import { overflow, tooWide } from "./overflow";
import { test } from "./test";

const ROWS = 60;
const PAGE = 25;
const two = (n: number) => String(n).padStart(2, "0");
const NAMES = Array.from({ length: ROWS }, (_, i) => `Made-up row ${two(i + 1)}`);
const many = <T,>(make: (name: string, at: number) => T): T[] => NAMES.map(make);
/** A moment so many minutes before the run's own. */
const before = (minutes: number) => new Date(Date.parse(momentAt) - minutes * 60_000).toISOString();
const DAY = 24 * 60;
const onDay = (days: number) => before(-days * DAY).slice(0, 10);

const action = (text: string, at: number) => ({
  id: `ACT-${at}`, version: 1, text, state: "open", owners: [{ person: "P-1", name: "Quinn Sample" }], due: onDay(at < 30 ? -40 + at : at - 20), project: null, project_name: null, parent_name: null, notes: null,
  since: onDay(-50), on_hold: null, blocker: null, duplicate: null, origin: null, untouched_days: null, owner_question: null, to_send: false, needs_you: true,
});
const finished = (text: string, at: number) => ({
  id: `ACT-${at}`, version: 1, text, closed_at: before(at * 400), day: before(at * 400).slice(0, 10), closed_by: "you", done_by: [], reported_by: null, reason: null, source_kind: null, notice: null, source_by: null, source_day: null,
  origin: null, project: null, project_name: null, side_name: null, side: null, views: [],
});
const followup = (name: string, at: number) => ({
  person: `P-${at}`, name, is_pm: false, actions: [], message: `Hello, could you send ${name}?`, to_send: 1,
  questions: [{ id: `Q-${at}`, title: "Is the index final?", text: "", links: [], kind: "question", status: "open", sent: null, waiting_days: null, chase_due: false, chases: 0, about: null, options: [] }],
});
const person = (name: string, at: number) => ({ id: `P-${at}`, version: 1, name, role: null, aliases: [], is_pm: false, track_only: false, open_items: 0, waiting_on_them: 0, status: "active", how_to_reach: {} });
const project = (name: string, at: number) => ({
  id: `PRJ-${at}`, version: 1, name, group: null, no_end: false, side: false, status: null, phase: null, target: null, owner: null, owner_name: null, summary: null, language: "en-US", language_own: false, role: "run", completed: false,
  spent_usd: 0, open_actions: 0, open_questions: 0, overdue_actions: 0, status_disagrees: false, target_passed: false,
});
const file = (name: string, at: number) => ({
  id: `FILE-${at}`, version: 1, name: `${name}.txt`, media_type: "text/plain", size: 2048, file_kind: "attachment", kind_label: "Attachment", project: null, meta: {}, origin: "upload", replaces: null, added_at: before(at), data_level: "internal",
});
const note = (text: string, at: number) => ({ id: `NOTE-${at}`, text, project: null, project_name: null, side_name: null, created_at: before(at), trust: "trusted" });
const learned = (text: string, at: number) => ({
  id: `LES-${at}`, kind: "lesson", version: 1, text, status: "active", learned_from: "person", quotes_you: true, trust: "trusted", learned_at: before(at), id_patterns: [], used: 0, given: 0, messages: 0, handling: false,
  applies_to: { scope: "workspace", task_kinds: [], records: [], filter: {}, projects: [], people: [], except: [] },
});
const change = (title: string, at: number) => ({
  id: `REQ-${at}`, version: 1, dismissed: false, stage_task: false, first_go: false, refused: false, state: "done", waiting: null, created_at: before(at * 90), note: null, source: null, source_title: title, changeset: null,
});
const since = (title: string, at: number) => ({
  ref: `changeset:CS-${at}:0`, act: "closed", title, when: before(at * 20), because: "said", seen: false, undo: "changeset", quote: "it went out this morning", said_by: null, said_by_name: "Robin Sample", by_you: false,
  record: { kind: "action", id: `ACT-${at}` }, changeset: `CS-${at}`, op: 0,
});
const work = (title: string, at: number) => ({ id: `REQ-${at}`, changeset: `CS-${at}`, title, sentence: "Added one to-do.", source: "Inbox", source_id: "m", side: null, at: before(at * 90), done_at: before(at * 90), steps: 1, came: "in", standing: "done" });
const byDay = <T extends { at: string }>(rows: T[]) => {
  const days = [...new Set(rows.map((r) => r.at.slice(0, 10)))];
  return days.map((day) => ({ day, items: rows.filter((r) => r.at.startsWith(day)) })).map((d) => ({ ...d, count: d.items.length }));
};
const mail = (tab: string) => (title: string, at: number) => ({
  id: `SNAP-${tab}-${at}`, item: "mail", rule: null, change: null, version: 1, tab, kind: "other", title, sender: `Shop ${at} <hello@shop-${at}.example>`, sender_name: `Shop ${at}`, sender_group: `shop-${at}.example`, source: "Inbox", received: before(at * 30),
  reason: null, link: null, saved: `SRC-${at}`, address: "", domain: null, section: "other", request: null, older_version: false,
});
const counts = { work: ROWS, set_aside: ROWS, read: ROWS };

async function serve(page: Page): Promise<void> {
  const answer = (path: RegExp, json: unknown) => page.route(path, (route) => (route.request().method() === "GET" ? route.fulfill({ json }) : route.fallback()));
  await answer(/\/api\/open-items$/, { actions: many(action), questions: [], stale_days: 21 });
  await answer(/\/api\/open-items\/done$/, { actions: many(finished), days: 30 });
  await answer(/\/api\/followups$/, many(followup));
  await answer(/\/api\/people$/, many(person));
  await answer(/\/api\/projects$/, many(project));
  await answer(/\/api\/files$/, many(file));
  await answer(/\/api\/notes$/, many(note));
  await answer(/\/api\/changes$/, many(change));
  await answer(/\/api\/knowledge$/, many(learned));
  await answer(/\/api\/knowledge\/rules$/, []);
  await answer(/\/api\/since-yesterday(\?.*)?$/, { as_of: momentAt, since: before(3 * DAY), unseen: ROWS, entries: many(since) });
  await answer(/\/api\/handled\/work\?/, { query: "", kept_days: 30, counts, days: byDay(many(work)), unread: [] });
  // The server sends the first rows of each group that were asked for, and how many the group holds.
  await page.route(/\/api\/handled\?/, (route) => {
    const q = new URL(route.request().url()).searchParams;
    const tab = q.get("tab") === "read" ? "read" : "set_aside";
    const items = many(mail(tab)).slice(0, Number(q.get("rows") ?? ROWS));
    return route.fulfill({ json: { tab, group: "kind", query: "", item: null, kept_days: 30, more_groups: 0, counts, kinds: [{ item: "mail", count: ROWS }], groups: [{ key: "kind:other", label: null, count: ROWS, items }] } });
  });
}

/** The lists, how each is opened, and what is pressed to come to it. */
const LISTS: Array<{ name: string; hash: string; press?: RegExp; unfold?: string }> = [
  { name: "To-dos", hash: "work/open" },
  { name: "Done", hash: "work/open", press: /^Done/ },
  { name: "Follow-ups", hash: "work/followups" },
  { name: "What the assistant did", hash: "work/handled" },
  { name: "Set aside", hash: "work/handled", press: /^Set aside/, unfold: "[data-group] > h2 button[aria-expanded=false]" },
  { name: "Read", hash: "work/handled", press: /^Read \d/, unfold: "[data-group] > h2 button[aria-expanded=false]" },
  { name: "Since yesterday", hash: "work/since" },
  { name: "Changes", hash: "work/changed" },
  { name: "People", hash: "records/people" },
  { name: "Projects", hash: "records/projects" },
  { name: "Files", hash: "records/files" },
  { name: "Notes", hash: "records/notes" },
  { name: "What was learned", hash: "records/knowledge" },
];

const foot = (page: Page) => page.locator("main [data-pager]").first();
const next = (page: Page) => foot(page).getByRole("button", { name: "Next page" });
const previous = (page: Page) => foot(page).getByRole("button", { name: "Previous page" });
/** The made-up rows on the page shown, each once, in order. */
const shown = (page: Page) =>
  page.locator("main [data-paged]").first().evaluate((list) => {
    const found: string[] = (list as HTMLElement).innerText.match(/Made-up row \d\d/g) ?? [];
    return found.filter((name, i) => found.indexOf(name) === i);
  });
const shot = async (page: Page, name: string) => {
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/${name.toLowerCase().replace(/\W+/g, "-")}.png` });
};
/** The top of the list is in the window, under whatever stands at its top, with the cursor in it. */
const atTheTop = (page: Page) =>
  page.evaluate(() => {
    const list = document.querySelector<HTMLElement>("main [data-paged]")!;
    const at = document.activeElement as HTMLElement;
    const row = at.getBoundingClientRect();
    return { inside: list.contains(at), seen: row.top >= 0 && row.top < window.innerHeight };
  });

async function openList(page: Page, list: (typeof LISTS)[number]): Promise<void> {
  await openScreen(page, list.hash);
  if (list.press) await page.locator("main").getByRole("button", { name: list.press }).first().click();
  await expect(page.locator("main [data-paged], main [data-group]").first()).toBeVisible(PAGE_LOAD);
  if (list.unfold && (await page.locator(list.unfold).count())) await page.locator(list.unfold).first().click();
  await expect(foot(page)).toBeVisible(PAGE_LOAD);
}

for (const width of [1440, 1024, 390]) {
  test(`every long list is walked two pages on and two pages back at ${width} wide, with each row on one page and nothing wider than the window`, async ({ page }) => {
    test.setTimeout(240_000);
    await serve(page);
    await page.setViewportSize({ width, height: 900 });
    for (const list of LISTS) {
      await test.step(list.name, async () => {
        await openList(page, list);
        const seen: string[][] = [];
        for (const [at, rows] of [[1, PAGE], [2, PAGE], [3, ROWS - 2 * PAGE]]) {
          await expect(foot(page)).toContainText(`Page ${at} of 3`);
          await expect.poll(async () => (await shown(page)).length, { message: `${list.name}, page ${at}` }).toBe(rows);
          seen.push(await shown(page));
          if (at > 1) expect(await atTheTop(page), `${list.name}, page ${at}: the list starts at its top with the cursor in it`).toEqual({ inside: true, seen: true });
          const found = await overflow(page);
          expect(tooWide(found), `${list.name}, page ${at} at ${width}: ${JSON.stringify(found)}`).toBe(false);
          if (at === 2) await shot(page, `${list.name}-${width}`);
          if (at === 1) await expect(previous(page)).toBeDisabled();
          if (at < 3) await next(page).click();
        }
        expect(seen.flat().sort(), `${list.name}: every row once`).toEqual(NAMES);
        await expect(next(page)).toBeDisabled();
        await foot(page).evaluate((el) => el.scrollIntoView({ block: "center" }));
        await shot(page, `${list.name}-foot-${width}`);
        for (const at of [2, 1]) {
          await previous(page).click();
          await expect(foot(page)).toContainText(`Page ${at} of 3`);
          await expect.poll(() => shown(page), { message: `${list.name}, back to page ${at}` }).toEqual(seen[at - 1]);
        }
      });
    }
  });
}

test("the keyboard turns a page, lands on its first row and goes on through the rows", async ({ page }) => {
  await serve(page);
  await openList(page, LISTS[0]);
  await next(page).focus();
  await page.keyboard.press("Enter");
  await expect(foot(page)).toContainText("Page 2 of 3");
  const rows = page.locator("main [data-paged] [data-row]");
  await expect(rows.first()).toBeFocused();
  await expect(rows.first()).toContainText("Made-up row 26");
  await page.keyboard.press("ArrowDown");
  await expect(rows.nth(1)).toBeFocused();
  await expect(rows.nth(1)).toContainText("Made-up row 27");
});

test("the way back from a row, and a reload, open the page that was left with the cursor on the row; a search starts at the first page", async ({ page }) => {
  await serve(page);
  await openList(page, { name: "Notes", hash: "records/notes" });
  await next(page).click();
  const row = page.getByRole("link", { name: "Made-up row 33" });
  await row.click();
  await expect(page).toHaveURL(/#records\/note\/NOTE-32/);
  await page.goBack();
  await screenReady(page);
  await expect(foot(page)).toContainText("Page 2 of 3");
  await expect(row).toBeInViewport();
  await expect(row).toBeFocused();
  await page.reload();
  await screenReady(page);
  await expect(foot(page)).toContainText("Page 2 of 3");
  await expect(row).toBeVisible();

  await openList(page, { name: "People", hash: "records/people" });
  await next(page).click();
  await expect(foot(page)).toContainText("Page 2 of 3");
  await page.locator("main").getByRole("searchbox").first().fill("row 33");
  // One person holds these words: one page, with no foot, and the row on it.
  await expect(page.locator("main [data-pager]")).toHaveCount(0);
  await expect.poll(() => shown(page)).toEqual(["Made-up row 33"]);
});
