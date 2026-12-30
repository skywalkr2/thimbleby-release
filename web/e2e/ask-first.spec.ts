// Ask first (S-1278, design 6.7), played from the first message to the second: a message from someone nobody knows makes its
// to-do at once with its place left open; the message says who it is, so Today asks only which side they are on; one press adds
// them there with their address and files it, and Undo takes all of that back; the second message from them is filed with no
// question and shows in Handled for you with That's wrong. A stranger answered as the wrong person is taken back whole by That's
// wrong: the colleague is as they were and who it is from is asked again (S-2150). A sender with only a first name is asked about as who it is first. Not now takes a question
// off Today (S-2044). A first day with many unknown senders is one row that opens every question in place (S-2094). The server is a workspace with only Personal; the test adds a job, as setup does.
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { test } from "./test";

const LOADED = { timeout: 20_000 };
// A message is read when the one before it has been, so its to-do is waited for longer than a screen is.
const READ = { timeout: 60_000 };
const AUTH = { Authorization: "Bearer e2e-token" };
const JOB = "Example Imprint";
const NAME = "Wren Aldous";
const mail = (what: string, from = `${NAME} <wren.aldous@quarryfold.example.com>`) => `From: ${from}\nTo: me@example.com\nSubject: ${what}\n\nHello,\nPlease send back the form for ${what}.`;

interface Item {
  id: string;
  text: string;
  project: string | null;
}

let job = "";

test.beforeAll(async ({ request }) => {
  // Setup gives the assistant its first Start, so what is handed in is read at once.
  expect((await request.post("api/runs/first-go", { headers: AUTH })).ok()).toBe(true);
  const made = await request.post("api/setup/business", { headers: AUTH, data: { name: JOB, kind: "job" } });
  if (made.ok()) job = (await made.json()).project;
  else job = ((await (await request.get("api/projects", { headers: AUTH })).json()) as Array<{ id: string; name: string }>).find((p) => p.name === JOB)!.id;
});

/** The to-do a message made, once the assistant has read it. */
async function todo(page: Page, what: string): Promise<Item> {
  let found: Item | undefined;
  await expect
    .poll(async () => {
      const all = ((await (await page.request.get("api/open-items", { headers: AUTH })).json()) as { actions: Item[] }).actions;
      found = all.find((a) => a.text === `Send back the form for ${what}`);
      return found !== undefined;
    }, READ)
    .toBe(true);
  return found!;
}

/** Someone on file by their name: their addresses and the ids of their sides; null when nobody has the name. */
async function reached(page: Page, name: string): Promise<{ addresses: string[]; sides: string[] } | null> {
  const all = (await (await page.request.get("api/people", { headers: AUTH })).json()) as Array<{ name: string; how_to_reach: Record<string, string[]>; sides: string[] }>;
  const them = all.filter((p) => p.name === name);
  expect(them.length).toBeLessThanOrEqual(1);
  return them.length ? { addresses: Object.values(them[0].how_to_reach).flat(), sides: them[0].sides } : null;
}

const handIn = async (page: Page, text: string) => expect((await page.request.post("api/handin", { headers: AUTH, data: { pasted: text, note: "" } })).ok()).toBe(true);
const wider = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
const line = (page: Page) => page.locator('[data-queue-line="whose"]');

