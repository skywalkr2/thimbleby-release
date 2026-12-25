// A wait that needs the person shows what holds the read and the action available, in the real app (S-0928, the action follow-up).
// With the reading held for the person's go and an AI account paused, the header's reading section says what holds the read and
// offers Give the go and the account's own link; the go shows what it would read and "Price unknown" and starts nothing until
// Start; Today's notice says what holds the read and leaves the button to Today's own line. The queue, the status and the notice
// are served by the test, so the checks are of the actions and not of the demo's data; it shares the server of the layout project.
import { expect } from "@playwright/test";
import { test } from "./test";
import { momentAt } from "./clock";
import { openScreen } from "./open-screen";

const base = { untrusted: false, unpriced: 0, actions: [] as string[], questions: [] as string[], outcome: {}, count: 1 };
const GO = { ...base, key: "intake_go:src-a", group: "decide", kind: "intake_go", source: "src-a", subject: "Your inbox", count: 12, days: 30, estimate_usd: null };
const PAUSED = { ...base, key: "paused:acct", group: "risk", kind: "paused", account: "second-account", until: new Date(Date.parse(momentAt) + 3_600_000).toISOString() };
const STANDING = { phase: "held", held: [{ source: "src-a", label: "Your inbox", why: "go" }, { source: "src-b", label: "Your sent mail", why: "pause" }], queued: [], partial: [] };

