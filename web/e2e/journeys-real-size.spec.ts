// S-0643: setup walked on a real-sized mailbox, where a small made-up mailbox would hide what goes wrong: a full read of many
// messages that the service slows down partway, a sign-out and sign-in again while the rest waits, and the reading step and People
// behind them. Here the made-up mail service holds hundreds of
// messages over two months (inbox, sent, archive, deleted), slows a read of older mail down partway, and the person signs out of the
// account in the Mail step and signs in again. A workspace made as a person makes it, with the mail add-on on and a job beside
// Personal, is walked from its first screen to People, and the rest of the read finishes without a click.
// Names come from the fictional workspace the fake services serve, never written out here.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { choose } from "./choose";
import { collectProblems, fakeAddress, turnOnAndGoOn, pressStart, visit, type Info } from "./journey-helpers";

const FAKE = fakeAddress("JOURNEY_RE4_FAKE_PORT", 8601);
const LOADED = { timeout: 60_000 };
/** Background work waits while a screen is answered, so a check of it that asks every second holds back what it waits for. */
const SELDOM = [5_000];
const JOB = "Example Employer";
/** How long the service asks to wait before the next page, in seconds: long enough for the person to sign out and in meanwhile. */
const RETRY_AFTER = 85;
const BIG_PAGE = 50;
const problems: string[] = [];
/** What a real low-cost model answered when given the look's packet for this mailbox (H5-36), kept word for word: the look here is
 * answered with it, never with the stand-in's rule that offers every line with enough messages. It is one op by itself, with no
 * list around it, which is the shape the model gave and the one that once left People empty. */
const LOOK_ANSWER = JSON.parse(readFileSync(fileURLToPath(new URL("./fixtures/people-look-real-answer.json", import.meta.url)), "utf8")) as {
  op: string;
  people: Array<{ address: string; name: string; why: string }>;
};
const OFFERED = LOOK_ANSWER.people;
/** The words only the look's packet holds: the list of who the person deals with. */
const LOOK_PACKET = '<untrusted source="contact-tally">';

