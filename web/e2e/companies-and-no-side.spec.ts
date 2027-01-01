// The companies the person deals with, and work on no side (design 5.1, 7.14; S-3210, S-3214, S-3271). A company they wrote to stands in
// their list of organizations with its address, what is open and when they last wrote; its page holds the same with whoever works
// there; taking it off the list stays so until Undo; and two entries for one company become one, until Undo. A to-do and a question on no side ask for it on their own rows and on the
// to-do's page, and one press on a side files it: Projects and Today stop asking too, and Undo asks again in all of them. Each
// is read at a wide and at a phone's width, and no screen is wider than the window. The server (`--companies`) says what it
// holds at /__e2e/companies.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";

const LOADED = { timeout: 20_000 };
const AUTH = { Authorization: "Bearer e2e-token" };

interface Company {
  id: string;
  name: string;
  address: string;
  waits: string;
  person: string;
}

interface Seeded {
  business: { id: string; name: string };
  company: Company;
  twin: Company;
  todos: Array<{ id: string; text: string }>;
  question: { id: string; title: string };
}

let seeded: Seeded;

test.beforeAll(async ({ request }) => {
  seeded = (await (await request.get("__e2e/companies")).json()) as Seeded;
});

const wider = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);

const open = async (page: Page, hash: string) => {
  await page.goto(`?token=e2e-token#${hash}`);
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
};

/** Whether every part that shows the address keeps it inside its own box. */
const inside = (page: Page) =>
  page.locator("[data-org-address]").evaluateAll((all) => all.every((e) => e.scrollWidth <= e.clientWidth + 1 && e.getBoundingClientRect().right <= window.innerWidth));

/** The to-dos and questions that wait to hear their side, as the one list has them. */
const asked = async (page: Page) => ((await (await page.request.get("api/unfiled", { headers: AUTH })).json()) as { items: Array<{ id: string }> }).items.map((i) => i.id);