test("the header offers the go and the paused account's link, and the go starts nothing until Start", async ({ page }) => {
  const posted: string[] = [];
  await page.route("**/api/**", (route) => {
    const request = route.request();
    if (request.method() === "POST") posted.push(new URL(request.url()).pathname);
    return route.fallback();
  });
  await page.route("**/api/status", async (route) => {
    const real = (await (await route.fetch()).json()) as { assistant: Record<string, unknown> };
    return route.fulfill({ json: { ...real, assistant: { ...real.assistant, reading: STANDING } } });
  });
  // The accounts are the demo's own, each made pay-per-use, so work with no estimate is "Price unknown" (a plan's allowance is
  // said only when every account is a flat-rate plan).
  await page.route("**/api/ai/accounts", async (route) => {
    const real = (await (await route.fetch()).json()) as Record<string, unknown>[];
    return route.fulfill({ json: real.map((account) => ({ ...account, subscription: null })) });
  });
  await page.route("**/api/today/queue", (route) => route.fulfill({ json: [GO, PAUSED] }));
  await page.route("**/api/today/agenda", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/today/learning", (route) => route.fulfill({ json: { active: true, state: "held", read: 3, of: 9, reason: "go", until: null } }));
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "today");

  // Today's notice says what holds the read; the button is Today's own line for the wait, so the notice does not draw a second one.
  const notice = page.locator("[data-learning-notice]");
  await expect(notice).toContainText("waiting for your go");
  await expect(notice.locator("[data-hold-action]")).toHaveCount(0);
  await expect(page.locator('[data-queue-line="intake_go"]').getByRole("button", { name: "Start", exact: true })).toBeVisible();

  // The header's reading section offers the same action, for the exact source.
  await page.locator("[data-status]").first().click();
  const section = page.locator("[data-state='reading']");
  await expect(section).toContainText("waiting for your go");
  await section.getByRole("button", { name: "Give the go: Your inbox" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("Take in Your inbox: 12 items from the last 30 days");
  await expect(dialog).toContainText("Price unknown. Nothing is spent until you press Start.");
  expect(posted.filter((p) => p.includes("/intake/go"))).toEqual([]);
  await dialog.getByRole("button", { name: "Not now" }).click();
  await expect(dialog).toHaveCount(0);
  expect(posted.filter((p) => p.includes("/intake/go"))).toEqual([]);

  // The paused account's link opens AI accounts.
  await page.locator("[data-status]").first().click();
  await page.locator("[data-state='reading']").getByRole("link", { name: "Open second-account" }).click();
  await expect(page).toHaveURL(/#settings\/ai$/);
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

// Two lines in the reading section: each one spans the section, never squeezed into a sliver beside the other (the
// owner's Mac, held by the mail service's slow-down with the time of the last read under it).
test("each line of the header's reading section spans the section at every width, with two lines held", async ({ page }) => {
  const slowed = {
    phase: "held",
    held: [{ source: "src-a", label: "Your inbox", why: "throttled", until: null }],
    queued: [],
    partial: [],
    last_read_at: new Date(Date.parse(momentAt) - 3_600_000).toISOString(),
  };
  await page.route("**/api/status", async (route) => {
    const real = (await (await route.fetch()).json()) as { assistant: Record<string, unknown> };
    return route.fulfill({ json: { ...real, assistant: { ...real.assistant, reading: slowed } } });
  });
  for (const width of [1440, 1024, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page, "today");
    await page.locator("[data-status]").first().click();
    const section = page.locator("[data-state='reading']");
    await expect(section).toContainText("The mail service asked to slow down");
    const lines = section.locator(":scope > div");
    await expect(lines).toHaveCount(2);
    const room = (await section.boundingBox())!.width;
    for (const line of await lines.all()) {
      const box = (await line.boundingBox())!;
      expect(box.width, `a reading line at ${width} wide is ${box.width}px of the section's ${room}px`).toBeGreaterThan(room * 0.9);
    }
    await page.keyboard.press("Escape");
  }
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

// S-1273: with older mail still waiting and held by the spending limit, the header is never "All good", Today says why and until
// when once (its own line, with Raise the limit), and the notice beside it says only how many are left. The status, the queue
// and the notice are served by the test.
test("older mail held by the spending limit: the header is not All good, the wait is said once, and the notice counts what is left", async ({ page }) => {
  const until = new Date(Date.parse(momentAt) + 3_600_000).toISOString();
  const LIMIT = { ...base, key: "limit", group: "risk", kind: "limit", text: "day", count: 30, until };
  const held = { phase: "held", held: [{ source: "src-a", label: "Your inbox", why: "limit", until }], queued: [], partial: [] };
  await page.route("**/api/status", async (route) => {
    const real = (await (await route.fetch()).json()) as { assistant: Record<string, unknown> };
    return route.fulfill({ json: { ...real, assistant: { ...real.assistant, reading: held } } });
  });
  await page.route("**/api/today/queue", (route) => route.fulfill({ json: [LIMIT] }));
  await page.route("**/api/today/agenda", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/today/learning", (route) => route.fulfill({ json: { active: true, state: "held", read: 3, of: 9, reason: "limit", until, left: 30 } }));
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "today");
  const notice = page.locator("[data-learning-notice]");
  await expect(notice).toContainText("still learning from your older mail: 30 messages left.");
  await expect(notice).not.toContainText("spending limit is reached");
  await expect(notice).not.toContainText("is read for the days you chose");
  await expect(page.locator('[data-queue-line="limit"]')).toContainText("30 tasks are waiting for the budget");
  await expect(page.locator('[data-queue-line="limit"]').getByRole("button", { name: "Raise the limit" })).toHaveCount(1);
  await expect(page.getByRole("button", { name: "Raise the limit" })).toHaveCount(1);
  await expect(page.getByRole("banner").getByRole("button", { name: /^App status: All good/ })).toHaveCount(0);
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

// A read of older mail the person started can be stopped where its progress shows (S-1545): the account's card on Connections offers
// "Stop reading older mail", which acts at once, says that what was read stays, and has Undo. The source list is served by the test,
// with one account whose older mail is being read; the stop and its Undo are answered by the test too.
test("an account's card offers to stop reading its older mail, which acts at once with Undo", async ({ page }) => {
  const posted: string[] = [];
  await page.route("**/api/watch", async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    const real = (await (await route.fetch()).json()) as Record<string, unknown>[];
    const inbox = {
      ...real[0],
      id: "src-older",
      label: "Your inbox",
      reads: ["mail"],
      enabled: true,
      account: "reader@example.com",
      reading: { phase: "reading", taken: 40, about: 400 },
      older_read: { kind: "reading", at: null, gave_up: false, taken: 40, tries: 0, about: 400 },
    };
    return route.fulfill({ json: [inbox] });
  });
  await page.route("**/api/watch/src-older/older-read/stop**", (route) => {
    const path = new URL(route.request().url()).pathname;
    posted.push(path);
    return route.fulfill({ json: { stopped: !path.endsWith("/undo"), requests: 3 } });
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "settings/connections");

  const line = page.locator('[data-older-read="src-older"]');
  await expect(line).toContainText("Reading older mail: 40 of about 400.");
  await line.getByRole("button", { name: "Stop reading older mail from Your inbox" }).click();
  await expect(page.getByText("Stopped reading older mail from Your inbox. What was already read stays.")).toBeVisible();
  expect(posted).toEqual([expect.stringMatching(/\/older-read\/stop$/)]);
  await page.getByRole("button", { name: "Undo" }).click();
  await expect.poll(() => posted.length).toBe(2);
  expect(posted[1]).toMatch(/\/older-read\/stop\/undo$/);
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
