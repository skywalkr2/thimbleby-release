// What the app says is what happened (design 6.12, 6.28, 7.6). An open Today shows a reminder at its time with nobody writing
// anything, and a change to forty mails on a slow channel says how far it is, what it did, and, when it is taken back and the
// service refuses some, how many stayed and why. The server is `tests/e2e_server.py --acts --many-mails 40`
// (`tests/e2e_many_mails.py`): each mail takes the stand-in channel a moment, and three aren't taken back the first time.
import { expect, type Page } from "@playwright/test";
import { serverNow, test } from "./test";
import { openScreen } from "./open-screen";
import { checkAccessibility, collectProblems, widerThanWindow } from "./journey-helpers";

interface Seeded {
  many: { todo: { id: string; text: string }; titles: string[]; refused: number; why: string };
  delivered: { action: string }[];
  undone: { action: string }[];
}

const seeded = async (page: Page): Promise<Seeded> => (await page.request.get("/__e2e/acts")).json();
/** How long before its time the reminder is set, long enough for Today to be open and read by then. */
const AHEAD_MS = 12_000;

test.describe.configure({ mode: "serial" });

test("an open Today shows a reminder when it comes due, with no write to bring it", async ({ page, baseURL }) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  const { todo } = (await seeded(page)).many;
  await openScreen(page);
  // Nobody touches the page: its own cursor stands in the list, and only a person's move there holds new lines back (7.7, S-2520).
  await expect(page.locator("[data-queue-line]").first()).toBeVisible();
  await expect.poll(() => page.evaluate(() => !!document.activeElement?.closest("[data-line-key]"))).toBe(true);
  const line = page.getByRole("group", { name: new RegExp(`${todo.text}.* due now`) });
  const at = new Date((await serverNow(baseURL!)) + AHEAD_MS).toISOString();
  const set = await page.request.post(`/api/reminders/${todo.id}`, { data: { at }, headers: { Authorization: "Bearer e2e-token" } });
  expect(set.ok(), await set.text()).toBe(true);
  const versionThen = async () => (await (await page.request.get("/__e2e/ledger")).text()).length;
  const written = await versionThen();
  const wrote: string[] = [];
  page.on("request", (r) => r.method() !== "GET" && wrote.push(`${r.method()} ${r.url()}`));
  await expect(line).toHaveCount(0);
  await expect(line).toBeVisible({ timeout: AHEAD_MS + 10_000 });
  expect(await serverNow(baseURL!)).toBeGreaterThanOrEqual(Date.parse(at));
  expect(wrote).toEqual([]);
  expect(await versionThen()).toBe(written);
  expect(problems).toEqual([]);
});

test("forty mails archived on a slow channel say how far they are, and taking them back says what stayed and why", async ({ page }) => {
  test.setTimeout(120_000); // forty mails out and back, each a moment on the slow channel
  const problems: string[] = [];
  collectProblems(page, problems);
  const { many } = await seeded(page);
  const n = many.titles.length;
  await openScreen(page, "work/handled");
  await page.getByRole("group", { name: "Which list" }).getByRole("button", { name: /^Read/ }).click();
  const group = page.locator("[data-group='kind:other']");
  const toggle = group.locator("> h2 button");
  await expect(toggle).toBeVisible();
  if ((await toggle.getAttribute("aria-expanded")) === "false") await toggle.click();
  // The mails are on two pages: what is ticked on the first stays chosen on the second.
  const boxes = page.getByRole("checkbox", { name: /^Select Catalogue page/ });
  await expect(boxes).toHaveCount(25);
  for (const box of await boxes.all()) await box.check();
  await page.getByRole("button", { name: "Next page" }).click();
  await expect(boxes).toHaveCount(n - 25);
  for (const box of await boxes.all()) await box.check();
  const bar = page.getByRole("region", { name: "Selected mail" });
  await expect(bar).toContainText(`${n} messages selected`);
  await bar.getByRole("button", { name: "Archive" }).click();
  await page.getByRole("button", { name: `Approve all ${n} changes` }).click();

  // While it runs, it says how far it is, and that is how far it is.
  const progress = page.getByText(new RegExp(`^\\d+ of ${n} done\\. You can leave this page`));
  await expect(progress).toBeVisible();
  await expect(progress).toHaveText(new RegExp(`^[1-9]\\d* of ${n} done`), { timeout: 20_000 });
  const said = Number((await progress.textContent())!.match(/^\d+/)![0]);
  expect((await seeded(page)).delivered.length).toBeGreaterThanOrEqual(said);
  expect(await widerThanWindow(page, "a change to many mails under way")).toEqual([]);
  await checkAccessibility(page);

  const done = page.getByText(`Done for ${n} messages.`).first();
  await expect(done).toBeVisible({ timeout: 40_000 });
  expect((await seeded(page)).delivered.filter((a) => a.action === "archive")).toHaveLength(n);

  // One message shows at a time, so the page has one Undo.
  const undo = page.getByRole("button", { name: "Undo", exact: true });
  await undo.click();
  await expect(page.getByText(new RegExp(`^Taking them back: \\d+ of ${n} so far`)).first()).toBeVisible();
  const partly = page.getByText(new RegExp(`Took back ${n - many.refused}\\. ${many.refused} are still as they were:`)).first();
  await expect(partly).toBeVisible({ timeout: 40_000 });
  await expect(partly).toContainText(many.why);
  await expect(page.getByText(/changed since/)).toHaveCount(0);

  // What stayed can be taken back from the same place, and then it says so.
  await undo.click();
  await expect(page.getByText(`Took back ${many.refused}.`).first()).toBeVisible({ timeout: 20_000 });
  expect((await seeded(page)).undone).toHaveLength(n);
  expect(problems).toEqual([]);
});