for (const [at, width] of [1440, 390].entries()) {
  test(`a company I wrote to is in my list and has a page, at ${width}px`, async ({ page }) => {
    const { company } = seeded;
    await page.setViewportSize({ width, height: 900 });
    await open(page, "records/people");
    const list = page.getByRole("region", { name: /^Organizations/ });
    const link = list.getByRole("link", { name: company.name, exact: true });
    await expect(link).toBeVisible(LOADED);
    await expect(list.locator("[data-org-address]").first()).toHaveText(company.address);
    expect(await wider(page)).toBeLessThanOrEqual(0);
    expect(await inside(page)).toBe(true);

    await link.click();
    await expect(page.getByRole("heading", { level: 1, name: company.name })).toBeVisible(LOADED);
    const shown = page.getByRole("main");
    await expect(shown.locator("[data-org-address]")).toHaveText(company.address);
    await expect(shown.getByText(company.waits).first()).toBeVisible(LOADED);
    await expect(shown.getByText(company.person).first()).toBeVisible();
    await expect(shown.getByText(/last wrote|last in touch|last contact/i).first()).toBeVisible();
    expect(await wider(page)).toBeLessThanOrEqual(0);
    expect(await inside(page)).toBe(true);
  });

  test(`a to-do on no side asks for it on its row, and one press answers it everywhere, at ${width}px`, async ({ page }) => {
    const { business, question } = seeded;
    const todo = seeded.todos[at];
    // One press on the business, wherever the to-do asks: the same button on its row, on its page and at the top of Projects.
    const press = page.getByRole("button", { name: `${business.name}: ${todo.text}`, exact: true });
    await page.setViewportSize({ width, height: 900 });
    expect(await asked(page)).toEqual(expect.arrayContaining([todo.id, question.id]));

    await open(page, `records/action/${todo.id}`);
    await expect(press).toBeVisible(LOADED);
    expect(await wider(page)).toBeLessThanOrEqual(0);
    await open(page, "records/projects");
    await expect(press).toBeVisible(LOADED);

    await open(page, "work/open");
    await expect(press).toBeVisible(LOADED);
    await expect(page.locator("[data-not-on-a-side]").filter({ has: press })).toContainText("Not on a side yet");
    const box = (await press.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(width);
    expect(await wider(page)).toBeLessThanOrEqual(0);

    await press.click();
    await expect(press).toHaveCount(0, LOADED);
    expect(await asked(page)).not.toContain(todo.id);
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await expect(press).toBeVisible(LOADED);
    expect(await asked(page)).toContain(todo.id);

    await press.click();
    await expect(press).toHaveCount(0, LOADED);
    await open(page, "records/projects");
    // The other to-do still asks there, so the list has been read; the filed one no longer does.
    await expect(page.getByRole("button", { name: `${business.name}: ${question.title}`, exact: true })).toBeVisible(LOADED);
    await expect(press).toHaveCount(0);
  });
}

test("a company taken off the list stays off, and Undo brings it back", async ({ page }) => {
  const { company } = seeded;
  await page.setViewportSize({ width: 1440, height: 900 });
  await open(page, "records/people");
  const row = page.getByRole("link", { name: company.name, exact: true });
  await expect(row).toBeVisible(LOADED);
  const takeOff = async () => {
    await page.getByRole("button", { name: `More actions for ${company.name}` }).click();
    await page.getByRole("menuitem", { name: "Remove", exact: true }).click();
    await expect(row).toHaveCount(0, LOADED);
  };
  await takeOff();
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(row).toBeVisible(LOADED);
  await takeOff();
  await page.reload();
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
  await expect(row).toHaveCount(0);
  const back = await page.request.post(`api/organizations/${company.id}/restore`, { headers: AUTH });
  expect(back.ok()).toBe(true);
  await expect(row).toBeVisible(LOADED);
});

for (const width of [1440, 390]) {
  test(`two entries for one company become one with both their people and their work, and Undo brings both back, at ${width}px`, async ({ page }) => {
    const { company, twin } = seeded;
    await page.setViewportSize({ width, height: 900 });
    await open(page, "records/people");
    const list = page.getByRole("region", { name: /^Organizations/ });
    const stays = list.getByRole("link", { name: company.name, exact: true });
    const goes = list.getByRole("link", { name: twin.name, exact: true });
    await expect(goes).toBeVisible(LOADED);
    await page.getByRole("button", { name: `More actions for ${twin.name}` }).click();
    await page.getByRole("menuitem", { name: "Join with another organization…" }).click();

    const dialog = page.getByRole("dialog", { name: `Join ${twin.name} with another organization` });
    const pick = dialog.getByLabel("Its other entry");
    await expect(pick).toBeFocused(LOADED);
    await pick.click();
    await page.getByRole("option", { name: company.name }).click();
    await expect(dialog.getByText(`1 person and 1 to-do move to ${company.name}.`)).toBeVisible(LOADED);
    expect(await wider(page)).toBeLessThanOrEqual(0);
    await dialog.getByRole("button", { name: `Join them as ${company.name}` }).click();
    await expect(goes).toHaveCount(0, LOADED);
    await expect(stays).toBeVisible();
    await expect(list.locator("[data-org-address]").filter({ hasText: twin.address })).toBeVisible();
    expect(await wider(page)).toBeLessThanOrEqual(0);

    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await expect(goes).toBeVisible(LOADED);

    // Joined again, its page holds who works at either one and what is open with both, until Undo from there.
    const at = async (c: Company) => ((await (await page.request.get("api/organizations", { headers: AUTH })).json()) as Array<{ id: string; version: number }>).find((o) => o.id === c.id)!.version;
    const body = { stays: company.id, goes: twin.id, stays_version: await at(company), goes_version: await at(twin) };
    const joined = await page.request.post("api/same-organization/join", { headers: AUTH, data: body });
    expect(joined.ok()).toBe(true);
    await open(page, `records/organization/${company.id}`);
    const shown = page.getByRole("main");
    for (const said of [company.person, twin.person, company.waits, twin.waits]) await expect(shown.getByText(said).first()).toBeVisible(LOADED);
    expect(await wider(page)).toBeLessThanOrEqual(0);
    const { changeset } = (await joined.json()) as { changeset: string };
    const back = await page.request.post(`api/changesets/${changeset}/undo`, { headers: AUTH, data: {} });
    expect(back.ok()).toBe(true);
    await open(page, "records/people");
    await expect(goes).toBeVisible(LOADED);
    await expect(stays).toBeVisible();
  });
}
