// The fixes of bug hunt T3, proved in a browser on the hunt's worst-case workspace (the tier 3 seed: files of several kinds, knowledge
// proposed, kept and discarded, teams, an organization with nothing to list, stage items with no name). The tests run in order and
// read what the earlier ones left.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { laidOut } from "./overflow";
import { openScreen } from "./open-screen";

test.describe.configure({ mode: "serial" });

const AUTH = { Authorization: "Bearer e2e-token" };

async function json<T>(page: Page, path: string): Promise<T> {
  return (await (await page.request.get(path, { headers: AUTH })).json()) as T;
}

const toasts = (page: Page) => page.getByRole("region", { name: "Notifications" });

async function teamId(page: Page, name: string): Promise<string> {
  const teams = await json<Array<{ id: string; name: string }>>(page, "api/teams");
  return teams.find((t) => t.name === name)!.id;
}

test("That's wrong, Stop using and Add word pressed twice fast act once and say nothing odd (T3-01, T3-02, T3-03)", async ({ page }) => {
  await openScreen(page, "records/knowledge");
  const posts: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && /\/api\/knowledge\//.test(request.url())) posts.push(new URL(request.url()).pathname.replace(/^.*\/api\//, ""));
  });
  await expect(page.getByRole("button", { name: /^Keep/ })).toHaveCount(0);
  const wrong = page.getByRole("button", { name: /^That's wrong: / }).first();
  await wrong.dblclick();
  await expect(toasts(page).getByText("Stopped using it, and noted that it was wrong.")).toBeVisible();
  await expect(toasts(page).getByRole("button", { name: "Undo" })).toBeVisible();
  await expect(toasts(page).getByText(/didn't work/)).toHaveCount(0);
  expect(posts.filter((p) => p.endsWith("/wrong")).length).toBe(1);
  const stop = page.getByRole("button", { name: /^Stop using: / }).first();
  await stop.dblclick();
  await expect(toasts(page).getByText(/No longer used/)).toBeVisible();
  await expect(toasts(page).getByText(/didn't work|isn't active|LES-/)).toHaveCount(0);
  expect(posts.filter((p) => p.endsWith("/retire")).length).toBe(1);
  // A serial retry starts this test again on the words the first attempt added, so the word differs per attempt.
  const word = test.info().retry ? `Zebra${"x".repeat(test.info().retry)}` : "Zebra";
  await page.getByLabel("A word").fill(word);
  await page.getByRole("button", { name: "Add word" }).dblclick();
  await expect(toasts(page).getByText(`Added ${word} to your words`)).toBeVisible();
  await expect(page.getByText(word, { exact: true })).toHaveCount(1);
});

test("a retired entry and one set aside are listed with Use again, which brings them back (T3-10)", async ({ page }) => {
  await openScreen(page, "records/knowledge");
  await page.locator("summary", { hasText: /^(Not used in a while, and not|Not) in use$/ }).click();
  const retired = page.getByRole("list", { name: "No longer used" });
  await expect(retired.getByRole("button", { name: /^Use again: / }).first()).toBeVisible();
  const aside = page.getByRole("list", { name: "What was set aside" });
  const count = await aside.getByRole("listitem").count();
  expect(count).toBeGreaterThan(0);
  await aside.getByRole("button", { name: /^Use again: / }).first().click();
  await expect(toasts(page).getByText("Using this again.")).toBeVisible();
  await expect(toasts(page).getByRole("button", { name: "Undo" })).toBeVisible();
  await toasts(page).getByRole("button", { name: "Undo" }).click();
  await expect(toasts(page).getByText("Undone.")).toBeVisible();
});

test("a team: weekday clicked twice sends one change, a blank or repeated name is refused, people are put on and taken off (T3-04, T3-05, T3-06, T3-09)", async ({ page }) => {
  const id = await teamId(page, "Delivery drivers");
  await openScreen(page, `record:team:${id}`);
  let edits = 0;
  page.on("request", (request) => {
    if (request.method() === "POST" && request.url().endsWith("/api/records/edit")) edits += 1;
  });
  const monday = page.getByRole("checkbox", { name: "Monday" });
  await monday.dblclick();
  await expect(toasts(page).getByText(/^Changed/)).toBeVisible();
  expect(edits).toBe(1);
  // S-1660: the name changes in place, through Rename; a blank or repeated name is refused there and nothing else moves.
  await page.getByRole("button", { name: "Rename" }).click();
  const rename = page.locator('[data-in-place="open"]');
  const box = rename.getByRole("textbox", { name: "Name", exact: true });
  await expect(box).toBeFocused();
  await box.fill("     ");
  await expect(rename.getByRole("button", { name: "Save" })).toBeDisabled();
  await expect(rename.getByText("Name can't be empty.")).toBeVisible();
  await box.fill("Empty team");
  await rename.getByRole("button", { name: "Save" }).click();
  await expect(rename.getByText(/already a team called Empty team/)).toBeVisible();
  await expect(box).toHaveValue("Empty team");
  await rename.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Delivery drivers" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Rename" })).toBeFocused();
  // People on the team come from a list, and each can be taken off, with Undo.
  const people = page.getByRole("region", { name: "People" });
  const first = people.getByRole("listitem").first();
  const who = (await first.getByRole("link").first().innerText()).trim();
  await people.getByRole("button", { name: `Take ${who} off the team` }).dblclick();
  await expect(toasts(page).getByText(`${who} is off the team.`)).toBeVisible();
  await expect(people.getByRole("link", { name: who })).toHaveCount(0);
  await toasts(page).getByRole("button", { name: "Undo" }).click();
  await expect(people.getByRole("link", { name: who })).toBeVisible();
  await expect(people.getByRole("textbox")).toHaveCount(0);
});

