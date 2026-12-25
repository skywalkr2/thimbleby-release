// A reply to everyone, from the message to what goes out (design 6.12, 6.32): the message names people as "Last, First" and asks for
// replies at another address than the one it is from. Before the yes the person sees everyone it goes to and that address, and it
// goes to exactly them. The message is read from its raw bytes by the core's mailbox connector (`tests/e2e_server.py`, `--acts`).
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen, screenReady } from "./open-screen";
import { checkAccessibility, collectProblems, widerThanWindow } from "./journey-helpers";

interface Seeded {
  everyone: { id: string; title: string; sender: string; asked: string; going: { address: string; role: "to" | "cc" }[] };
  delivered: { action: string; to: string[] }[];
}

const seeded = async (page: Page): Promise<Seeded> => (await page.request.get("/__e2e/acts")).json();

test("a reply to everyone shows each person and the reply address before the yes, and goes to exactly them", async ({ page }) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  const { everyone, delivered } = await seeded(page);
  expect(delivered).toEqual([]);

  await openScreen(page);
  await page.evaluate((hash) => {
    window.location.hash = hash;
  }, `records/source/${everyone.id}`);
  await screenReady(page);
  await expect(page.getByRole("heading", { level: 1, name: everyone.title })).toBeVisible();
  await page.locator("[data-page-header]").getByRole("button", { name: /More actions for/ }).click();
  await page.getByRole("menuitem", { name: "Reply to everyone" }).click();
  await page.getByRole("textbox", { name: "Your reply" }).fill("Forty, please.");
  await page.getByRole("button", { name: "Draft the reply" }).click();

  const pane = page.getByRole("complementary", { name: /^Reply to everyone: / });
  await expect(pane).toBeVisible();
  await expect(pane.getByText(/^(To|Copy): /)).toHaveCount(everyone.going.length);
  for (const { address, role } of everyone.going) {
    await expect(pane.getByText(`${role === "to" ? "To" : "Copy"}: ${address}`)).toBeVisible();
  }
  await expect(pane.getByText(`The message came from ${everyone.sender}, and asks for replies at ${everyone.asked}.`)).toBeVisible();
  await expect(pane.getByRole("checkbox", { name: new RegExp(everyone.sender) })).toHaveCount(0); // it doesn't go there
  expect(await widerThanWindow(page, "a reply to everyone")).toEqual([]);
  await checkAccessibility(page);

  // Each is somebody the person never wrote to: the yes waits until every one is acknowledged by name.
  const send = pane.getByRole("button", { name: "Approve and send" });
  await pane.getByRole("checkbox", { name: "I checked every recipient and address" }).check();
  for (const { address } of everyone.going) {
    await expect(send).toBeDisabled();
    await pane.getByRole("checkbox", { name: new RegExp(`I know about ${address}`) }).check();
  }
  await send.click();
  await page.getByRole("dialog").getByRole("button", { name: "Send" }).click();
  await expect.poll(async () => (await seeded(page)).delivered.length).toBe(1);
  expect((await seeded(page)).delivered[0]).toMatchObject({ action: "reply_all", to: everyone.going.map((r) => r.address) });
  expect(problems).toEqual([]);
});
