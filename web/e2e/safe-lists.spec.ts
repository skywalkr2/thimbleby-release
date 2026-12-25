// A link that can't be read never takes a list down (S-2413, design 7.5), the reviewer's way: a feed the person follows has an
// entry whose link is broken, the assistant makes a to-do from it, and To-dos and questions, Follow-ups, Today and the briefing
// all open with it on them. The feed is served by the test on this computer; the server is a workspace with only Personal.
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { expect, type Page } from "@playwright/test";
import { test } from "./test";

const LOADED = { timeout: 20_000 };
const READ = { timeout: 60_000 };
const AUTH = { Authorization: "Bearer e2e-token" };
const TODO = "Send back the form for the new timetable";
const FEED = `<?xml version="1.0"?><rss version="2.0"><channel><title>Notices</title>
<item><guid>notice-1</guid><title>Timetable</title><link>http://[broken/story</link>
<description>Please send back the form for the new timetable.</description></item></channel></rss>`;

let feed: Server;
test.beforeAll(async ({ request }) => {
  feed = createServer((_, answer) => answer.writeHead(200, { "content-type": "application/rss+xml" }).end(FEED));
  await new Promise<void>((ready) => feed.listen(0, "127.0.0.1", ready));
  expect((await request.post("api/runs/first-go", { headers: AUTH })).ok()).toBe(true);
});
test.afterAll(() => new Promise<void>((closed) => void feed.close(() => closed())));

const wider = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);

test("a feed entry with a broken link becomes a to-do, and every list opens", async ({ page }) => {
  test.setTimeout(150_000);
  const url = `http://127.0.0.1:${(feed.address() as AddressInfo).port}/feed.xml`;
  const { fingerprint } = await (await page.request.get("api/settings", { headers: AUTH })).json();
  const added = await page.request.post("api/watch/sources", { headers: AUTH, data: { connector: "feed", label: "Notices", stance: "follow", settings: { url }, fingerprint } });
  expect(added.ok(), await added.text()).toBe(true);
  const sources = (await (await page.request.get("api/watch", { headers: AUTH })).json()) as Array<{ id: string; label: string }>;
  const id = sources.find((s) => s.label === "Notices")!.id;
  const read = await page.request.post(`api/watch/${id}/read`, { headers: AUTH });
  expect(read.ok(), await read.text()).toBe(true);
  await expect.poll(async () => (await page.request.get("api/open-items", { headers: AUTH })).text(), READ).toContain(TODO);

  for (const list of ["open-items", "followups", "today/todo", "today/queue", "brief"]) {
    const answer = await page.request.get(`api/${list}`, { headers: AUTH });
    expect(answer.status(), list).toBe(200);
  }
  await page.goto("?token=e2e-token#work/open");
  await expect(page.getByText(TODO).first()).toBeVisible(LOADED);
  for (const [view, heading] of [["work/open", "open-title"], ["work/followups", "followups-title"], ["today", ""], ["briefing", ""]]) {
    await page.goto(`#${view}`);
    await expect(heading ? page.locator(`#${heading}`) : page.getByRole("heading").first()).toBeVisible(LOADED);
    await expect(page.locator("[data-not-shown]")).toHaveCount(0);
    await expect(page.getByText(/couldn't be loaded|Something went wrong/i)).toHaveCount(0);
    expect(await wider(page)).toBeLessThanOrEqual(0);
  }
  // The address is no link: nothing on the to-do's page leads to it.
  await page.goto("#work/open");
  await page.getByText(TODO).first().click();
  await expect(page.locator('a[href*="broken"]')).toHaveCount(0);
});
