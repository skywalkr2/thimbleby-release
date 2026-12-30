// The assistant offers a message for a to-do made from outside text, and the person's go writes it (design 6.12, 7.6).
// With the stand-in AI: the request is read and Today holds one decision line, "Prepare a reply about ...?", with Create
// draft and Not now; Create draft says the draft is being written, then "Draft created" opens the pending message in To send.
// The server (`--draft-offer`) hands in the request and says who it is for; nothing is drafted before the person's go.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { showEveryLine } from "./journey-helpers";

const LOADED = { timeout: 30_000 };

interface Offer {
  enabled: boolean;
  name: string;
  address: string;
  todo: string;
  about: string;
  quote: string;
}

const offered = async (page: Page): Promise<Offer> => (await page.request.get("__e2e/draft-offer")).json();

async function openToday(page: Page) {
  await page.goto("?token=e2e-token#today");
  await expect(page.getByRole("main").getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeVisible(LOADED);
  await showEveryLine(page);
}

test.describe("Create a draft", () => {
  test("the offer is one decision line, Not now keeps the to-do, then Create draft writes the message and links to it", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const offer = await offered(page);
    expect(offer.enabled).toBe(true);
    await openToday(page);
    const title = `Prepare a reply about ${offer.about}?`;
    const line = page.locator("[data-queue-line]").filter({ hasText: title });
    await expect(line).toHaveCount(1, LOADED);
    await expect(line.getByRole("button", { name: "Create draft" })).toBeVisible();
    await expect(line.getByRole("button", { name: "Not now" })).toBeVisible();

    // The inspector says what yes does, shows the words it rests on and opens the original request.
    await line.getByRole("button", { name: /More actions for/ }).click();
    await page.getByRole("menuitem", { name: "View the original request" }).click();
    const region = page.locator("[data-held-decision]");
    await expect(region).toContainText(`can draft a message for ${offer.name}`);
    await expect(region).toContainText("nothing is sent until you approve the exact message");
    await expect(region).toContainText(offer.quote);
    await region.getByRole("button", { name: "View the original request" }).click();
    await expect(region.getByRole("button", { name: "Hide the original request" })).toBeVisible();

    // Not now: the offer goes, the to-do stays open, and Undo brings the offer back.
    await line.getByRole("button", { name: "Not now" }).click();
    await expect(page.getByText(/Put off the draft about/)).toBeVisible(LOADED);
    await expect(page.locator("[data-queue-line]").filter({ hasText: title })).toHaveCount(0, LOADED);
    await page.getByRole("button", { name: "Undo" }).click();
    await expect(page.locator("[data-queue-line]").filter({ hasText: title })).toHaveCount(1, LOADED);

    // Create draft: one receipt, the line says it is being written, then the receipt line links to the pending message.
    await page.locator("[data-queue-line]").filter({ hasText: title }).getByRole("button", { name: "Create draft" }).click();
    await expect(page.getByText(`Writing the draft for ${offer.name} about ${offer.about}.`)).toBeVisible(LOADED);
    const drafted = page.locator("[data-queue-line]").filter({ hasText: `Draft created for ${offer.name}` });
    await expect(drafted).toHaveCount(1, LOADED);
    await drafted.getByRole("button", { name: "Open the draft" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Follow-ups" })).toBeVisible(LOADED);
    await expect(page.getByRole("button", { name: /^To send/ })).toHaveAttribute("aria-pressed", "true");
    const pane = page.getByRole("list", { name: "Waiting to go out" });
    await expect(pane).toContainText(`Message to ${offer.name}`);
    await expect(pane).toContainText("To approve");
    // Nothing went out: the draft waits for the person's own yes.
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  });

  // S-0956, S-1380: one draft, one yes. The yes is the server's, shared by every way into the draft; Copy has no tick of its own.
  test("one draft across the list and the line on Today: confirm in one, change the address, and both ways in look again and Copy on the new address while the to-do stays open", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const AUTH = { Authorization: "Bearer e2e-token" };
    const offer = await offered(page);
    type ActRow = { id: string; status: string; fingerprint: string; recipients: { person: string; name: string }[] };
    const mine = async () => {
      const listed = (await (await page.request.get("api/acts", { headers: AUTH })).json()) as { acts: ActRow[] };
      return listed.acts.find((a) => a.recipients.some((r) => r.name === offer.name));
    };
    const todoIsOpen = async () => {
      const items = (await (await page.request.get("api/open-items", { headers: AUTH })).json()) as { actions: { text: string }[] };
      return items.actions.some((a) => a.text === offer.todo);
    };
    // The draft is made by the first test; made here when this one runs alone.
    if (!(await mine())) {
      await openToday(page);
      await page.locator("[data-queue-line]").filter({ hasText: `Prepare a reply about ${offer.about}?` }).getByRole("button", { name: "Create draft" }).click();
      await expect(page.locator("[data-queue-line]").filter({ hasText: `Draft created for ${offer.name}` })).toHaveCount(1, LOADED);
    }
    const act = (await mine())!;
    const pane = page.locator("aside[data-detail-pane]");
    const check = pane.getByRole("checkbox", { name: "I checked every recipient and address" });
    const copy = pane.getByRole("button", { name: "Copy", exact: true });

    // Way in one: the draft in Waiting to go out. Copy: the yes is recorded (no recipient tick, the person sends it themselves).
    const openFromList = async () => {
      await page.goto("?token=e2e-token#work/followups");
      await page.getByRole("list", { name: "Waiting to go out" }).getByRole("listitem", { name: `Message to ${offer.name}`, exact: true }).getByRole("button").first().click();
    };
    // A recipient the review calls out has its own tick, so every box in the review is ticked (there is no recipient tick for Copy).
    const tickEvery = async () => {
      for (const box of await pane.getByRole("checkbox").all()) await box.check();
    };
    const openFromToday = async () => {
      await openToday(page);
      await page.getByRole("listitem", { name: `Look again at the message to ${offer.name}: who it goes to` }).getByRole("button", { name: "Look again" }).click();
    };
    // After the address changes, a yes given on the old one covers nothing: a way in asks for a look, and Copy then goes on the new address.
    const needsFreshCheck = async () => {
      const look = pane.getByRole("button", { name: "Look again" });
      await expect(look.or(copy)).toBeVisible(LOADED);
      if (await look.count()) await look.click();
      await expect(copy).toBeVisible(LOADED);
      await expect(check).toHaveCount(0);
      await tickEvery();
      await expect(copy).toBeEnabled();
    };
    const waysIn = { list: openFromList, today: openFromToday };
    // Confirm by one way in, change the address, then both ways in need a fresh check. Then the same, confirming by the other.
    let first = true;
    for (const [confirmBy, other] of [["list", "today"], ["today", "list"]] as const) {
      await waysIn[confirmBy]();
      if (first) await expect(copy).toBeVisible(LOADED);
      else await needsFreshCheck();
      if (first) await tickEvery();
      await expect(copy).toBeEnabled();
      await copy.click();
      await expect.poll(async () => (await mine())!.status, LOADED).toBe("approved");
      const approvedAs = (await mine())!.fingerprint;
      // The address changes elsewhere (the person's own record: the draft's review offers no recipient change).
      const address = `changed.${confirmBy}@example.com`;
      const changed = await page.request.post(`api/people/${act.recipients[0].person}`, { headers: AUTH, data: { how_to_reach: { email: [address] } } });
      expect(changed.ok(), await changed.text()).toBe(true);
      expect((await mine())!.fingerprint).not.toBe(approvedAs);
      await waysIn[confirmBy]();
      await needsFreshCheck();
      await waysIn[other]();
      await needsFreshCheck();
      first = false;
    }

    // The panel left open: the yes is given, then the address changes elsewhere while the draft stays on screen, with no
    // reload. Copy reads the yes back before the clipboard: nothing is copied, the panel shows the new address and asks for a
    // fresh look, and the to-do stays open.
    await copy.click();
    await expect.poll(async () => (await mine())!.status, LOADED).toBe("approved");
    await expect(pane.getByRole("button", { name: "I've sent it" })).toBeEnabled(LOADED);
    await page.evaluate(() => navigator.clipboard.writeText("nothing copied yet"));
    const leftOpen = "changed.left-open@example.com";
    const moved = await page.request.post(`api/people/${act.recipients[0].person}`, { headers: AUTH, data: { how_to_reach: { email: [leftOpen] } } });
    expect(moved.ok(), await moved.text()).toBe(true);
    await expect(pane.getByText(leftOpen)).toHaveCount(0);
    await copy.click();
    await expect(page.getByText(/^Nothing was copied: .* changed after you approved it/)).toBeVisible(LOADED);
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("nothing copied yet");
    await expect(pane.getByText(leftOpen).first()).toBeVisible(LOADED);
    expect((await mine())!.status).toBe("stale");
    await needsFreshCheck();

    // The to-do the draft is for stays open throughout.
    expect(await todoIsOpen()).toBe(true);
  });
});
