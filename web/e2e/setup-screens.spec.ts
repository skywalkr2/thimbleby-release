// The setup screens on the path of a first person (S-2401 to S-2403, S-2405), on a fresh install, one walk: an AI service whose list
// gives the app no model to suggest, the form that adds a connection opened and left by Skip for now, a mailbox connected with an app
// password and its calendar offered under it, and people ticked and typed. On the way each way out of the mail step asks before what is
// typed there goes (S-2590), a removed mailbox takes its half-typed calendar with it (S-2591), and a list pasted twice puts the same
// people on the second side too (S-2583). The AI service and the mail server are stand-ins.
import { expect } from "@playwright/test";
import { test } from "./test";
import { choose } from "./choose";
import { leaveOut, pressStart, turnOnAndGoOn, type Info } from "./journey-helpers";

const FAKE = `http://127.0.0.1:${process.env.JOURNEY_SETUP_SCREENS_FAKE_PORT ?? 8817}`;
const LOADED = { timeout: 60_000 };
const MAILBOX = "rowan@example.com";

test("a service with no suggested model, a mailbox with its calendar, Skip with the form open, and people ticked", async ({ page, request, baseURL }, testInfo) => {
  test.setTimeout(180_000);
  const info = (await (await fetch(`${FAKE}/__e2e/info`)).json()) as Info;
  const shot = (name: string) => page.screenshot({ path: testInfo.outputPath(`${name}.png`), fullPage: true });
  // A press on something that never comes says so soon, not at the test's own end.
  page.setDefaultTimeout(20_000);
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`?token=${info.token}`);
  await expect(page.getByRole("heading", { level: 2, name: "You", exact: true })).toBeVisible(LOADED);
  await pressStart(page);
  const main = page.locator("main#main");
  const title = (name: string) => main.getByRole("heading", { level: 2, name, exact: true });
  const foot = main.locator("[data-step-footer]");
  await main.getByLabel("Your full name").fill("Rowan Sample");
  await main.getByRole("button", { name: "Continue" }).click();
  await expect(title("What it's for")).toBeVisible(LOADED);
  await main.getByRole("button", { name: "Continue" }).click();

  // The service lists its models and suggests none: the pick alone starts the check, and the choice stays in sight.
  await expect(title("Your AI account")).toBeVisible(LOADED);
  await main.getByRole("radio", { name: /Something else/ }).check();
  await main.getByRole("button", { name: /^Another service/ }).click();
  await main.getByLabel(/^Another service/).click();
  await main.locator("#ai-key").fill("a-made-up-key");
  await main.getByLabel("Service address").fill(info.ai_base_url);
  await main.getByLabel("Service address").blur();
  await expect(main.locator("#ai-model")).toBeVisible(LOADED);
  await expect(main.getByText("Pick a model above to go on.")).toBeVisible();
  await choose(main.locator("#ai-model"), "fake-small");
  await expect(main.getByText("Works. The check passed.").first()).toBeVisible(LOADED);
  await expect(main.locator("#ai-model")).toContainText("fake-small");
  await expect(main.getByText("A fitting model is picked for each kind of work")).toHaveCount(0);
  await main.getByRole("radio", { name: /^Yes/ }).check();
  await shot("ai-model-picked");
  await main.getByRole("button", { name: "Continue" }).click();
  await turnOnAndGoOn(main);

  // An address and an app password typed on the step itself: Skip for now asks before they go, and Keep editing keeps both.
  await expect(title("Mail and calendar")).toBeVisible(LOADED);
  await main.locator("details[data-mailbox-choice] > summary").click();
  await choose(main.locator("#mail-service-pick"), { label: "Gmail" });
  const address = main.locator(".mail-service input[type=email]");
  const password = main.locator(".mail-service input[type=password]");
  const discard = page.getByRole("dialog", { name: "Discard what you typed?" });
  await address.fill("half@example.com");
  await password.fill("abcd");
  await leaveOut(page, main);
  await discard.getByRole("button", { name: "Keep editing" }).click();
  await expect(address).toHaveValue("half@example.com");
  await expect(password).toHaveValue("abcd");
  // Cleared by hand, there is nothing left to ask about.
  await address.fill("");
  await password.fill("");

  // The form that adds a connection, opened and then left by Skip for now, goes with the step: the next one shows its own screen.
  await main.getByRole("button", { name: "Add mail, calendar or folder" }).click();
  await expect(main.getByRole("form", { name: "Add mail, calendar or folder" })).toBeVisible(LOADED);
  await leaveOut(page, main);
  await expect(title("People")).toBeVisible(LOADED);
  await expect(main.getByRole("form", { name: "Add someone" })).toBeVisible(LOADED);
  await expect(main.getByRole("form", { name: "Add mail, calendar or folder" })).toHaveCount(0);
  await shot("people-after-skip");
  await main.getByRole("button", { name: "Back" }).click();

  // The same for every other way out of the step.
  await expect(title("Mail and calendar")).toBeVisible(LOADED);
  await main.locator("details[data-mailbox-choice] > summary").click();
  await choose(main.locator("#mail-service-pick"), { label: "Gmail" });
  await address.fill("half@example.com");
  await password.fill("abcd");
  const steps = page.getByRole("navigation", { name: "Setup steps" });
  for (const way of [
    () => foot.getByRole("button", { name: "Back" }).click(),
    () => foot.getByRole("button", { name: "Continue" }).click(),
    () => steps.getByRole("button", { name: /^Backups/ }).click(),
  ]) {
    await way();
    await expect(discard).toBeVisible();
    await discard.getByRole("button", { name: "Keep editing" }).click();
    await expect(address).toHaveValue("half@example.com");
    await expect(password).toHaveValue("abcd");
  }
  await shot("mailbox-typed");
  await foot.getByRole("button", { name: "Back" }).click();
  await discard.getByRole("button", { name: "Discard" }).click();
  await expect(title("Your AI account")).toBeVisible(LOADED);
  await foot.getByRole("button", { name: "Continue" }).click();

  // The mailbox connected with an app password: its row is listed, and its calendar is offered under it until it is answered.
  await expect(title("Mail and calendar")).toBeVisible(LOADED);
  await main.locator("details[data-mailbox-choice] > summary").click();
  await choose(main.locator("#mail-service-pick"), { label: "Gmail" });
  await main.locator(".mail-service input[type=email], input[type=email]").first().fill(MAILBOX);
  await main.locator("input[type=password]").first().fill("abcdabcdabcdabcd");
  await main.getByRole("button", { name: /^Connect Gmail/ }).click();
  const offer = main.getByRole("group", { name: "Add your calendar too" });
  await expect(offer).toBeVisible(LOADED);
  await expect(main.locator("[data-account-row]").filter({ has: page.getByRole("group", { name: "Add your calendar too" }) })).toContainText(MAILBOX);
  await expect(offer.getByLabel("The calendar's private address")).toBeFocused();
  await shot("calendar-offered");
  // Half an address typed there and the mailbox removed: nothing is left that holds the step.
  await offer.getByLabel("The calendar's private address").fill("half");
  await expect(foot.getByRole("button", { name: "Continue" })).toBeDisabled();
  await main.getByRole("button", { name: `Remove ${MAILBOX}` }).click();
  await expect(main.getByRole("button", { name: `Remove ${MAILBOX}` })).toHaveCount(0, LOADED);
  await expect(foot).not.toContainText("Choose Add calendar or Not now above to go on.");
  await shot("mailbox-removed");
  // The boxes for a mailbox are still open, as they were left, and hold nothing.
  await choose(main.locator("#mail-service-pick"), { label: "Gmail" });
  await address.fill(MAILBOX);
  await password.fill("abcdabcdabcdabcd");
  await main.getByRole("button", { name: /^Connect Gmail/ }).click();
  await expect(offer).toBeVisible(LOADED);
  await offer.getByRole("button", { name: "Not now" }).click();
  await expect(offer).toHaveCount(0);
  await foot.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Go on without choosing" }).click();

  // People: the ones ticked are added by the button at the foot, a name of one word is taken, and a filled row holds the step.
  const made = await request.post(new URL("/__e2e/offer-people", baseURL!).toString(), { data: { count: 3 } });
  expect(made.ok(), await made.text()).toBe(true);
  await expect(title("People")).toBeVisible(LOADED);
  await page.reload();
  await expect(main.getByRole("checkbox", { name: "Offered Person 1" })).toBeVisible(LOADED);
  await main.getByRole("checkbox", { name: "Offered Person 1" }).check();
  await main.getByRole("checkbox", { name: "Offered Person 3" }).check();
  const row = main.getByRole("form", { name: "Add someone" });
  await row.getByLabel("Name").fill("Rosa");
  await expect(foot.getByRole("button", { name: "Add 2 and go on" })).toBeDisabled();
  await expect(foot).toContainText("Press Add for the person you typed, or clear the boxes, to go on.");
  await shot("people-row-filled");
  await row.getByRole("button", { name: "Add", exact: true }).click();
  await expect(main.getByRole("button", { name: "Remove Rosa" })).toBeVisible(LOADED);
  await foot.getByRole("button", { name: "Add 2 and go on" }).click();
  await expect(title("Backups")).toBeVisible(LOADED);
  await main.getByRole("button", { name: "Back" }).click();
  await expect(title("People")).toBeVisible(LOADED);
  for (const name of ["Offered Person 1", "Offered Person 3", "Rosa"]) await expect(main.getByRole("button", { name: `Remove ${name}` })).toBeVisible(LOADED);
  await expect(main.getByRole("checkbox", { name: "Offered Person 2" })).not.toBeChecked();

  // A list pasted for Personal, then the same list for a business: the second says they will be put on it, and does.
  const list = "Olive Oakden <olive@example.com>, my cousin\nPerry Tansel <perry@example.com>";
  const pasted = main.locator("#walkthrough-people-paste");
  const preview = main.locator("[data-paste-preview]");
  const read = async (text: string) => {
    if (!(await pasted.isVisible())) await main.getByRole("button", { name: "Paste a list" }).click();
    await pasted.fill(text);
    await main.getByRole("button", { name: "Show who will be added" }).click();
  };
  await read(list);
  await preview.getByRole("button", { name: "Add 2 people" }).click();
  await expect(main.getByRole("button", { name: "Remove Olive Oakden" })).toBeVisible(LOADED);
  const business = await request.post(new URL("/api/setup/business", baseURL!).toString(), {
    headers: { Authorization: `Bearer ${info.token}` },
    data: { name: "Example Lanterns", kind: "business" },
  });
  expect(business.ok(), await business.text()).toBe(true);
  await page.reload();
  await expect(title("People")).toBeVisible(LOADED);
  await choose(main.getByRole("form", { name: "Add someone" }).locator('[id$="-side"]'), { label: "Example Lanterns" });
  await read(list.replace("my cousin", "buyer"));
  await expect(preview).toContainText("These will be put on Example Lanterns too: Olive Oakden, Perry Tansel.");
  await shot("list-second-side");
  await preview.getByRole("button", { name: "Update 2 people" }).click();
  const there = main.getByRole("region", { name: /Example Lanterns/ });
  await expect(there.getByRole("button", { name: "Remove Olive Oakden" })).toBeVisible(LOADED);
  await expect(there.getByRole("button", { name: "Remove Perry Tansel" })).toBeVisible();
  await read(list.replace("my cousin", "buyer"));
  await expect(preview).toContainText("No new names to add.");
  await expect(foot.getByRole("button", { name: "Continue" })).toBeEnabled();
  await shot("list-nothing-new");
});