/** Words that belong to the app's insides or to the service, never to the person. */
const INTERNAL = /ConnectorError|throttled|TooManyRequests|ServiceBusy|HTTP 429|\b429\b|Retry-After|watch_run|older_read|traceback|undefined|\[object/i;

/** What a failed read that kept nothing says to the person. */
const NOTHING_KEPT = /didn't work|is busy|try again/i;

interface WatchSource {
  id: string;
  account?: string;
  account_state?: string;
  looked_back_to?: string | null;
  full_read_open?: boolean | null;
  label: string;
  items: number;
  older_read?: { taken: number; kind: string; at?: string | null; gave_up: boolean } | null;
  reading: { phase: string; why?: string | null; until?: string | null; window: string };
  last?: { outcome?: string; error?: string } | null;
}
interface Reading {
  phase: string;
  held: Array<{ source: string; label: string; why: string; until?: string | null }>;
  queued: string[];
  partial: string[];
  last_read_at?: string | null;
}
interface SetupSeen {
  steps: Array<{ id: string; done: boolean }>;
  reading: { state: string; why?: string; stage?: string; sources: number; read: number; found: number; standing: Reading };
  people_by_hand: boolean;
  walkthrough: { finished: boolean };
}
interface BigMailbox {
  folders: Record<string, number>;
  older_asked: Array<{ folder: string; since: string; before: string; answer: string; purpose: string }>;
  slowed: number;
  armed: boolean;
}

const auth = (info: Info) => ({ Authorization: `Bearer ${info.token}` });

/** What the four screens say while the older read is held, as a person sees them: setup's Mail and calendar step (the walkthrough
 * opened at it), the account's card on Connections, Today's notice and the header's status menu. Read on a second page of the same browser, so
 * the first page keeps its place. Each is the words on screen, whitespace joined. */
async function seeFourScreens(page: Page, info: Info, address: string, inboxId: string, newsSeen = false) {
  const hold = (body: object) => page.request.post("api/setup/walkthrough", { headers: auth(info), data: body });
  const screen = await page.context().newPage();
  const text = async (where: ReturnType<Page["locator"]>) => (await where.innerText()).replace(/\s+/g, " ").trim();
  try {
    // Mail and calendar, where a person sees the wait: First reading leaves setup once that reading is done.
    await hold({ step: "mail", closed: false });
    await screen.goto(`?token=${info.token}`);
    const mail = screen.locator(`[data-account-row="${address}"]`);
    await expect(mail.locator("[data-last-read]")).toBeVisible(LOADED);
    const setupWords = await text(mail);
    await hold({ closed: true });
    await screen.goto(`?token=${info.token}#settings/connections`);
    const card = screen.getByRole("region", { name: address, exact: true });
    await expect(card).toBeVisible(LOADED);
    const cardWords = await text(card);
    const answered = screen.waitForResponse((r) => r.url().includes("today/learning"), LOADED);
    await screen.evaluate(() => void (window.location.hash = "today"));
    const notice = screen.locator("[data-learning-notice]");
    let noticeWords = "";
    if (newsSeen) {
      // The closing news is shown on the first visit that sees it and is gone on the next: a page that already showed it today
      // (the one that was never reloaded) is that first visit, so this later one shows nothing.
      await answered;
      await expect(notice).toHaveCount(0);
    } else {
      await expect(notice).toBeVisible(LOADED);
      noticeWords = await text(notice);
    }
    await screen.getByRole("button", { name: /^App status/ }).click();
    const header = screen.locator("[data-state='reading'], [data-section='reading']").first();
    const headerWords = (await header.count()) ? await text(header) : "";
    return { setupWords, cardWords, noticeWords, headerWords, inboxLine: await text(card.locator(`[data-older-read="${inboxId}"]`).first()).catch(() => "") };
  } finally {
    await hold({ step: "mail", closed: false });
    await screen.close();
  }
}

test.describe.serial("journey: real-sized mailbox", () => {
  // The journey changes its server's state (a fresh workspace, signed-in accounts, a restart), and a re-run would start from
  // that used server and fail on its first line for that reason: a re-run proves nothing, so it takes none and shows its failure as it is.
  test.describe.configure({ retries: 0 });
  test.use({ actionTimeout: 30_000 });
  let info: Info;
  let address: string;

  test.beforeAll(async () => {
    info = (await (await fetch(`${FAKE}/__e2e/info`)).json()) as Info;
    address = ((await (await fetch(`${FAKE}/__e2e/accounts`)).json()) as { accounts: Array<{ address: string }> }).accounts[0].address;
  });

  test.afterAll(() => {
    expect(problems.filter((p) => !p.includes("Failed to load resource"))).toEqual([]);
  });

  const setup = async (page: Page) => (await (await page.request.get("api/setup", { headers: auth(info) })).json()) as SetupSeen;
  const watch = async (page: Page) => (await (await page.request.get("api/watch", { headers: auth(info) })).json()) as WatchSource[];
  const mailbox = async () => (await (await fetch(`${FAKE}/__e2e/big-mailbox`)).json()) as BigMailbox;

  test("S-0643. a real-sized mailbox, a rate limit partway through a full read, and a sign-out and sign-in again walk setup to People with offers", async ({ page }) => {
    // Background reading waits while a screen is being answered, and this journey reads its screens throughout (S-1255).
    test.setTimeout(900_000);
    collectProblems(page, problems);
    // The mailbox is real-sized: several hundred messages over two months, in four folders.
    const held = await mailbox();
    expect(Object.keys(held.folders).sort()).toEqual(["Archive", "Deleted", "inbox", "sent"]);
    expect(Object.values(held.folders).reduce((n, c) => n + c, 0)).toBeGreaterThanOrEqual(400);

    // The look at who the person deals with gets a real model's answer for this mailbox.
    expect(LOOK_ANSWER.op).toBe("person.offer");
    expect(OFFERED.length).toBeGreaterThan(0);
    const scripted = await fetch(`${FAKE}/__e2e/script`, { method: "POST", body: JSON.stringify({ when: LOOK_PACKET, answer: LOOK_ANSWER }) });
    expect(scripted.ok).toBe(true);

    await page.goto(`?token=${info.token}`);
    await expect(page.getByRole("heading", { level: 2, name: "You", exact: true })).toBeVisible(LOADED);
    await pressStart(page);
    const main = page.locator("main#main");

    // 1. You, and What it's for: a job beside Personal, so the Mail step has sides to ask about.
    await expect(main.getByRole("heading", { level: 2, name: "You" })).toBeVisible(LOADED);
    await main.getByLabel("Your full name").fill(info.people[0]);
    await main.getByRole("button", { name: "Continue" }).click();
    await expect(main.getByRole("heading", { level: 2, name: "What it's for" })).toBeVisible(LOADED);
    await main.getByRole("checkbox", { name: "A job" }).check();
    await main.getByRole("textbox", { name: "What is your employer called?" }).fill(JOB);
    await main.getByRole("button", { name: "Continue" }).click();

    // 2. The AI step: the fake service, with one explicit yes, and the assistant turned on.
    await expect(main.getByRole("heading", { level: 2, name: "Your AI account" })).toBeVisible(LOADED);
    await main.getByRole("radio", { name: /Something else/ }).check();
    await main.getByRole("button", { name: /^Another service/ }).click();
    await main.getByLabel(/^Another service/).click();
    await main.locator("#ai-key").fill("a-made-up-key");
    await main.getByRole("textbox", { name: "Service address" }).fill(info.ai_base_url);
    await main.getByRole("textbox", { name: "Service address" }).blur();
    await expect(main.getByText("Works. The check passed.")).toBeVisible(LOADED);
    await main.getByRole("radio", { name: /^Yes/ }).check();
    await main.getByRole("button", { name: "Continue" }).click();
    await turnOnAndGoOn(main);
    await expect(main.getByRole("heading", { level: 2, name: "Mail and calendar" })).toBeVisible(LOADED);

    // 3. Mail: connect the account.
    const row = main.locator('[data-service="journey-mail"]');
    const signIn = async () => {
      const button = row.getByRole("button", { name: "Sign in to Example mail", exact: true });
      const [popup] = await Promise.all([page.waitForEvent("popup"), button.click()]);
      // One person signs in, so the service's page sends the window straight back (it names no accounts to choose from).
      await popup.waitForEvent("close", { timeout: 30_000 }).catch(() => undefined);
    };
    await signIn();
    await expect(main.locator("[data-mail-result]")).toContainText("Example mail is connected.", LOADED);
    const account = main.locator(`[data-account-row="${address}"]`);
    await expect(account).toBeVisible(LOADED);
    // 4. What it is for: with a job beside Personal, the account is asked, and this one is Personal's.
    const question = account.getByRole("group", { name: "What is this account for?" });
    await expect(question.getByRole("radio")).toHaveCount(3);
    await question.getByRole("radio", { name: "Personal" }).check();
    await expect(question.getByRole("radio", { name: "Personal" })).toBeChecked();
    await visit(page);

    // 5. A full read of 2 weeks, with the service slowing a later page of older mail down. The window the read covers, and what the
    // service holds in it, are asked before anything is read.
    const inbox = async () => (await watch(page)).find((w) => w.label === "Your inbox")!;
    // The inbox's new mail is read from sign-in, which sets how far back it has looked; the older mail waits for the answer below.
    await expect.poll(async () => (await inbox()).looked_back_to ?? null, LOADED).not.toBeNull();
    const first = await inbox();
    expect(first.older_read ?? null).toBeNull();
    const since = new Date(Date.parse(first.looked_back_to + "T00:00:00Z") - 7 * 86_400_000).toISOString().slice(0, 10);
    const inWindow = ((await (await fetch(`${FAKE}/__e2e/big-mailbox?folder=inbox&since=${since}&before=${first.looked_back_to}`)).json()) as { window: number }).window;
    // More than one page of mail is waiting there, or the rate limit would have nothing to land on.
    expect(inWindow).toBeGreaterThan(BIG_PAGE);
    const fullRead = account.locator("[data-full-read]");
    const pick = fullRead.getByRole("combobox");
    await expect(pick).toBeVisible(LOADED);
    await choose(pick, "2 weeks");
    // Having the choice open asks the service for each count once per reach and source, however often the window is focused or
    // anything changes (S-0644): focus it a few times, let the screen read again, then count what the service was asked.
    for (let i = 0; i < 3; i++) {
      await page.evaluate(() => {
        window.dispatchEvent(new Event("focus"));
        document.dispatchEvent(new Event("visibilitychange"));
      });
      // A read of the source is a change the screen is told of, as the worker's own reads are.
      expect((await page.request.post(`api/watch/${first.id}/read`, { headers: auth(info) })).ok()).toBe(true);
      await expect(async () => expect((await watch(page)).find((w) => w.id === first.id)?.last).toBeTruthy()).toPass(LOADED);
    }
    await visit(page);
    const reaches = 2; // watch.full_read_choices of the fresh workspace: 7 and 14 days
    const open = (await watch(page)).filter((w) => w.full_read_open).length;
    const counts = (await mailbox()).older_asked.filter((a) => a.purpose === "count").length;
    expect(open).toBeGreaterThan(0);
    expect(counts, "count requests while the Mail step is open").toBeLessThanOrEqual(reaches * open);
    await fetch(`${FAKE}/__e2e/slow-down`, { method: "POST", body: JSON.stringify({ ends_before: first.looked_back_to, retry_after: RETRY_AFTER }) });
    await fullRead.getByRole("button", { name: "Read it" }).click();
    // H4-06: one press answers every source of the account that is open (the inbox and the sent mail), the choice then leaves, and a read that
    // goes through never shows a failure.
    await expect
      .poll(async () => (await watch(page)).filter((w) => w.account === address && w.full_read_open).length, { timeout: 180_000, intervals: SELDOM })
      .toBe(0);
    await expect(fullRead).toHaveCount(0, { timeout: 180_000 });
    await expect(page.getByRole("region", { name: "Notifications" })).not.toContainText("That didn't work");
    // Read it returned at once: the line says the older mail is being read in the background, in the person's words, with none of the
    // service's own words and no failure.
    const toasts = page.getByRole("region", { name: "Notifications" });
    await expect(toasts).toContainText("Reading the older mail in the background.", LOADED);
    const said = await toasts.innerText();
    expect(said).not.toMatch(INTERNAL);
    expect(said).not.toMatch(NOTHING_KEPT);
    // The worker reads it a page at a time: what a page held was kept, and when the service slows a later page down the rest waits for
    // its time, which the account's row says (a wait is never a failure).
    await expect.poll(async () => (await inbox()).older_read?.kind, { timeout: 300_000, intervals: SELDOM }).toBe("throttled");
    const stopped = await inbox();
    expect(stopped.older_read!.taken).toBeGreaterThan(0);
    expect(stopped.older_read!.gave_up).toBe(false);
    expect(stopped.items - first.items).toBe(stopped.older_read!.taken);
    // The service's wait is RETRY_AFTER seconds, a short one, which the row says in words and not as a time of day (H5-07).
    await expect(account.locator(`[data-older-read="${first.id}"]`)).toContainText("Next try in about a minute", LOADED);
    expect(await account.locator(`[data-older-read="${first.id}"]`).innerText()).not.toMatch(INTERNAL);
    expect((await mailbox()).slowed).toBe(1);
    // One state: while the inbox waits and the sent mail follows it, setup, Today's notice, the snapshot, the header and the
    // account's card tell the same hold (why and until when), the sent mail apart from it, and one last successful check.
    const status = async () => (await (await page.request.get("api/status", { headers: auth(info) })).json()) as { assistant: { reading: Reading } };
    const learning = async () => (await (await page.request.get("api/today/learning", { headers: auth(info) })).json()) as { state: string; why: string | null; until: string | null };
    const acquisition = async () => (await (await page.request.get("api/today/acquisition", { headers: auth(info) })).json()) as { standing: Reading };
    await expect(async () => {
      const [view, notice, snap, head, cards] = [await setup(page), await learning(), await acquisition(), await status(), await watch(page)];
      const standing = [view.reading.standing, snap.standing, head.assistant.reading];
      for (const one of standing) {
        expect(one.phase).toBe("held");
        expect(one.held.map((h) => h.source)).toEqual([first.id]);
        expect(one.held[0].why).toBe("throttled");
        expect(one.held[0].until).toBe(standing[0].held[0].until);
        expect(one.last_read_at).toBe(standing[0].last_read_at);
      }
      expect(Date.parse(notice.until ?? "")).toBe(Date.parse(standing[0].held[0].until ?? ""));
      expect(notice).toMatchObject({ state: "held", why: "throttled" });
      const card = cards.find((w) => w.id === first.id)!;
      expect(card.reading).toMatchObject({ phase: "held", why: "throttled", window: "partial" });
      expect(Date.parse(card.reading.until ?? "")).toBe(Date.parse(standing[0].held[0].until ?? ""));
      // A sibling that waits its turn is its own state beside the hold, never masking it.
      for (const w of cards.filter((c) => c.account === address && c.id !== first.id && c.reading.phase === "queued")) expect(standing[0].queued).toContain(w.label);
      // Asked every few seconds, as often as a screen reads: background work waits while a screen is being answered, so five
      // reads several times a second would hold back the sent mail's read the notice waits on.
    }).toPass({ ...LOADED, intervals: [5_000] });

    // The four screens, as a person sees them while the inbox waits and the sent mail follows it: each says the same hold in the same
    // words, the sent mail apart from it, and the last good check.
    const SLOWED = /asked to slow down, so the older mail isn't fully read\. Next try in about a minute\./;
    const heldScreens = await seeFourScreens(page, info, address, first.id);
    for (const [where, words] of Object.entries({ setup: heldScreens.setupWords, card: heldScreens.cardWords, notice: heldScreens.noticeWords, header: heldScreens.headerWords })) {
      expect(words, `the ${where} says the hold with its time`).toMatch(SLOWED);
      expect(words, `the ${where} names no internal word`).not.toMatch(INTERNAL);
    }
    expect(heldScreens.headerWords).toMatch(/Waiting its turn: Your sent mail\./);
    for (const where of [heldScreens.setupWords, heldScreens.cardWords]) expect(where).toMatch(/Your sent mail waits its turn/);
    for (const where of [heldScreens.setupWords, heldScreens.headerWords]) expect(where).toMatch(/Last successful check/);
    const lastGood = (await acquisition()).standing.last_read_at;

    // 6. Signing out of the account, in the Mail step, while the rest of the read waits: the step is back at its start, and nothing
    // that is signed out is counted as read or waited for.
    await main.getByRole("button", { name: `Sign out ${address}` }).click();
    await page.getByRole("button", { name: "Sign out", exact: true }).click();
    await expect(row.getByRole("button", { name: "Sign in to Example mail", exact: true })).toBeVisible(LOADED);
    await expect(main.locator("[data-mail-result]")).toHaveCount(0);
    await expect(main.locator("[data-account-row]")).toHaveCount(0);
    await expect(main.getByText("Now reading")).toHaveCount(0);
    await expect(async () => {
      const view = await setup(page);
      expect(view.steps.find((st) => st.id === "mail")?.done).toBe(false);
      expect(view.reading).toMatchObject({ state: "none", why: "no_mail" });
    }).toPass(LOADED);
    await visit(page);

    // 7. Signing in again: the account is connected again, and what it is for is still answered.
    await signIn();
    await expect(main.locator("[data-mail-result]")).toContainText("Example mail is connected.", LOADED);
    await expect(account).toBeVisible(LOADED);
    await expect(question.getByRole("radio", { name: "Personal" })).toBeChecked();
    await visit(page);

    // S-1118: a second page of the same browser stands on Today while the rest of the older mail is read. The walkthrough is put away
    // first (as the person leaves it) so Today is what it shows. Nothing is written after this page has the note, and it is never
    // reloaded: the note changing at the end is the app's own, from the real batch finishing.
    const holdWalkthrough = (body: object) => page.request.post("api/setup/walkthrough", { headers: auth(info), data: body });
    await holdWalkthrough({ closed: true });
    const watcher = await page.context().newPage();
    await watcher.goto(`?token=${info.token}#today`);
    const watcherNote = watcher.locator("[data-learning-notice]");
    await expect(watcherNote).toContainText("is still learning from your older mail", LOADED);
    await watcher.evaluate(() => void ((window as unknown as { __stayed: boolean }).__stayed = true));

    // 8. The rest of the read finishes by itself, from where it stopped: the worker carries it on when its time comes, with no click.
    await expect
      .poll(async () => {
        const w = await inbox();
        return w.older_read ? "waiting" : w.items - first.items;
      }, { timeout: 240_000, message: "the rest of the full read carries on by itself" })
      .toBe(inWindow);
    expect((await mailbox()).older_asked.filter((a) => a.answer === "slow down")).toHaveLength(1);
    // The two weeks' answer was the account's, so its sent mail reads two weeks too, in its own slices after the inbox's: every older read of
    // the account is over before the count the reading step shows is compared with the final one.
    await expect
      .poll(async () => (await watch(page)).filter((w) => w.older_read).length, { timeout: 240_000, message: "every older read of the account ends" })
      .toBe(0);

    // The same four screens after the recovery: nothing is held or waiting on any of them, the notice says the older mail is read, and
    // the last successful check moved on.
    await expect.poll(async () => (await learning()).state, { timeout: 240_000, intervals: SELDOM, message: "the messages the read took in are all read" }).toBe("done");
    // S-1118: the note on the page that was never reloaded says the reading is done, with no write made since the batch finished.
    await expect(watcherNote).toContainText("Your older mail is read for the days you chose.", { timeout: 60_000 });
    await expect(watcherNote).not.toContainText("still learning");
    expect(await watcher.evaluate(() => (window as unknown as { __stayed?: boolean }).__stayed), "the page was not reloaded").toBe(true);
    await watcher.close();
    await holdWalkthrough({ step: "mail", closed: false });
    expect((await page.request.post(`api/watch/${first.id}/read`, { headers: auth(info) })).ok()).toBe(true);
    const done = await seeFourScreens(page, info, address, first.id, true);
    expect(done.noticeWords).toBe("");
    expect(done.setupWords).toMatch(/Last successful check/);
    for (const [where, words] of Object.entries({ setup: done.setupWords, card: done.cardWords, header: done.headerWords })) {
      expect(words, `the ${where} no longer says a hold`).not.toMatch(/slow down|waits its turn|Waiting its turn|isn't fully read/);
    }
    expect((await acquisition()).standing.phase).toBe("complete");
    expect(Date.parse((await acquisition()).standing.last_read_at ?? "")).toBeGreaterThan(Date.parse(lastGood ?? ""));

    // 9. The reading step counts the sources that are read now, and what it counts matches what was read.
    const sources = (await watch(page)).filter((w) => w.account_state === "signed_in");
    expect(sources.map((w) => w.label).sort()).toEqual(["Your calendar", "Your inbox", "Your sent mail"]);
    await main.getByRole("button", { name: "Continue" }).click();
    const shown: string[] = [];
    await expect
      .poll(
        async () => {
          const working = main.locator('[data-reading="working"]');
          if (await working.count()) {
            const text = (await working.innerText().catch(() => "")).replace(/\s+/g, " ");
            shown.push(text);
            const of = /(\d+) of your (\d+) mailboxes and calendars are read/.exec(text);
            if (of) expect(Number(of[2])).toBe(sources.length);
            expect(text).not.toMatch(INTERNAL);
          }
          return await main.getByRole("heading", { level: 2, name: "People" }).count();
        },
        { timeout: 240_000, message: "the first reading moves on to People" },
      )
      .toBe(1);
    const reading = (await setup(page)).reading;
    expect(reading).toMatchObject({ sources: sources.length, read: sources.length });
    // Every item the full read took in is counted, and the count the screen showed while it worked is the one the setup view holds
    // (every older read of the account was over before Continue, so it no longer changes).
    expect(reading.found).toBeGreaterThanOrEqual(inWindow);
    for (const text of shown) {
      const found = /(\d+) items? taken in so far/.exec(text);
      if (found) expect(Number(found[1])).toBe(reading.found);
    }
    expect((await inbox()).items).toBe(first.items + inWindow);

    // 10. People: the step is never empty (S-0667): it says what it waits for, with its time when it waits for the mail service, and
    // then what the look did. This mailbox shows the person writing back to nobody, so of the people the model's answer names
    // none is added and none is asked about (S-1975).
    const offers = main.locator("[data-people-suggestions]");
    const saying = offers.locator("[data-people-look-state]");
    await expect(saying).toBeVisible(LOADED);
    const words = (await saying.innerText()).trim();
    expect(words.length).toBeGreaterThan(0);
    if (/waiting for the mail service/.test(words)) expect(words).toMatch(/\d{1,2}:\d{2}/);
    await expect(offers.locator('[data-people-look-state="looked"], [data-people-look-state="reading_more"]')).toBeVisible({ timeout: 120_000 });
    expect(await offers.innerText()).not.toMatch(INTERNAL);
    await expect(offers.getByRole("checkbox")).toHaveCount(0);
    const onFile = ((await (await page.request.get("api/people", { headers: auth(info) })).json()) as { name: string }[]).map((p) => p.name);
    for (const person of OFFERED) expect(onFile).not.toContain(person.name);
    await visit(page);
    // Nothing was refused, kept nothing, or stopped in setup on the way.
    expect(await main.innerText()).not.toMatch(NOTHING_KEPT);

    // 11. Setup is finished, and Today used, while a read of older mail waits: nothing in either waits for the older mail. The service
    // slows a look further back down again; the person goes through the rest of the walkthrough to its last button and lands on Today.
    await fetch(`${FAKE}/__e2e/slow-down`, { method: "POST", body: JSON.stringify({ ends_before: "2099-12-31", retry_after: RETRY_AFTER }) });
    expect((await page.request.post(`api/watch/${first.id}/look-back`, { headers: auth(info), data: { days: 14 } })).ok()).toBe(true);
    await expect.poll(async () => (await inbox()).older_read?.kind, LOADED).toBe("throttled");
    const goToday = main.getByRole("button", { name: "Go to Today" });
    const dialog = page.getByRole("dialog");
    for (let round = 0; round < 6 && !(await goToday.isVisible()); round++) {
      // The optional steps are passed over as a person does: Skip for now or Continue where it is on.
      await expect(dialog).toHaveCount(0, LOADED);
      const pass = main.getByRole("button", { name: /^(Skip for now|Continue)$/ });
      await expect(pass.or(goToday).first()).toBeVisible(LOADED);
      if (await goToday.isVisible()) break;
      let pressed = false;
      for (const name of ["Skip for now", "Continue"]) {
        const button = main.getByRole("button", { name, exact: true });
        if ((await button.count()) > 0 && (await button.first().isEnabled())) {
          await button.first().click();
          pressed = true;
          break;
        }
      }
      expect(pressed, "a step offers a button to go on").toBe(true);
      // Leaving a step out is asked once, and the person answers it.
      const leave = dialog.getByRole("button", { name: "Leave it out" });
      if (await leave.waitFor({ state: "visible", timeout: 2_000 }).then(() => true, () => false)) await leave.click();
    }
    await goToday.click();
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible(LOADED);
    // Setup is finished for the person (its last button was pressed) while the older read still waits.
    await expect.poll(async () => (await setup(page)).walkthrough.finished, LOADED).toBe(true);
    await expect(page.locator("[data-learning-notice]")).toContainText("isn't fully read", LOADED);
    // Today is usable: a line is settled (Look over what changed since yesterday opens its list, and opening it marks it seen), with
    // the older read still waiting and the notice saying so.
    const changed = page.locator('[data-queue-line="since_yesterday"]');
    const queue = async () => (await (await page.request.get("api/today/queue", { headers: auth(info) })).json()) as { kind: string; count?: number }[];
    const queueKinds = async () => (await queue()).map((l) => l.kind);
    // The seeded known item: the list of what changed since yesterday (a route of its own, built from the same record of changes) holds
    // what the read took in that the person has not seen. Mail set aside is counted on Handled for you, so the line is for the others:
    // the calendar read made one to-do (undated, which a batch for dates holds but does not take away from this line). The line
    // is required, with exactly that count, so a server that wrongly drops the item fails here instead of passing through an empty
    // branch.
    const unseenChanges = async () =>
      ((await (await page.request.get("api/since-yesterday", { headers: auth(info) })).json()) as { entries: { ref: string; act: string; seen: boolean; title: string; record: { kind: string } | null }[] }).entries.filter((e) => !e.seen && e.act !== "set_aside");
    const known = await unseenChanges();
    expect(known.length, "the calendar read's to-do is an unseen change that is not set-aside mail").toBeGreaterThan(0);
    expect(known.every((e) => e.act === "added" && e.record?.kind === "action")).toBe(true);
    const line = (await queue()).find((l) => l.kind === "since_yesterday");
    expect(line, "Today holds the since-yesterday line for the known unseen change").toBeDefined();
    expect(line!.count).toBe(known.length);
    await expect(changed).toBeVisible(LOADED);
    // The lines by their keys: the older read is still going and may add lines of its own meanwhile, so the check is that none the
    // person had is gone or changed under them, never that the count stays what it was.
    const lineKeys = () => page.locator("[data-queue-line][data-line-key]").evaluateAll((els) => els.map((e) => e.getAttribute("data-line-key") ?? ""));
    const before = await lineKeys();
    await changed.getByRole("button", { name: "Look over", exact: true }).click();
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible(LOADED);
    await page.evaluate(() => void (window.location.hash = "today"));
    // Opening the list marks it seen, which the server's queue says by no longer holding the line: that is what the screen's "Settled
    // elsewhere" waits for, so the wait is on the queue and not on how long a busy machine takes to draw it.
    await expect.poll(async () => (await queueKinds()).includes("since_yesterday"), { timeout: 180_000, intervals: SELDOM }).toBe(false);
    const stillUnseen = (await unseenChanges()).map((e) => e.ref);
    expect(known.filter((e) => stillUnseen.includes(e.ref)), "opening the list marked the known change seen").toEqual([]);
    // The line is settled: it says so and leaves when the person moves on, and the rest of Today is as it was.
    await expect(changed).toContainText("Settled elsewhere", { timeout: 180_000 });
    const after = await lineKeys();
    expect(before.filter((key) => !after.includes(key)), "a line the person had is gone from Today").toEqual([]);
    expect((await inbox()).older_read ?? "none").not.toBe("none");
    expect(["held", "reading", "finding"]).toContain((await learning()).state);
    await expect(page.locator("[data-learning-notice]")).toContainText("isn't fully read");
  });
});
