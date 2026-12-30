// A check never says "Nothing new" for a source it couldn't read (S-0930, the C4 outage evidence). One account of a made-up mail
// and calendar service is signed in through the service's own page; then the service asks to wait on its reads (a 503 with a
// retry time, /__e2e/failing). The status menu's one control (it checks the connections now), its toast and the line it keeps are read in two states: both sources held,
// and the answer coming back before the retry time (the mail add-on holds both reads of an account when its service asks to wait, so "one held", and recovery after the retry time, are proved in
// CameInCard.test.tsx). Addresses come from the fake services, never written out here.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { collectProblems, toToday, type Info, openCameIn } from "./journey-helpers";
import { pressRefresh } from "./check-now";

const FAKE = `http://127.0.0.1:${process.env.JOURNEY_OUTAGE_FAKE_PORT ?? 8607}`;
const LOADED = { timeout: 60_000 };
let info: Info;
let address: string;
/** The latest successful check across the sources once they were read (a failed check must leave it as it was). */
let lastGood = "";
const problems: string[] = [];

const arm = (how: { account: number; part?: string }) =>
  fetch(`${FAKE}/__e2e/failing`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ how: "retrying", ...how }) });

type Standing = { phase: string; held: Array<{ label: string; why: string; until?: string | null }>; last_read_at?: string | null };
type Card = { label: string; reading: { phase: string; why?: string | null; until?: string | null; last_read_at?: string | null } };
const api = async (page: Page, route: string) => (await page.request.get(`api/${route}`, { headers: { Authorization: `Bearer ${info.token}` } })).json();
const cards = async (page: Page) => (await api(page, "watch")) as Card[];

const go = (page: Page, hash: string) => page.evaluate((to) => void (window.location.hash = to), hash);

async function checkNow(page: Page) {
  await go(page, "today");
  await pressRefresh(page, { checked: true });
  // What the last check found is kept on the card, which is one line until it is opened.
  const cameIn = await openCameIn(page);
  await expect(page.locator("[data-last-check]")).toBeVisible(LOADED);
  return cameIn;
}

test.describe.serial("a check during an outage", () => {
  test.describe.configure({ retries: 0 });
  test.beforeAll(async () => {
    info = await (await fetch(`${FAKE}/__e2e/info`)).json();
    address = ((await (await fetch(`${FAKE}/__e2e/accounts`)).json()) as { accounts: Array<{ address: string }> }).accounts[0].address;
  });
  test.afterAll(() => {
    expect(problems.filter((p) => !p.includes("Failed to load resource"))).toEqual([]);
  });

  test("signed in and read: the inbox and the calendar are both read", async ({ page }) => {
    test.setTimeout(240_000);
    collectProblems(page, problems);
    await page.goto(`?token=${info.token}`);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible(LOADED);
    if (await page.locator("[data-walkthrough]").count()) await toToday(page);
    await go(page, "settings/connections");
    const section = page.locator("section", { has: page.locator("#sign-ins-title") }).first();
    const [popup] = await Promise.all([page.waitForEvent("popup"), section.getByRole("button", { name: "Sign in to Example mail", exact: true }).click()]);
    // With one account the service signs it in without asking which, and the page closes by itself.
    await popup.getByRole("link", { name: address, exact: true }).click({ timeout: 5_000 }).catch(() => undefined);
    await popup.waitForEvent("close", { timeout: 30_000 }).catch(() => undefined);
    const list = page.getByRole("list", { name: "Connections", exact: true }).first();
    await expect(list.getByRole("listitem", { name: /^Your inbox/ })).toContainText("Read", LOADED);
    await expect(list.getByRole("listitem", { name: /^Your calendar/ })).toContainText("Read", LOADED);
    const reads = (await cards(page)).map((c) => c.reading.last_read_at ?? "").filter(Boolean);
    expect(reads.length).toBe(2);
    lastGood = reads.sort().at(-1) ?? "";
  });

  test("both held: the toast and the kept line say the connections couldn't be checked, name both, and never say Nothing new", async ({ page }) => {
    test.setTimeout(120_000);
    await arm({ account: 1, part: "all" });
    await page.goto(`?token=${info.token}`);
    const cameIn = await checkNow(page);
    await expect(page.getByText(/nothing new/i)).toHaveCount(0);
    await expect(page.getByText(/Couldn't check your connections/i).first()).toBeVisible(LOADED);
    const line = cameIn.locator("[data-last-check]");
    await expect(line).toContainText(/inbox/i);
    await expect(line).toContainText(/calendar/i);
    await expect(line).toContainText(/Next try/);
    // The failed check left the last successful check as it was, and setup's data, the card, the header and Today tell the same
    // wait with the same time: it is in the status (the header and the card), never a line on Today.
    await expect(async () => {
      const [head, snap, view] = [(await api(page, "status")).assistant.reading as Standing, (await api(page, "today/acquisition")).standing as Standing, await cards(page)];
      for (const one of [head, snap]) {
        expect(one.phase).toBe("held");
        expect(one.held.map((h) => h.why)).toContain("check_throttled");
        expect(Date.parse(one.last_read_at ?? "")).toBe(Date.parse(lastGood));
      }
      const inbox = view.find((c) => /^Your inbox/.test(c.label))!;
      expect(inbox.reading).toMatchObject({ phase: "held", why: "check_throttled" });
      expect(Date.parse(inbox.reading.until ?? "")).toBe(Date.parse(head.held.find((h) => h.label === inbox.label)?.until ?? ""));
      expect(view.map((c) => Date.parse(c.reading.last_read_at ?? "")).sort().at(-1)).toBe(Date.parse(lastGood));
    }).toPass(LOADED);
    // The header says it in the status menu (the assistant's own line, when it shows, says the same in its popover).
    await page.getByRole("button", { name: /^App status/ }).click();
    const reading = page.locator("[data-state='reading'], [data-section='reading']").first();
    await expect(reading).toContainText("The service asked to slow down, so reading waits", LOADED);
    await expect(reading).toContainText("Last successful check");
    await page.keyboard.press("Escape");
    await expect(page.locator("[data-queue-line]").filter({ hasText: /slow down|next try/i })).toHaveCount(0);
  });

  test("the service answering again before the retry time is still not an all-clear: the backoff holds and the check says so", async ({ page }) => {
    test.setTimeout(120_000);
    await arm({ account: 0 });
    await page.goto(`?token=${info.token}`);
    const cameIn = await checkNow(page);
    await expect(page.getByText(/nothing new/i)).toHaveCount(0);
    await expect(cameIn.locator("[data-last-check]")).toContainText(/Next try/, LOADED);
  });
});
