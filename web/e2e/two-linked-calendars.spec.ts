// Two calendars added by link are two connections (S-2432, design 7.9): with no name typed each is told apart in words, each has a card of
// its own, and a side set on one leaves the other as it was. The links are two small calendar files served on this computer by the
// test itself, so nothing outside is read. The server is the many-sides seed; /__e2e/many-sides says what the sides are called.
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";

const LOADED = { timeout: 20_000 };
const FIRST = "Calendar at 127.0.0.1";
const SECOND = "Calendar at 127.0.0.1 (2)";

const calendar = (title: string) =>
  ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//made up//EN", "BEGIN:VEVENT", `UID:${title}@example.com`, "DTSTAMP:20300101T000000Z", "DTSTART:20300107T090000Z", "DTEND:20300107T100000Z", `SUMMARY:${title}`, "END:VEVENT", "END:VCALENDAR", ""].join("\r\n");

let server: Server;
let base = "";

test.beforeAll(async () => {
  server = createServer((req, res) => {
    res.setHeader("Content-Type", "text/calendar; charset=utf-8");
    res.end(calendar(req.url?.includes("two") ? "Swimming" : "Rehearsal"));
  });
  await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
  base = `${"http"}://127.0.0.1:${(server.address() as AddressInfo).port}`;
});

test.afterAll(() => new Promise<void>((done) => server.close(() => done())));

async function addByLink(page: Page, address: string) {
  await page.getByRole("button", { name: "Add mail, calendar or folder" }).click();
  const drawer = page.getByRole("dialog");
  await drawer.getByRole("radio", { name: /A calendar/ }).click();
  // Choosing a card is the step; Continue is only there for a kind that was already chosen.
  if ((await drawer.getByRole("button", { name: "Continue" }).count()) > 0) await drawer.getByRole("button", { name: "Continue" }).click();
  await drawer.getByRole("textbox", { name: "Calendar link" }).fill(address);
  await drawer.getByRole("button", { name: /Add connection/ }).click();
  await expect(drawer).toBeHidden(LOADED);
}

const cardOf = (page: Page, name: string) => page.locator("[data-connection-card]").filter({ has: page.getByRole("heading", { name, exact: true }) });

async function giveSide(page: Page, name: string, side: string) {
  const card = cardOf(page, name);
  await card.getByRole("button", { name: `More actions for ${name}`, exact: true }).click();
  await page.getByRole("menuitem", { name: "Change which sides it is for" }).click();
  await card.getByRole("checkbox", { name: side, exact: true }).check();
  await expect(card.locator("[data-side-chip]")).toHaveText([side], LOADED);
  await card.getByRole("button", { name: "Done", exact: true }).click();
}

test("two calendars added by link have a card and a side of their own", async ({ page, request }) => {
  const [one, two] = (await (await request.get("__e2e/many-sides")).json()).names as string[];
  await openScreen(page, "settings/connections");
  await addByLink(page, `${base}/one.ics`);
  await addByLink(page, `${base}/two.ics`);
  await expect(cardOf(page, FIRST)).toHaveCount(1, LOADED);
  await expect(cardOf(page, SECOND)).toHaveCount(1, LOADED);
  await expect(cardOf(page, FIRST).locator("[data-source-row]")).toHaveCount(1);
  await expect(cardOf(page, SECOND).locator("[data-source-row]")).toHaveCount(1);

  await giveSide(page, FIRST, one);
  await expect(cardOf(page, SECOND).locator("[data-side-chip]")).toHaveCount(0);
  await giveSide(page, SECOND, two);
  // Each keeps its own, also when the page is read again.
  await page.reload();
  await expect(cardOf(page, FIRST).locator("[data-side-chip]")).toHaveText([one], LOADED);
  await expect(cardOf(page, SECOND).locator("[data-side-chip]")).toHaveText([two], LOADED);
});