test("People lists the teams, a team opens, and a person's page says their teams (T3-09)", async ({ page }) => {
  await openScreen(page, "records/people");
  // S-0745 and U6: the teams are a table; a name opens the team's page, and Preview opens its detail beside the table.
  const list = page.getByRole("table", { name: "Teams" });
  await expect(list.getByRole("link", { name: "Empty team" })).toBeVisible();
  await list.getByRole("link", { name: "Kitchen and front of house" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Kitchen and front of house" })).toBeVisible();
  const teams = await json<Array<{ name: string; people: string[] }>>(page, "api/teams");
  const member = teams.find((t) => t.name === "Kitchen and front of house")!.people[0];
  await openScreen(page, `record:person:${member}`);
  await expect(page.getByText("Kitchen and front of house").first()).toBeVisible();
});

test("an organization with nothing to list opens its name to change in place (T3-08, S-1660)", async ({ page }) => {
  const orgs = await json<Array<{ id: string; name: string; side: string | null }>>(page, "api/organizations");
  const org = orgs.find((o) => o.name.startsWith("Brightwater"))!;
  await openScreen(page, `records/organization/${org.id}`);
  await page.getByRole("button", { name: "Rename" }).click();
  await expect(page.locator('[data-in-place="open"]').getByRole("textbox", { name: "Name", exact: true })).toHaveValue(org.name);
});

test("a count past what one list holds is refused, and People, the person's page and the menu say the same number (T3-07, T3-11)", async ({ page }) => {
  await openScreen(page, "quality");
  await page.getByText(/Tell .* how many it missed/).first().click();
  await page.getByLabel("Promises on your own list").fill("999999999999");
  await page.getByLabel("Of those, how many the app didn't have").fill("1");
  await expect(page.getByText(/more than one list can hold/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Save" }).first()).toBeDisabled();
  const me = (await json<Array<{ id: string; is_pm: boolean; open_items: number }>>(page, "api/people")).find((p) => p.is_pm)!;
  await openScreen(page, "records/people");
  // S-0745: People is a table; the person the app is for has the "Open items" cell that says the number their page counts.
  const mine = page.getByRole("table", { name: "People" }).getByRole("row").filter({ has: page.locator(`a[href$="#records/person/${me.id}"]`) });
  await expect(mine.getByRole("cell").nth(1)).toHaveText(String(me.open_items));
  await openScreen(page, `record:person:${me.id}`);
  const heading = page.getByRole("heading", { name: "What's waiting for you" });
  await expect(heading).toBeVisible();
  const said = await heading.locator("..").innerText();
  expect(said).toContain(String(me.open_items));
});

test("under a side's filter a file on no side stays listed and says Every side (T3-12)", async ({ page }) => {
  const lines = await json<Array<{ side: string | null }>>(page, "api/today/queue");
  const side = lines.map((l) => l.side).find((s): s is string => !!s)!;
  await openScreen(page, "today");
  await page.evaluate((id) => window.localStorage.setItem("cockpit:side-filter", id), side);
  await openScreen(page, "records/files");
  await expect(page.getByRole("listitem", { name: "notes.txt" }).getByText(/Every side/)).toBeVisible();
  await page.evaluate(() => window.localStorage.removeItem("cockpit:side-filter"));
});

test("an item with no name goes by a plain word on Stages, never its id (T3-13)", async ({ page }) => {
  await openScreen(page, "work/stages");
  await expect(page.getByText(/^REM-\d+$/)).toHaveCount(0);
  await expect(page.getByText("An item with no name").first()).toBeVisible();
});

test("the menu's badge beside To-dos is the rows of its To-dos and Questions for you tabs together, never Asked by you, and the line under the title still says what is yours (S-0539, S-1242, S-1663)", async ({ page }) => {
  await openScreen(page, "work/open");
  const menu = await page.getByRole("navigation").getByRole("link", { name: /^To-dos/ }).first().getAttribute("aria-label");
  const badge = Number(/(\d+) open/.exec(menu ?? "")?.[1]);
  expect(badge).toBeGreaterThan(0);
  const main = page.locator("main");
  // The line under the title: the open count, then what of it is overdue or due today.
  const head = await main.locator("[data-page-header] p").first().innerText();
  // A tab counts the rows it holds under the filters (none here), which is the "N open" the line says; the menu's badge is the two
  // counted tabs. Asked by you waits on others: it has no number and is not in the badge.
  const open = Number(/(\d+) open/.exec(head)?.[1]);
  const todosTab = await main.getByRole("button", { name: /^To-dos/ }).innerText();
  const questionsTab = await main.getByRole("button", { name: /^Questions for you/ }).innerText();
  expect(Number(/\d+/.exec(todosTab)?.[0])).toBe(open);
  expect(open + Number(/\d+/.exec(questionsTab)?.[0] ?? 0)).toBe(badge);
  expect(await main.getByRole("button", { name: /^Asked by you/ }).innerText()).not.toMatch(/\d/);
  // The four tabs stand in one row inside the column at 1024 and 1440, and the page never scrolls sideways.
  for (const width of [1024, 1440]) {
    await page.setViewportSize({ width, height: 768 });
    await laidOut(page);
    const tabs = ["To-dos", "Questions for you", "Asked by you", "Done"].map((n) => main.getByRole("button", { name: new RegExp(`^${n}`) }));
    const boxes = await Promise.all(tabs.map(async (tab) => (await tab.boundingBox())!));
    const column = (await main.boundingBox())!;
    expect(new Set(boxes.map((b) => Math.round(b.y))).size, `tabs on one row at ${width}`).toBe(1);
    expect(Math.max(...boxes.map((b) => b.x + b.width)), `tabs inside the column at ${width}`).toBeLessThanOrEqual(column.x + column.width);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `sideways scroll at ${width}`).toBeLessThanOrEqual(0);
  }
  const parts = [...head.matchAll(/(\d+) (?:overdue|due today)/g)].map((m) => Number(m[1]));
  expect(parts.length, head).toBeGreaterThan(0);
  for (const part of parts) expect(part, head).toBeLessThanOrEqual(open);
});

test("something learned that the person said is wrong is named in What changed, in plain words, with no field name or [object Object] (S-1261)", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "records/knowledge");
  await page.getByRole("button", { name: /^That's wrong: / }).first().click();
  await expect(toasts(page).getByText("Stopped using it, and noted that it was wrong.")).toBeVisible();
  await openScreen(page, "work/changed");
  const row = page.locator("main").getByRole("listitem").filter({ hasText: /^Took out “/ }).first();
  await expect(row).toBeVisible();
  const opener = row.getByRole("button", { name: /^Took out “/ });
  if ((await opener.getAttribute("aria-expanded")) !== "true") await opener.click();
  const detail = page.getByRole("complementary");
  await expect(detail).toContainText("You");
  // The person did it, so the assistant is never named in it (the screen's own heading names the assistant).
  const text = await detail.innerText();
  expect(text).not.toContain("Reginald");
  expect(text + (await page.locator("main").innerText())).not.toMatch(/applies_to|kept_at|kept_by|discarded|\[object Object\]/);
});

for (const size of [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
])
  test(`what is typed as right instead stands where the wrong entry stood, words that give power are read over first, and Undo of That's wrong takes it all back, at ${size.width}px (S-2847)`, async ({ page }) => {
    await page.setViewportSize(size);
    await openScreen(page, "records/knowledge");
    const pressed = page.getByRole("button", { name: /^That's wrong: / }).first();
    const name = (await pressed.getAttribute("aria-label"))!;
    const answered = page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith("/wrong"));
    await pressed.click();
    const { changeset } = (await (await answered).json()) as { changeset: string };
    const box = page.getByRole("textbox", { name: /What's right instead\?/ });
    await expect(box).toBeFocused();
    await expect(page.getByRole("button", { name, exact: true })).toHaveCount(0);
    await page.screenshot({ path: test.info().outputPath("box.png") });
    await box.fill("Always send them a yes the same day.");
    await box.press("Enter");
    const check = page.getByRole("group", { name: "Read this over before it's used" });
    await expect(check).toContainText("You said: Always send them a yes the same day.");
    await expect(check).toContainText("It would apply to: ");
    await page.screenshot({ path: test.info().outputPath("read-over.png") });
    await check.getByRole("button", { name: "Change the words" }).click();
    await box.fill("These are only news.");
    await box.press("Enter");
    const row = page.getByRole("main").getByRole("listitem").filter({ hasText: "These are only news." });
    await expect(row).toContainText("Your own words");
    await expect(box).toHaveCount(0);
    await page.screenshot({ path: test.info().outputPath("said.png") });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    const undone = await page.request.post(`api/changesets/${changeset}/undo`, { headers: { Authorization: "Bearer e2e-token" }, data: {} });
    expect(undone.ok()).toBe(true);
    await openScreen(page, "records/knowledge");
    await expect(page.getByRole("button", { name, exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: /^(That's wrong|Stop using): These are only news/ })).toHaveCount(0);
  });

for (const size of [{ width: 1440, height: 1000 }, { width: 390, height: 844 }]) {
  test(`words are A to Z or newest first, one set aside says its meaning once with Use it, and no heading touches the next, at ${size.width}px (S-2800, S-2750)`, async ({ page }) => {
    await page.setViewportSize(size);
    // Two words of the person's and one that was set aside as it was read, beside what is there.
    const entries = await json<Array<Record<string, unknown> & { kind: string; status: string; learned_at: string }>>(page, "api/knowledge");
    const base = entries.find((e) => e.status === "active")!;
    const word = (id: string, term: string, meaning: string, learned_at: string, status = "active") => ({
      ...base, id, kind: "glossary_entry", term, meaning, text: `${term}: ${meaning}`, status, learned_at, learned_from: "input", activated: status === "active" ? "input" : null, kept_at: null, kept_by: null, used: 0,
      discard_reason: status === "active" ? null : "It may say who is paid, or give leave to do something",
    });
    const words = [word("GLOSS-901", "quarto", "a page size", "2026-10-01T08:00:00Z"), word("GLOSS-902", "Aster", "a paper mill", "2026-10-02T08:00:00Z"), word("GLOSS-903", "Fernhill", "an electric utility", "2026-10-03T08:00:00Z", "discarded")];
    await page.route(/\/api\/knowledge$/, (route) => route.fulfill({ json: [...words, ...entries.filter((e) => e.kind !== "glossary_entry")] }));
    await openScreen(page, "records/knowledge");
    const list = page.getByRole("list", { name: "Words and what they mean" });
    const order = async () => (await list.getByRole("listitem").allInnerTexts()).map((t) => t.trim().split("\n")[0]);
    await expect.poll(order).toEqual(["Aster", "quarto"]);
    await page.getByRole("button", { name: "Show newest first" }).click();
    await page.reload();
    await expect(page.getByRole("button", { name: "Show A to Z" })).toBeVisible();
    await page.getByRole("button", { name: "Show A to Z" }).click();
    await expect.poll(order).toEqual(["Aster", "quarto"]);
    await page.locator("details > summary").last().click();
    const aside = page.getByRole("listitem").filter({ hasText: "an electric utility" });
    expect((await aside.innerText()).split("an electric utility")).toHaveLength(2);
    await expect(aside.getByRole("button", { name: "Use it: Fernhill" })).toBeVisible();
    // A heading has room above it, whether a heading or a list is there.
    const gaps = await page.getByRole("main").evaluate((main) => {
      const boxes = [...main.querySelectorAll("h2, h3, ul")].map((el) => ({ heading: el.tagName !== "UL", at: el.getBoundingClientRect() })).filter((b) => b.at.height > 0);
      return boxes.slice(1).flatMap((b, i) => (b.heading ? [b.at.top - boxes[i].at.bottom] : []));
    });
    expect(Math.min(...gaps)).toBeGreaterThanOrEqual(8);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    await page.screenshot({ path: test.info().outputPath("knowledge.png"), fullPage: true });
    await aside.scrollIntoViewIfNeeded();
    await page.screenshot({ path: test.info().outputPath("aside.png") });
  });
}