for (const width of [1280, 390]) {
  test(`which side someone new is on is one press that Undo takes back whole, and their next message asks nothing, at ${width}px`, async ({ page }) => {
    test.setTimeout(240_000);
    await page.setViewportSize({ width, height: 900 });
    const [first, second] = [`the visit ${width}`, `the parking ${width}`];
    const name = width === 1280 ? NAME : "Tamsin Orrell";
    const address = `${name.toLowerCase().replace(" ", ".")}@quarryfold.example.com`;
    const from = `${name} <${address}>`;
    await handIn(page, mail(first, from));
    // The to-do is there at once, and nothing is guessed.
    expect((await todo(page, first)).project).toBeNull();
    await page.goto("?token=e2e-token");
    await expect(line(page).getByText(`Which side is ${name} on?`)).toBeVisible(LOADED);
    await expect(line(page)).toHaveCount(1);

    // Not now takes it off Today, and Undo brings it back.
    await line(page).getByRole("button", { name: /^More/ }).click();
    await page.getByRole("menuitem", { name: "Not now" }).click();
    await expect(line(page)).toHaveCount(0, LOADED);
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await expect(line(page)).toHaveCount(1, LOADED);

    // One press on a side: nobody is added until then, and there is no name to type.
    expect(await reached(page, name)).toBeNull();
    await line(page).getByRole("button", { name: "Answer", exact: true }).click();
    const choices = page.getByRole("list", { name: "Choose a side" });
    await expect(choices).toBeVisible(LOADED);
    await expect(page.getByRole("button", { name: "It's a business or a service" })).toBeVisible();
    await expect(page.getByRole("button", { name: "It's someone I know" })).toBeVisible();
    expect(await wider(page)).toBeLessThanOrEqual(0);
    // The words, what waits and the answers each have room: no two parts of the question touch, nor do two buttons.
    const room = await page.locator("[data-whose]").evaluate((ask) => {
      const apart = (parts: Element[]) =>
        parts.slice(1).map((part, n) => {
          const [a, b] = [parts[n].getBoundingClientRect(), part.getBoundingClientRect()];
          return Math.round(Math.max(b.top - a.bottom, b.left - a.right));
        });
      return [...apart([...ask.children]), ...apart([...ask.querySelectorAll('ul[aria-label="Choose a side"] button')])];
    });
    expect(Math.min(...room), `the room between the parts: ${room.join(", ")}`).toBeGreaterThanOrEqual(8);
    const seen = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
    expect(seen.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
    await choices.getByRole("button", { name: JOB, exact: true }).click();
    await expect(page.getByText(`Filed 1 thing under ${JOB}`)).toBeVisible(LOADED);
    await expect(line(page)).toHaveCount(0, LOADED);
    expect((await todo(page, first)).project).toBe(job);
    expect(await reached(page, name)).toEqual({ addresses: [address], sides: [job] });

    // Undo takes all of it back: the person, their place and where the to-do went; and the question is there again.
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await expect(line(page).getByText(`Which side is ${name} on?`)).toBeVisible(LOADED);
    expect((await todo(page, first)).project).toBeNull();
    expect(await reached(page, name)).toBeNull();
    // It opens in the first one's place by itself, or with its button.
  const answer = line(page).getByRole("button", { name: "Answer", exact: true });
  await expect(choices.or(answer)).toBeVisible(LOADED);
  if (await answer.isVisible()) await answer.click();
    await choices.getByRole("button", { name: JOB, exact: true }).click();
    await expect(line(page)).toHaveCount(0, LOADED);
    expect((await todo(page, first)).project).toBe(job);

    // The second message: filed, no question, and shown in Handled for you.
    await handIn(page, mail(second, from));
    expect((await todo(page, second)).project).toBe(job);
    await expect(line(page)).toHaveCount(0);
    await page.evaluate(() => {
      window.location.hash = "work/handled";
    });
    await page.getByText(/^Where things were filed: /).click();
    const row = page.locator("[data-filed-row]").filter({ hasText: second });
    await expect(row).toContainText(`Filed under ${JOB}, where ${name} is`);
    await expect(row.getByRole("button", { name: /That's wrong/ })).toBeVisible();
    expect(await wider(page)).toBeLessThanOrEqual(0);
  });
}

test("a sender with only a first name is asked about as who it is, then which side they are on", async ({ page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1280, height: 900 });
  await handIn(page, mail("the rota", "Idris <idris@quarryfold.example.com>"));
  expect((await todo(page, "the rota")).project).toBeNull();
  await page.goto("?token=e2e-token");
  await expect(line(page).getByText("Who is Idris?")).toBeVisible(LOADED);
  await line(page).getByRole("button", { name: "Answer", exact: true }).click();
  const box = page.getByRole("textbox", { name: "Someone new" });
  await expect(box).toHaveValue("Idris", LOADED);
  await box.fill("Idris Venn");
  await page.getByRole("button", { name: "Add them", exact: true }).click();
  // Their side is the next question, in the first one's place.
  await expect(line(page).getByText("Which side is Idris Venn on?")).toBeVisible(LOADED);
  const choices = page.getByRole("list", { name: "Choose a side" });
  // It opens in the first one's place by itself, or with its button.
  const answer = line(page).getByRole("button", { name: "Answer", exact: true });
  await expect(choices.or(answer)).toBeVisible(LOADED);
  if (await answer.isVisible()) await answer.click();
  await choices.getByRole("button", { name: JOB, exact: true }).click();
  await expect(line(page)).toHaveCount(0, LOADED);
  expect((await todo(page, "the rota")).project).toBe(job);
});

test("a stranger answered as the wrong person: That's wrong leaves the colleague as they were and asks who it is from again (S-2150)", async ({ page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1280, height: 900 });
  // An automatic re-run shares the server with the attempt before it.
  const n = test.info().retry ? ` ${"again ".repeat(test.info().retry)}`.trimEnd() : "";
  const at = `tollgate${test.info().retry || ""}.example.com`;
  const stranger = `c.h@${at}`;
  const colleague = `Maren Tolley${test.info().retry ? "s" : ""}`;
  const added = await page.request.post("api/people", { headers: AUTH, data: { full_name: colleague, role: "Editor", how_to_reach: { email: [`maren@${at}`] }, sides: [job] } });
  expect(added.ok()).toBe(true);
  const onFile = async () => {
    const all = (await (await page.request.get("api/people", { headers: AUTH })).json()) as Array<{ name: string; role: string; how_to_reach: unknown; sides: string[] }>;
    const them = all.filter((p) => p.name === colleague);
    expect(them).toHaveLength(1);
    return { role: them[0].role, how_to_reach: them[0].how_to_reach, sides: them[0].sides };
  };
  const before = await onFile();
  expect(before).toEqual({ role: "Editor", how_to_reach: { email: [`maren@${at}`] }, sides: [job] });
  const [own, first, second] = [`the index${n}`, `the proofs${n}`, `the cover${n}`];
  await handIn(page, mail(own, `${colleague} <maren@${at}>`));
  expect((await todo(page, own)).project).toBe(job);

  // The mail gives no name, so whoever else writes from there is offered, and is picked by mistake.
  await handIn(page, mail(first, stranger));
  expect((await todo(page, first)).project).toBeNull();
  await page.goto("?token=e2e-token");
  await expect(line(page).getByText(`Who is ${stranger}?`)).toBeVisible(LOADED);
  await line(page).getByRole("button", { name: "Answer", exact: true }).click();
  const fits = page.getByRole("list", { name: "People it could be" });
  await expect(fits.getByText("Writes from the same company")).toBeVisible(LOADED);
  await fits.getByRole("button", { name: `It's ${colleague}`, exact: true }).click();
  await expect(line(page)).toHaveCount(0, LOADED);
  await handIn(page, mail(second, stranger));
  expect((await todo(page, second)).project).toBe(job);

  await page.evaluate(() => {
    window.location.hash = "work/handled";
  });
  await page.getByText(/^Where things were filed: /).click();
  await page.locator("[data-filed-row]").filter({ hasText: second }).getByRole("button", { name: /That's wrong/ }).click();
  await expect.poll(async () => (await todo(page, second)).project, LOADED).toBeNull();
  expect((await todo(page, first)).project).toBeNull();
  expect((await todo(page, own)).project).toBe(job);
  expect(await onFile()).toEqual(before);

  // The same question is back, and the right answer settles it.
  await page.evaluate(() => {
    window.location.hash = "today";
  });
  await expect(line(page).getByText(`Who is ${stranger}?`)).toBeVisible(LOADED);
  await line(page).getByRole("button", { name: "Answer", exact: true }).click();
  await page.getByRole("textbox", { name: "Someone new" }).fill(`Corwin Hale${test.info().retry ? "s" : ""}`);
  await page.getByRole("button", { name: "Add them", exact: true }).click();
  await expect(line(page).getByText(/^Which side is Corwin Hales? on\?$/)).toBeVisible(LOADED);
  const choices = page.getByRole("list", { name: "Choose a side" });
  // It opens in the first one's place by itself, or with its button.
  const answer = line(page).getByRole("button", { name: "Answer", exact: true });
  await expect(choices.or(answer)).toBeVisible(LOADED);
  if (await answer.isVisible()) await answer.click();
  await choices.getByRole("button", { name: JOB, exact: true }).click();
  await expect(line(page)).toHaveCount(0, LOADED);
  expect(await onFile()).toEqual(before);
});

test("a first day with twenty unknown senders is one row that opens them all, by mouse at 1440px and by keyboard at 390px (S-2094)", async ({ page }, info) => {
  test.setTimeout(600_000);
  const people = ["Pask", "Venn", "Hale", "Tarn"].flatMap((last) => ["Ottoline", "Bram", "Sunniva", "Corin", "Maren"].map((first) => `${first} ${last}`));
  for (const name of people) await handIn(page, mail(`the key for ${name}`, `${name} <${name.toLowerCase().replace(" ", ".")}@quarryfold.example.com>`));
  for (const name of people) await todo(page, `the key for ${name}`);
  const group = page.locator('[data-row-fold="questions"]');
  const says = (n: number) => expect(group).toContainText(`${n} questions about who people are and where they belong`, LOADED);
  const choices = page.getByRole("list", { name: "Choose a side" });
  /** Today's number in the menu, which is the number of lines the server holds, each question being one. */
  const menuCount = page.locator('nav a[href$="#today"]').first();
  const clean = async () => {
    expect(await wider(page)).toBeLessThanOrEqual(0);
    const seen = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
    expect(seen.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
  };

  await test.step("by mouse at 1440px", async () => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("?token=e2e-token");
    await says(20);
    await expect(line(page)).toHaveCount(0);
    const lines = ((await (await page.request.get("api/today/queue", { headers: AUTH })).json()) as Array<{ group: string }>).filter((l) => l.group !== "setup").length;
    expect(lines).toBeGreaterThanOrEqual(20);
    await expect(menuCount).toContainText(String(lines));
    await clean();
    await page.screenshot({ path: info.outputPath("closed-1440.png"), fullPage: true });

    await group.getByRole("button", { name: "Show all", exact: true }).click();
    await expect(line(page)).toHaveCount(20, LOADED);
    for (const name of people) await expect(line(page).getByText(`Which side is ${name} on?`)).toBeVisible();
    await expect(menuCount).toContainText(String(lines));
    await clean();
    await page.screenshot({ path: info.outputPath("open-1440.png"), fullPage: true });

    // Answered in place: the row goes, the number goes down, the rest stay open; Undo brings it back among them.
    const first = line(page).first();
    const asked = (await first.getAttribute("aria-label"))!;
    await first.getByRole("button", { name: "Answer", exact: true }).click();
    await choices.getByRole("button", { name: JOB, exact: true }).click();
    await says(19);
    await expect(line(page)).toHaveCount(19);
    await page.screenshot({ path: info.outputPath("answered-1440.png"), fullPage: true });
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await says(20);
    await expect(line(page).getByText(asked)).toBeVisible(LOADED);

    // Loaded again in the same tab it is still open; closed, it is one row again.
    await page.reload();
    await expect(line(page)).toHaveCount(20, LOADED);
    await group.getByRole("button", { name: "Hide", exact: true }).click();
    await expect(line(page)).toHaveCount(0);
  });

  await test.step("by keyboard at 390px", async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.reload();
    await says(20);
    await expect(line(page)).toHaveCount(0);
    await clean();
    await page.screenshot({ path: info.outputPath("closed-390.png"), fullPage: true });
    // The arrow keys reach the row, Enter opens it, and the next arrow is on the first question.
    await page.locator("[data-row]").first().focus();
    await expect(async () => {
      if (!(await group.evaluate((row) => row === document.activeElement))) await page.keyboard.press("ArrowDown");
      await expect(group).toBeFocused({ timeout: 100 });
    }).toPass(LOADED);
    await page.keyboard.press("Enter");
    await expect(line(page)).toHaveCount(20, LOADED);
    await expect(group).toBeFocused();
    await page.keyboard.press("ArrowDown");
    await expect(line(page).first()).toBeFocused();
    await clean();
    await page.screenshot({ path: info.outputPath("open-390.png"), fullPage: true });
    // Answered by keyboard alone: the cursor goes on to the question now in its place.
    await page.keyboard.press("Enter");
    const side = choices.getByRole("button", { name: JOB, exact: true });
    await expect(side).toBeVisible(LOADED);
    await expect(async () => {
      if (!(await side.evaluate((b) => b === document.activeElement))) await page.keyboard.press("Tab");
      await expect(side).toBeFocused({ timeout: 100 });
    }).toPass(LOADED);
    await page.keyboard.press("Enter");
    await says(19);
    await expect(line(page)).toHaveCount(19);
    await expect(page.locator("[data-queue-line]:focus")).toHaveCount(1, LOADED);
    expect(await wider(page)).toBeLessThanOrEqual(0);
  });
});
