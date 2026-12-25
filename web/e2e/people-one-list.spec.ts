// One list of people to add, one row per person, and no row labeled "A person" (S-1288, design 7.6): the people the
// assistant found are rows in one drawer; each person is once, at a wide window and at a narrow one, with no sideways scroll.
import { expect, type APIRequestContext, type Page } from "@playwright/test";
import { test } from "./test";
import { pressStart, showSteps } from "./journey-helpers";

const LOADED = { timeout: 30_000 };
const AUTH = { Authorization: "Bearer e2e-token" };
const OTHER_STEPS = ["workspace", "work", "ai", "mail", "backup"];

test.describe.configure({ mode: "serial" });

async function settleSetupWithPeopleLeftOut(
  page: Page,
  request: APIRequestContext,
) {
  await page.goto("?token=e2e-token");
  await expect(
    page.getByRole("heading", { level: 1, name: "Getting started" }),
  ).toBeVisible(LOADED);
  await pressStart(page);
  await showSteps(page);
  await page
    .getByRole("navigation", { name: /steps/i })
    .locator('button[data-screen="people"]')
    .click();
  await page.getByRole("button", { name: "Skip for now" }).click();
  for (const step of OTHER_STEPS) {
    const done = await request.post(`api/setup/${step}/skip`, {
      headers: AUTH,
    });
    expect(done.ok(), await done.text()).toBe(true);
  }
}

const oneRowEach =
  (width: number) =>
  async ({
    page,
    request,
    baseURL,
  }: {
    page: Page;
    request: APIRequestContext;
    baseURL: string | undefined;
  }) => {
    await page.setViewportSize({ width, height: 900 });
    if (width === 1500) {
      await settleSetupWithPeopleLeftOut(page, request);
      const made = await request.post(
        new URL("/__e2e/offer-people", baseURL!).toString(),
        { data: { count: 3 } },
      );
      expect(made.ok(), await made.text()).toBe(true);
    }
    await page.goto("?token=e2e-token#today");
    const line = page.locator('[data-queue-line="people_offers"]');
    await expect(line).toBeVisible(LOADED);
    await line.getByRole("button", { name: "Pick" }).click();
    const drawer = page.getByRole("dialog");
    await expect(drawer.locator("[data-person-offer]")).toHaveCount(3, LOADED);
    for (const n of [1, 2, 3]) {
      await expect(
        drawer
          .locator("[data-person-offer]")
          .filter({ hasText: `Offered Person ${n}` }),
      ).toHaveCount(1);
    }
    await expect(drawer.getByText("A person", { exact: true })).toHaveCount(0);
    const wider = await page.evaluate(
      () =>
        document.documentElement.scrollWidth >
        document.documentElement.clientWidth,
    );
    expect(wider).toBe(false);
  };

test(
  "each person found is one row and none is labeled a person, at 1500 wide (S-1288)",
  oneRowEach(1500),
);
test(
  "each person found is one row and none is labeled a person, at 390 wide (S-1288)",
  oneRowEach(390),
);
