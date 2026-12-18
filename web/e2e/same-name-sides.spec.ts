// One name rule everywhere (S-0924, design 6.11): the same project name under two sides is saved both times, through the project
// form, with no "already exists". The server is the many-sides seed (Personal beside a job and three businesses);
// /__e2e/many-sides says what the sides are called.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";
import { choose } from "./choose";

const LOADED = { timeout: 20_000 };
const NAME = "Quarterly review";

async function addUnder(page: Page, side: string) {
  await page.getByRole("button", { name: "Add a project" }).first().click();
  const drawer = page.getByRole("dialog", { name: "Add a project" });
  const form = drawer.locator("form.setup-form");
  await form.getByRole("textbox", { name: "Name", exact: true }).fill(NAME);
  await choose(form.getByRole("combobox", { name: "Inside" }), { label: side });
  await drawer.getByRole("button", { name: "Add a project" }).click();
  await expect(drawer).toBeHidden(LOADED);
}

test("the same project name is saved under two sides, with no 'already exists'", async ({ page, request }) => {
  const seeded = await (await request.get("__e2e/many-sides")).json();
  expect(seeded.enabled).toBe(true);
  const [one, two] = seeded.names as string[];
  await openScreen(page, "records/projects");
  await expect(page.getByRole("heading", { level: 1, name: "Projects", exact: true })).toBeVisible(LOADED);
  await addUnder(page, one);
  await addUnder(page, two);
  await expect(page.getByText(/already exists|already a project/i)).toHaveCount(0);
  await expect(page.getByRole("row", { name: new RegExp(NAME) })).toHaveCount(2, LOADED);
});
