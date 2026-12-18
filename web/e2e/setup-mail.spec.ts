// S-1109 and S-1117, a person's path through setup's Mail and calendar step on a fresh install with the mail add-on on and a job beside
// Personal: signing in comes back to one list of what is read that never changes, another account is named when it comes back and asks
// what it is for, and People is passed over in one press. Names come from the fictional workspace the fake services serve.
import { expect } from "@playwright/test";
import { test } from "./test";
import { answerHowFarBack, fakeAddress, leaveOut, pressStart, type Info } from "./journey-helpers";

const FAKE = fakeAddress("JOURNEY_SETUP_MAIL_FAKE_PORT", 8841);
const LOADED = { timeout: 60_000 };
const JOB = "Example Employer";

test.describe.serial("setup: the mail step after a sign-in", () => {
  // The journey changes its server's state (accounts signed in, steps passed), so a re-run would start from that used server.
  test.describe.configure({ retries: 0 });

  test("S-1109 and S-1117. The list of what is read is the same from the return to the end, the second account is named and asked what it is for, and People is left in one press", async ({ page }) => {
    test.setTimeout(240_000);
    const info = (await (await fetch(`${FAKE}/__e2e/info`)).json()) as Info;
    const addresses = ((await (await fetch(`${FAKE}/__e2e/accounts`)).json()) as { accounts: Array<{ address: string }> }).accounts.map((a) => a.address);
    expect(addresses).toHaveLength(2);
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto(`?token=${info.token}`);
    await expect(page.getByRole("heading", { level: 2, name: "Welcome", exact: true })).toBeVisible(LOADED);
    await pressStart(page);
    const main = page.locator("main#main");
    await main.getByLabel("Your full name").fill(info.people[0]);
    await main.getByRole("button", { name: "Continue" }).click();
    await expect(main.getByRole("heading", { level: 2, name: "What it's for" })).toBeVisible(LOADED);
    await main.getByRole("checkbox", { name: "A job" }).check();
    await main.getByRole("textbox", { name: "What is your employer called?" }).fill(JOB);
    await main.getByRole("button", { name: "Continue" }).click();
    await expect(main.getByRole("heading", { level: 2, name: "Your AI account" })).toBeVisible(LOADED);
    await leaveOut(page, main);
    await expect(main.getByRole("heading", { level: 2, name: "Mail and calendar" })).toBeVisible(LOADED);
    const row = main.locator('[data-service="journey-mail"]');
    await expect(row).toHaveAttribute("data-state", "ready", LOADED);

    // What the screen lists of the account from the return on: every distinct state of its rows, in order. The sign-ins list is held back
    // until the sources have arrived, the slower order a real service's sign-in takes: the sources are known while the sign-ins still
    // say signed out.
    await page.evaluate(() => {
      const w = window as unknown as { __rows: string[] };
      w.__rows = [];
      const snap = () => {
        const rows = Array.from(document.querySelectorAll("main#main [data-mail-result] [data-account-row]"));
        if (rows.length === 0) return;
        const sig = rows.map((r) => `${r.getAttribute("data-account-row")} | ${(r.querySelector(".account-name") as HTMLElement | null)?.innerText.replace(/\s+/g, " ").trim()}`).join(" || ");
        if (w.__rows[w.__rows.length - 1] !== sig) w.__rows.push(sig);
      };
      new MutationObserver(snap).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true });
    });
    let hold = true;
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => (release = resolve));
    await page.route(/\/api\/sign-ins(\?.*)?$/, async (route) => {
      if (hold && route.request().method() === "GET") await gate;
      await route.continue();
    });
    let sourcesSeen = false;
    page.on("response", (response) => {
      if (!/\/api\/watch(\?.*)?$/.test(response.url()) || response.request().method() !== "GET") return;
      void response.json().then((all: Array<{ account?: string }>) => {
        if (all.some((s) => s.account === addresses[0])) sourcesSeen = true;
      }, () => undefined);
    });
    const [popup] = await Promise.all([page.waitForEvent("popup"), row.getByRole("button", { name: "Sign in to Example mail", exact: true }).click()]);
    await popup.getByRole("link", { name: addresses[0], exact: true }).click();
    await popup.waitForEvent("close", { timeout: 30_000 }).catch(() => undefined);
    await expect.poll(() => sourcesSeen, LOADED).toBe(true);
    // Two frames after the sources arrived, so what they drew is on screen before the sign-ins list is let through.
    await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
    hold = false;
    release();
    await expect(main.locator("[data-mail-result]")).toContainText("Example mail is connected.", LOADED);
    await expect(main.locator(`[data-account-row="${addresses[0]}"]`)).toBeVisible(LOADED);
    // The older mail's question is the last thing to arrive; the list has settled by then and still reads the same.
    await expect(main.locator("[data-full-read]")).toBeVisible(LOADED);
    const rows = await page.evaluate(() => (window as unknown as { __rows: string[] }).__rows);
    expect(rows, `the list of what is read, state by state: ${JSON.stringify(rows)}`).toHaveLength(1);
    expect(rows[0]).toMatch(new RegExp(`^${addresses[0].replace(/\./g, "\\.")} \\| .*[Ii]nbox`));

    // The second account, through the panel: it is named when the panel closes, and its row asks what it is for.
    await main.getByRole("button", { name: /^Connect another account/ }).click();
    const button = page.getByRole("dialog").getByRole("button", { name: "Add another account to Example mail", exact: true });
    const [again] = await Promise.all([page.waitForEvent("popup"), button.click()]);
    await again.getByRole("link", { name: addresses[1], exact: true }).click();
    await again.waitForEvent("close", { timeout: 30_000 }).catch(() => undefined);
    await expect(page.getByRole("dialog")).toHaveCount(0, LOADED);
    const added = main.locator("[data-account-added]");
    await expect(added).toContainText(`${addresses[1]} is connected.`, LOADED);
    await expect(added).toContainText("Choose below what it is for.");
    await expect(added).not.toContainText(addresses[0]);
    const second = main.locator(`[data-account-row="${addresses[1]}"]`);
    const question = second.getByRole("group", { name: "What is this account for?" });
    await expect(question.getByRole("radio", { name: "Personal" })).toBeVisible(LOADED);
    // It is a list to pick from, and picking saves it: the line stops asking.
    await question.getByRole("radio", { name: JOB }).check();
    await expect(question.getByRole("radio", { name: JOB })).toBeChecked();
    await main.locator(`[data-account-row="${addresses[0]}"]`).getByRole("group", { name: "What is this account for?" }).getByRole("radio", { name: "Personal" }).check();
    await expect(added).not.toContainText("Choose below", LOADED);
    await expect(added).toContainText(`${addresses[1]} is connected.`);

    // The older mail's question for each account is answered, then Continue, and People is passed over in one press: no question first.
    await answerHowFarBack(main);
    await main.getByRole("button", { name: "Continue" }).click();
    await expect(main.getByRole("heading", { level: 2, name: "People" })).toBeVisible({ timeout: 120_000 });
    await main.getByRole("button", { name: "Skip for now", exact: true }).click();
    await expect(main.getByRole("heading", { level: 2, name: "Backups" })).toBeVisible(LOADED);
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });
});
