// The passwords and codes the person keeps, end to end (design 6.7, 7.9): one remembered from the box a note is typed in is asked
// about before a message holding it goes, however the message words it; one the app found by itself is corrected in Settings, with
// Undo; and the words of something kept are picked, never typed. The server has the core's stand-in channel (`--fake-channel`).
import { expect, type Locator, type Page, type TestInfo } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";
import { checkAccessibility, collectProblems, widerThanWindow } from "./journey-helpers";

// Every value is made up.
const WIFI = "sunflower";
const LONG = "q7".repeat(100);
const WIDTHS = [1440, 390];

const drafted = async (page: Page, body?: string): Promise<{ enabled: boolean; code: string }> =>
  (await page.request.post(`/__e2e/draft-with-a-code${body ? `?body=${encodeURIComponent(body)}` : ""}`)).json();
const list = (page: Page) => page.getByRole("list", { name: "Passwords and codes" });

/** The form's own box fits the window, and nothing in it is wider than it. */
async function fits(form: Locator) {
  const cut = await form.evaluate((el) =>
    [el, ...Array.from(el.querySelectorAll("*"))].filter((x) => x.getBoundingClientRect().width > 0 && x.getBoundingClientRect().right > window.innerWidth + 1).map((x) => `${x.tagName} ${x.getBoundingClientRect().right}`),
  );
  expect(cut).toEqual([]);
}

async function picture(page: Page, info: TestInfo, name: string) {
  await page.screenshot({ path: info.outputPath(`${name}.png`) });
}

test("one remembered from the note box is asked about before a message that says it another way goes", async ({ page }, info) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  await openScreen(page, "today");
  await page.keyboard.press("n");
  await page.getByText("Options", { exact: true }).click();
  await page.getByRole("button", { name: "Remember a password or code" }).click();
  const form = page.getByRole("dialog", { name: "Remember a password or code" });
  await expect(form.getByRole("textbox", { name: "What it is for" })).toBeFocused();
  await form.getByRole("textbox", { name: "What it is for" }).fill("wifi password");
  await form.getByRole("textbox", { name: "The password or code" }).fill(WIFI);
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    await fits(form);
    await picture(page, info, `form-${width}`);
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await checkAccessibility(page);
  await page.keyboard.press("Enter");
  await expect(form).toBeHidden();
  const done = page.getByText("Remembered: wifi password.");
  await expect(done).toBeVisible();
  await expect(page.getByText(WIFI)).toHaveCount(0);

  // The message names neither a password nor the wifi, and the line still says which one goes to whom.
  expect((await drafted(page, `StudioHart (${WIFI})`)).enabled).toBe(true);
  const first = await (await page.request.get("/__e2e/delivered")).json();
  await page.goto("?token=e2e-token#work/followups");
  await page.getByRole("button", { name: /^To send/ }).click();
  await page.getByRole("list", { name: "Waiting to go out" }).getByRole("listitem").filter({ hasText: "Getting in" }).first().locator('[data-key="primary"]').click();
  const pane = page.getByRole("complementary", { name: `Message to ${first.name}` });
  await expect(pane).toContainText(`StudioHart (${WIFI})`);
  await expect(pane.getByRole("checkbox", { name: `Give the wifi password to ${first.name}` })).not.toBeChecked();
  await picture(page, info, "tick-1440");
  await expect(pane.getByRole("button", { name: "Approve and send" })).toBeDisabled();
  expect(problems).toEqual([]);
});

test("Settings lists them hidden, shows one at a press, and one that is none is corrected with Undo", async ({ page }, info) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  // One the app finds by itself, in a note the person wrote.
  const { code } = await drafted(page);
  await openScreen(page, "settings/passwords");
  await expect(page.getByRole("heading", { name: "Passwords and codes", level: 2 }).or(page.getByRole("heading", { name: "Passwords and codes", level: 1 })).first()).toBeVisible();
  const rows = list(page).getByRole("listitem").filter({ hasText: /alarm code/ });
  await expect(rows.first()).toBeVisible();
  await expect(page.getByText(code)).toHaveCount(0);

  await page.getByRole("button", { name: "Remember a password or code" }).click();
  const form = page.getByRole("dialog", { name: "Remember a password or code" });
  await form.getByRole("textbox", { name: "What it is for" }).fill("Router key");
  await form.getByRole("textbox", { name: "The password or code" }).fill(LONG);
  await form.getByRole("button", { name: "Remember it" }).click();
  await expect(page.getByRole("button", { name: "Show Router key" })).toBeVisible();
  await expect(page.getByText(LONG.slice(0, 12))).toHaveCount(0);
  await page.getByRole("button", { name: "Show Router key" }).click();
  await expect(page.getByText(LONG)).toBeVisible();
  expect(await widerThanWindow(page, "Passwords and codes")).toEqual([]);
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      await picture(page, info, `list-${width}-${scheme}`);
    }
    await checkAccessibility(page);
  }
  await page.setViewportSize({ width: 390, height: 900 });

  const before = await rows.count();
  await rows.first().getByRole("button", { name: /^More actions for/ }).click();
  await page.getByRole("menuitem", { name: "Not a password or code" }).click();
  await expect(rows).toHaveCount(before - 1);
  await page.getByRole("button", { name: /^Undo/ }).first().click();
  await expect(rows).toHaveCount(before);
  expect(problems).toEqual([]);
});

test("the words of a note are picked on its own page", async ({ page }, info) => {
  await drafted(page);
  await openScreen(page, "settings/passwords");
  await list(page).getByRole("listitem").filter({ hasText: /alarm code/ }).first().getByRole("link").click();
  await page.getByRole("main").getByRole("button", { name: /^More/ }).first().click();
  await page.getByRole("menuitem", { name: "Remember a password or code" }).click();
  const form = page.getByRole("dialog", { name: "Remember a password or code" });
  await form.getByRole("textbox", { name: "What it is for" }).fill("Studio");
  await form.getByRole("button", { name: "alarm", exact: true }).click();
  await form.getByRole("button", { name: "code", exact: true }).click();
  await expect(form.locator("[data-picked]")).toHaveText("The password or code: alarm code");
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    await fits(form);
    await picture(page, info, `pick-${width}`);
  }
  await checkAccessibility(page);
});
