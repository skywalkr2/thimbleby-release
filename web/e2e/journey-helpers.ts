// What every journey checks on each screen the person sees, and how it reaches the made-up services.
import AxeBuilder from "@axe-core/playwright";
import { pickSide } from "./side-pick";
import { expect, type Locator, type Page } from "@playwright/test";
import { choose } from "./choose";

/** Where the fake services answer over plain HTTP (the config sets the ports; the mail and new-start journeys have their own). */
/** How long the first screen after a fresh sign-in may take to show: it loads the setup screens' code, which takes
 * longer while the whole browser suite runs in parallel. */
export const FIRST_SCREEN = { timeout: 15_000 };

export const fakeAddress = (
  variable: "JOURNEY_FAKE_PORT" | "JOURNEY_MAIL_FAKE_PORT" | "JOURNEY_NEW_START_FAKE_PORT"
    | "JOURNEY_EVENING_FAKE_PORT" | "JOURNEY_SETTINGS_FAKE_PORT" | "JOURNEY_FRAME_FAKE_PORT" | "JOURNEY_ROUGH_FAKE_PORT" | "JOURNEY_R2_FAKE_PORT" | "JOURNEY_THREE_FAKE_PORT" | "JOURNEY_RE3_FAKE_PORT" | "JOURNEY_RE4_FAKE_PORT" | "JOURNEY_RE5_FAKE_PORT" | "JOURNEY_NOTHING_FAKE_PORT" | "JOURNEY_WEEK_FAKE_PORT" | "JOURNEY_BACKUP_KEY_FAKE_PORT" | "JOURNEY_SETUP_MAIL_FAKE_PORT" | "JOURNEY_SETUP_TIDY_FAKE_PORT",
  fallback: number,
) =>
  `http://127.0.0.1:${process.env[variable] ?? fallback}`;

export interface Info {
  token: string;
  ai_base_url: string;
  people: string[];
  projects: string[];
  backup_folder: string;
  /** The folder the app calls home: the folder chooser starts there. */
  home: string;
  source_folder: string;
  workspace: string;
  https_base: string;
  project_site?: string;
  install_target?: string;
  /** The computer's own add-ons place, which a journey's add-on must never reach. */
  real_install_target?: string;
  /** Where the app keeps what it prints, when the start-up script was asked to (to count restarts). */
  log?: string;
  /** The app's own log file, where its restarts are written once it runs (the start-up script was asked to keep a log). */
  app_log?: string;
}
export interface Requests {
  total: number;
  smoke: number;
  /** Runs that sorted mail headers, which are counted apart from the work. */
  sorting: number;
  /** Runs of the weekly look at who the person deals with, counted apart from the work. */
  learning: number;
  /** Readings of the week ahead: made at most once a week, after the Start, never counted as work. */
  week: number;
  /** Readings of what the items are about (areas of the person's life) and of the week's goals, counted apart from the work. */
  readings?: number;
  /** What each reading of the week was asked (when, its "Today is" line, whether a return round), shown when the count is wrong. */
  week_runs: unknown[];
  /** Runs that read an item handed in (not account tests, not sorting, not the look). */
  work: number;
  /** What each work request was given to read, in the order asked (the smoke tests of an account are not here). */
  inputs: string[];
}
export interface SignInSeen {
  authorizations: number;
  exchanges: number;
  renewals: number;
  refused: number;
  revoked: number;
  mail_reads: number;
  calendar_reads: number;
  unauthorized: number;
  tokens: number;
  /** The titles a first read hands the assistant (work messages and events within a day of now), the mail the app sets
   * aside by what the service says about it, and what it only notes. */
  recent_items: { mail: string[]; events: string[]; noted: string[]; set_aside: string[] };
  /** With the notice mail on: the subject of a notice written to the person alone, and of a mailing to many. */
  notice?: { alone: string; many: string };
  /** What a quiet first read (the sources a sign-in starts) takes in: the work messages of the last 14 days and every event,
   * the mail the app sets aside by what the service says about it, and what is older than that, which it only notes. */
  intake_items: {
    mail: string[];
    events: string[];
    /** The taken-in mail and events that hold something to look over: what a source's review line on Today counts. */
    mail_to_check: string[];
    events_to_check: string[];
    noted: string[];
    set_aside: string[];
    sent: string[];
    /** The sent mail that holds something to look over: what the sent-mail source's review line counts. */
    sent_to_check: string[];
  };
}

/** What the add-on's channel asked the made-up mail service to change and take back, the folders and labels it lists (ids that
 * differ from their names), the scopes the live tokens hold and the messages the service has. */
export interface MailActsSeen {
  acts: { attempt: string; action: string; messages: string[]; folder: string | null; label: string | null; id: string }[];
  undone: { id: string; action: string }[];
  folders: { id: string; name: string; kind: "folder" | "label" }[];
  granted: string[];
  messages: { id: string; subject: string }[];
}

/** Marks a test's own read as one nobody is waiting for, as the page marks its own: a read a person waits for holds the assistant's
 * work for a moment, so a test that asks again and again without the mark holds up the very work it waits for. */
export const ASIDE = { "X-Thimbleby-Read": "background" };

/** Waits until the assistant is working on nothing and has nothing to take next, so what is counted next is not still being filed. A
 * request that waits for a set time (a correction learned from with the next batch) is left out: it does nothing until then. */
export async function nothingInHand(page: Page, timeout = 60_000): Promise<void> {
  const inHand = async () => (await (await page.request.get("__e2e/in-hand", { headers: ASIDE })).json()) as string[];
  await expect.poll(inHand, { timeout, message: "the assistant has nothing in hand" }).toEqual([]);
}

/** Collects what the browser reports as wrong while a journey runs; a journey ends by checking the list is empty. */
export function collectProblems(page: Page, problems: string[]) {
  page.on("console", (msg) => {
    if (msg.type() === "error") problems.push(msg.text());
  });
  page.on("pageerror", (err) => problems.push(String(err)));
}

export async function checkAccessibility(page: Page) {
  // The header sticks to the top, so what it covers depends on the scroll position; check from the top.
  await page.evaluate(() => window.scrollTo(0, 0));
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  const found = results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
  expect(found).toEqual([]);
}

/** What the person reads on the page: its text plus the words in its fields' placeholders, titles and labels. */
export async function readScreen(page: Page): Promise<string> {
  return page.evaluate(() => {
    const words = [document.body.innerText];
    for (const el of Array.from(document.querySelectorAll("[placeholder],[title],[aria-label]"))) {
      for (const name of ["placeholder", "title", "aria-label"]) {
        const value = el.getAttribute(name);
        if (value) words.push(value);
      }
    }
    return words.join("\n");
  });
}

/** After a restart the notice says "Restarted" as soon as the new start answers, but the page's data is refreshed only
 * when its event stream has connected again. Waits for the header's status to leave offline, connecting, checking, opening and restarting,
 * which is the state the next step needs: the page holds what the new start holds. */
export async function connectedAgain(page: Page) {
  await expect(page.getByRole("button", { name: /^App status: (?!Offline|Connecting|Restarting|Checking|Opening|Getting your day ready)/ })).toBeVisible({
    timeout: 90_000,
  });
}

/** A fresh start opens on the first screen (a short welcome above the name and time zone), which has its step list and no
 * button to press first. Waits until the screen shows its step list, so the page is read after it has drawn. */
export async function pressStart(page: Page) {
  const steps = page.getByRole("navigation", { name: "Setup steps" }).or(page.getByRole("button", { name: "Steps", exact: true }));
  await steps.first().waitFor({ state: "visible", timeout: 20_000 }).catch(() => undefined);
}

/** The look back over the mail starts on Today, not in setup: the first Start (or each source's own) is pressed there, with
 * its cost shown on the line. Presses every such line until none is left. */
export async function startOnToday(page: Page) {
  const lines = page.locator('[data-queue-line="first_go"], [data-queue-line="intake_go"]');
  // The first go is given in setup, so only a source's own go (an intake above the amount to confirm) is a line here; a read
  // under it starts by itself and there is nothing to press.
  const appeared = await lines.first().waitFor({ state: "visible", timeout: 30_000 }).then(() => true, () => false);
  if (!appeared) return;
  for (let round = 0; round < 6 && (await lines.count()) > 0; round++) {
    const before = await lines.count();
    await lines.first().getByRole("button", { name: "Start", exact: true }).click();
    await expect(lines).not.toHaveCount(before, { timeout: 30_000 });
  }
  await expect(lines).toHaveCount(0, { timeout: 30_000 });
}

/** What the assistant did (design 7.20), the first list of its screen: one row for each thing that came in or that the person
 * asked for, which opens into every step. Nothing in it waits for an approval and none of it is a line of Today. */
export async function openWork(page: Page): Promise<Locator> {
  await openView(page, "Taken care of");
  // The screen opens on the list that holds the rows that are new (S-1059), so the person chooses this one.
  await page.getByRole("group", { name: "Which list" }).getByRole("button", { name: /^What .+ did/ }).click();
  return page.locator("[data-handled-work] [data-standing]");
}

/** How many rows of that list came from one source, as the server lists them. */
export async function workFrom(page: Page, source: string): Promise<number> {
  const found = (await (await page.request.get("api/handled/work?q=")).json()) as { days: Array<{ items: Array<{ source: string }> }> };
  return found.days.flatMap((d) => d.items).filter((row) => row.source.toLowerCase() === source.toLowerCase()).length;
}

/** Nothing on the screen asks the person to approve what was done. "Keep it" and "Keep it open" are the No of a question about
 * one thing ("Close it?"), which is an answer and not an approval. */
export async function nothingToApprove(page: Page) {
  await expect(page.getByRole("button", { name: /^(Keep( all.*| \d+.*| the \d+.*|:.*)?|Looks good|All looks good)$/ })).toHaveCount(0);
  await expect(page.getByText(/waiting for your OK/i)).toHaveCount(0);
}

/** On a phone the step list is behind a Steps button; open it so a step can be chosen. Nothing happens on a wider window. */
export async function showSteps(page: Page) {
  const button = page.getByRole("button", { name: "Steps", exact: true });
  if ((await button.isVisible()) && (await button.getAttribute("aria-expanded")) === "false") await button.click();
}

/** A screen the person sees: it names no settings file, secret reference or command, and passes the accessibility checks. */
export async function visit(page: Page) {
  // Web addresses the person typed (a catalog's, say) are theirs to see whole; file names of the app's own are not.
  const text = (await readScreen(page)).replace(/https?:\/\/\S+/g, "");
  expect(text).not.toMatch(/\.ya?ml\b/i);
  expect(text).not.toMatch(/\benv:/);
  expect(text).not.toMatch(/\bfile:\//);
  expect(text).not.toMatch(/\bcockpit /);
  await checkAccessibility(page);
}

export const setupStep = (page: Page, name: string) => page.getByLabel(name, { exact: true });

/** Puts away the toasts on screen, as a person does before moving on. A toast can be replaced by a newer one while it is
 * being clicked (on a busy machine, between finding its button and clicking it), so each click finds and presses the
 * button in one step on the page, and the toasts are looked at again until none is left. */
export async function dismissToasts(page: Page) {
  const region = page.getByRole("region", { name: "Notifications" });
  const dismiss = region.getByRole("button", { name: "Dismiss" });
  await expect(async () => {
    await region.evaluateAll((regions) => {
      const buttons = regions.flatMap((r) => Array.from(r.querySelectorAll<HTMLButtonElement>('button[aria-label="Dismiss"]')));
      buttons.at(-1)?.click();
    });
    expect(await dismiss.count()).toBe(0);
  }).toPass({ intervals: [100, 250, 500], timeout: 30_000 });
}

/** The Settings section list, opened when it is shut: on a phone the sections are behind one "Section: …" line. */
export async function settingsSections(page: Page) {
  const nav = page.getByRole("navigation", { name: "Settings sections" });
  await nav.waitFor({ timeout: 20_000 });
  const fold = page.locator("details.settings-picker");
  if ((await fold.count()) > 0 && !(await fold.evaluate((d) => (d as HTMLDetailsElement).open))) await fold.locator("summary").click();
  return page.getByRole("navigation", { name: "Settings sections" });
}

/** Opens a view from the sidebar, or on a phone from the bottom bar's sheets. */
async function openViewEntry(page: Page, label: string) {
  await dismissToasts(page);
  // Connections and Add-ons are sections of Settings, reached from its side bar and not from the side menu.
  if (label === "Connections" || label === "Add-ons") {
    await openView(page, "Settings");
    await (await settingsSections(page)).getByRole("link", { name: label, exact: true }).click();
    // Every Settings page sits in one frame titled Settings, with the page's own name as its section heading.
    await expect(page.getByRole("heading", { level: 2, name: label, exact: true })).toBeVisible();
    return;
  }
  const nav = page.getByRole("navigation", { name: "Views" });
  // On a phone To-dos is a tab of the bar under its short name; every other view is in the More sheet.
  // What changed, Since yesterday and Handled for you are tabs of one screen, one menu entry ("What <assistant> did").
  const didTab = ["What changed", "Since yesterday", "Taken care of"].includes(label) ? label : null;
  const name = didTab ? /^What .+ did/ : label === "Knowledge" ? /^What .+ has learned/ : new RegExp(`^${label === "To-dos and questions" ? "To-dos" : label}`);
  const link = nav.getByRole("link", { name });
  if (await link.count()) {
    await link.click();
    // The address changes, then the view with it: wait for the entry to say it is the current one.
    await expect(link).toHaveAttribute("aria-current", "page");
    return;
  }
  for (const sheet of ["More"]) {
    await nav.getByRole("button", { name: sheet }).click();
    const inSheet = page.getByRole("dialog", { name: sheet }).getByRole("link", { name });
    if (await inSheet.count()) {
      await inSheet.click();
      return;
    }
    await page.keyboard.press("Escape");
  }
  throw new Error(`No view is named ${label}`);
}

/** The widths a setup step is checked at: two phones, a tablet and a desktop. */
export const STEP_WIDTHS = [320, 390, 768, 1280];

/** Every place a screen is wider than the window at each width: the page itself scrolling sideways, or an element ending
 *  past the window inside a parent that does not. The window goes back to its size afterwards. */
export async function widerThanWindow(page: Page, label: string): Promise<string[]> {
  const before = page.viewportSize() ?? { width: 1280, height: 900 };
  const found: string[] = [];
  for (const width of STEP_WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    // Measured once the screen has what it loads, never while its loading rows are shown.
    await expect(page.locator("main [data-skeleton]")).toHaveCount(0, { timeout: 20_000 });
    // The page switches to its phone layout in response to the resize: let that frame be drawn before measuring.
    await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(() => done())))));
    const out = await page.evaluate(() => {
      const limit = document.documentElement.clientWidth;
      const cut: string[] = [];
      // What sits inside a box that scrolls sideways within the window (a phone's one row of tabs) does not widen the page.
      const inScroller = (el: Element, limit: number): boolean => {
        for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
            const ox = getComputedStyle(p).overflowX;
            if ((ox === "auto" || ox === "scroll") && p.getBoundingClientRect().right <= limit + 1) return true;
          }
          return false;
        };
      for (const el of Array.from(document.querySelectorAll("main *"))) {
        const box = el.getBoundingClientRect();
        if (box.width > 0 && box.height > 0 && box.right > limit + 1 && getComputedStyle(el).position !== "fixed" && !inScroller(el, limit) && !Array.from(el.children).some((c) => c.getBoundingClientRect().right > limit + 1)) {
          cut.push(`${el.tagName.toLowerCase()}.${String(el.className).split(" ")[0]} reaches ${Math.round(box.right)} (width ${Math.round(box.width)}, ${(el.textContent ?? "").trim().slice(0, 30)})`);
        }
      }
      return { limit, page: document.documentElement.scrollWidth, body: document.body.scrollWidth, cut: cut.slice(0, 5) };
    });
    if (out.page > out.limit || out.body > out.limit || out.cut.length > 0) found.push(`${label} at ${width}: ${JSON.stringify(out)}`);
  }
  await page.setViewportSize(before);
  return found;
}

/** Waits until the screen draws as many of the given kinds of Today line as the server holds. A mismatch fails with both
 * lists (the server's kind and key, the screen's data-queue-line and key) and whether the queue is holding new lines behind
 * its "Show N new" button, so the line that is missing is named. */
export async function expectQueueShows(page: Page, kinds: string[], { atLeast = 0, timeout = 20_000 }: { atLeast?: number; timeout?: number } = {}): Promise<void> {
  const selector = kinds.map((kind) => `[data-queue-line="${kind}"]`).join(", ");
  const served = async () => {
    const lines: Array<{ kind: string; key: string }> = await (await page.request.get("api/today/queue")).json();
    return lines.filter((line) => kinds.includes(line.kind));
  };
  const drawn = () =>
    page.locator(selector).evaluateAll((els) => els.map((el) => ({ kind: el.getAttribute("data-queue-line"), key: el.getAttribute("data-line-key") })));
  const deadline = Date.now() + timeout;
  let api = await served();
  let screen = await drawn();
  const settled = () => screen.length === api.length && api.length >= atLeast;
  while (!settled() && Date.now() < deadline) {
    await page.waitForTimeout(250);
    api = await served();
    screen = await drawn();
  }
  if (settled()) return;
  const waiting = await page.getByRole("button", { name: /^Show \d+ new items?$/ }).allInnerTexts();
  const list = (items: Array<{ kind: string | null; key: string | null }>) => (items.length ? items.map((i) => `${i.kind} ${i.key}`).join("; ") : "none");
  const missing = api.filter((a) => !screen.some((s) => s.key === a.key));
  throw new Error(
    `Today's screen shows ${screen.length} of the ${api.length} lines (${kinds.join(", ")}) the server returns (at least ${atLeast} expected) after ${timeout} ms.\n` +
      `server: ${list(api)}\nscreen: ${list(screen)}\nnot on screen: ${list(missing)}\n` +
      `"Show N new" button: ${waiting.length ? waiting.join(", ") : "absent"}`,
  );
}

/** Picks Personal in the side filter when the workspace has sides, so a quick add has a place and adds at once. A test
 * on a shared server can't know whether an earlier test turned a side on, so it asks the server, then waits for the
 * filter that answer means. */
export async function pickPersonalIfSides(page: Page): Promise<void> {
  const origin = new URL(page.url()).origin;
  const base = new URL(page.url()).pathname.replace(/\/$/, "");
  const answer = await page.request.get(`${origin}${base}/api/setup/business?token=e2e-token`);
  const sides = answer.ok() ? ((await answer.json()) as { sides?: unknown[] }).sides ?? [] : [];
  if (!sides.length) return;
  await pickSide(page, "Personal");
}


/** Picks a folder the way a person does: opens "Choose a folder" in `scope`, starts from the home folder, opens each folder of
 * `way` in turn and uses the one shown. The box itself takes no typing, so a path is never filled in. */
export async function pickFolder(page: Page, scope: Locator, way: string[]) {
  await scope.getByRole("button", { name: "Choose a folder" }).click();
  const dialog = page.getByRole("dialog", { name: "Choose a folder" });
  const trail = dialog.getByRole("navigation", { name: "Where you are" });
  await expect(trail).toBeVisible({ timeout: 15_000 });
  // A list that opens where the folder already chosen is starts again from the home folder: its step of the way, or (from
  // another drive) This computer, the first step, and the home folder listed there.
  const home = trail.getByRole("button", { name: "Your home folder" });
  if (await home.isVisible().catch(() => false)) await home.click();
  else if (!(await trail.getByText("Your home folder").isVisible().catch(() => false))) {
    await trail.getByRole("button", { name: "This computer" }).click();
    await dialog.getByRole("list", { name: "Your home folder and other drives" }).getByRole("button", { name: "Your home folder" }).click();
  }
  await expect(trail.getByText("Your home folder")).toHaveAttribute("aria-current", "location");
  for (const name of way) await dialog.getByRole("button", { name, exact: true }).click();
  await dialog.getByRole("button", { name: "Use this folder" }).click();
  await expect(dialog).toHaveCount(0);
}

/** Leaves the screen's step out the way a person does: the button, then the confirmation that says what that gives up. People is
 * the one step left out in the press itself, with nothing asked. */
export async function leaveOut(page: Page, main: Locator) {
  const people = await main.getByRole("heading", { level: 2, name: "People", exact: true }).isVisible();
  // With people already added (the assistant adds those the person writes to), the step's button is Continue.
  await main.getByRole("button", { name: people ? /^(Skip for now|Continue)$/ : "Skip for now" }).click();
  if (people) return;
  await page.getByRole("dialog").getByRole("button", { name: "Leave it out" }).click();
}

/** Leaves the setup walkthrough for Today by the address that names Today: setup has no Finish later, and no way out as a whole. */
export async function toToday(page: Page) {
  await page.evaluate(() => {
    window.location.hash = "#today";
  });
}

/** After an account is added and checked, Continue saves it and stays on the AI step, where the assistant is turned on (the
 * first go); this turns it on, then Continue goes on to the next screen. */
export async function turnOnAndGoOn(main: Locator) {
  await main.getByRole("button", { name: "Turn on" }).click();
  // Turning on is a request to the server and its answer is what says it is on: the wait ends the moment the line is there, and is
  // as long as a screen's first draw under load, never the default five seconds.
  await expect(main.getByText(/ is on\.$/)).toBeVisible(FIRST_SCREEN);
  // The Continue that saved the account may still be reading the screen again (its button is busy and ignores a press), so the press that
  // goes on waits for that to end.
  const goOn = main.getByRole("button", { name: "Continue" });
  await expect(goOn).not.toHaveAttribute("aria-busy", "true", FIRST_SCREEN);
  await goOn.click();
}

/** While the brief under it is still to read, a long list on Today shows its first lines and "Show N more": pressed, every line shows.
 * Nothing is pressed when every line already does. */
export async function showEveryLine(page: Page): Promise<void> {
  await expect(page.locator("[data-queue-line]").first()).toBeVisible(FIRST_SCREEN);
  const more = page.locator('[data-queue-list] [data-group-more="all"][aria-expanded="false"]');
  // The button is also there while the brief is being asked for, and goes by itself when there is none to read.
  await expect(async () => {
    if ((await more.count()) > 0) await more.click({ timeout: 2_000 });
    expect(await more.count()).toBe(0);
  }).toPass(FIRST_SCREEN);
}

/** Opens Came in, which is one line on Today until it is pressed, and gives its card. */
export async function openCameIn(page: Page): Promise<Locator> {
  const card = page.getByRole("region", { name: "Came in" });
  const line = card.getByRole("button", { name: /^Came in/ });
  await expect(line).toBeVisible(FIRST_SCREEN);
  if ((await line.getAttribute("aria-expanded")) !== "true") await line.click();
  await expect(line).toHaveAttribute("aria-expanded", "true");
  return card;
}

/** Opens the page of the briefing Today's brief is the short form of, from the brief's own menu. */
export async function openFullBriefing(page: Page): Promise<void> {
  await page.locator("[data-brief]").getByRole("button", { name: /^More actions for/ }).click();
  await page.getByRole("menuitem", { name: "Open the full briefing" }).click();
}

/** Opens a What changed card's "What <assistant> did (N)" fold, where the list of what it did is, when it is closed. */
export async function openFold(card: Locator): Promise<void> {
  // A change's items are read when it is opened, so the fold is there only once they have come.
  await expect(card.locator('[aria-busy="true"]')).toHaveCount(0);
  const fold = card.getByRole("button", { name: /^What .+ did \(\d+\)$/ }).first();
  if ((await fold.count()) > 0 && (await fold.getAttribute("aria-expanded")) !== "true") await fold.click();
}

/** Continue on the Backups step. With no backup key set the app makes one, shows it once and Continue becomes "I've saved it":
 * the key is read from the screen, then saved as a person would, which makes the first (locked) copy. Returns the key shown, or
 * null when one was already set and nothing was shown. */
export async function continueBackups(main: Locator): Promise<string | null> {
  await main.getByRole("button", { name: "Continue" }).click();
  const saved = main.getByRole("button", { name: "I've saved it" });
  await expect(saved).toBeVisible({ timeout: 30_000 });
  const key = await main.locator("[data-made-key] input").inputValue();
  await saved.click();
  return key;
}

/** Answers the Mail step's "Read in full from" question the way a person who wants the last week read does: for every account
 * that still asks it, picks the reach and presses its button, then waits for each question to go. Older mail is not read before
 * this answer, so a journey that needs the first window read answers here before it presses Continue. */
export async function answerHowFarBack(main: Locator, reach = "1 week"): Promise<void> {
  const questions = main.locator("[data-full-read]");
  await expect(questions.first()).toBeVisible({ timeout: 60_000 });
  const accounts = (await questions.evaluateAll((els) => els.map((el) => el.getAttribute("data-account") ?? ""))).filter(Boolean);
  for (const account of accounts) {
    const one = main.locator(`[data-full-read][data-account="${account}"]`);
    const pick = one.getByRole("combobox");
    await expect(pick).toBeVisible({ timeout: 60_000 });
    await choose(pick, reach);
    await one.getByRole("button", { name: "Read it" }).click();
    await expect(one).toHaveCount(0, { timeout: 120_000 });
  }
}

/** Opens a view; the three tabs of "What <assistant> did" open the entry and then the tab. */
export async function openView(page: Page, label: string) {
  await openViewEntry(page, label);
  if (["Since yesterday", "Taken care of"].includes(label)) {
    await page.getByRole("group", { name: /^What .+ did, by view$/ }).getByRole("button", { name: new RegExp(`^${label}`) }).click();
  }
}

/** Opens the form that adds a person from People: beside sides the header's one Add menu (Person), else the plain "Add a person" button. */
export async function openAddPerson(page: Page): Promise<void> {
  const button = page.getByRole("button", { name: /^Add( a person)?$/ }).first();
  await button.waitFor();
  const menu = ((await button.textContent()) ?? "").trim() === "Add";
  await button.click();
  if (menu) await page.getByRole("menuitem", { name: "Person", exact: true }).click();
}

/** Posts to one of the made-up services' own helper routes. */
export const postTo = (fake: string) => async (path: string, body: object) => {
  const sent = await fetch(`${fake}/__e2e/${path}`, { method: "POST", body: JSON.stringify(body) });
  expect(sent.ok).toBe(true);
};

/** Setup, walked once with the few answers it asks: a name, the job when one is given, an AI account, a mailbox and a backup
 * folder. It ends on Today with the first read under way. */
export async function setUpWithMail(page: Page, made: Info, job?: string) {
  const LOADED = { timeout: 60_000 };
  await page.goto(`?token=${made.token}`);
  await expect(page.getByRole("heading", { level: 2, name: "You", exact: true })).toBeVisible(LOADED);
  await pressStart(page);
  const main = page.locator("main#main");
  await main.getByLabel("Your full name").fill(made.people[0]);
  await main.getByRole("button", { name: "Continue" }).click();
  await expect(main.getByRole("heading", { level: 2, name: "What it's for" })).toBeVisible(LOADED);
  if (job) {
    await main.getByRole("checkbox", { name: "A job" }).check();
    await main.getByRole("textbox", { name: "What is your employer called?" }).fill(job);
  }
  await main.getByRole("button", { name: "Continue" }).click();
  await expect(main.getByRole("heading", { level: 2, name: "Your AI account" })).toBeVisible(LOADED);
  await main.getByRole("radio", { name: /Something else/ }).check();
  await main.getByRole("button", { name: /^Another service/ }).click();
  await main.getByLabel(/^Another service/).click();
  await main.locator("#ai-key").fill("a-made-up-key");
  await main.getByRole("textbox", { name: "Service address" }).fill(made.ai_base_url);
  await main.getByRole("textbox", { name: "Service address" }).blur();
  await expect(main.getByText("Works. The check passed.")).toBeVisible(LOADED);
  await main.getByRole("radio", { name: /^Yes/ }).check();
  await main.getByRole("button", { name: "Continue" }).click();
  await turnOnAndGoOn(main);
  await expect(main.getByRole("heading", { level: 2, name: "Mail and calendar" })).toBeVisible(LOADED);
  const button = main.locator('[data-service="journey-mail"]').getByRole("button", { name: "Sign in to Example mail", exact: true });
  const [popup] = await Promise.all([page.waitForEvent("popup"), button.click()]);
  await popup.waitForEvent("close", { timeout: 30_000 }).catch(() => undefined);
  await expect(main.locator("[data-mail-result]")).toContainText("Example mail is connected.", LOADED);
  // One mailbox for the whole of life, so which side a message is for isn't known from where it came in.
  if (job) await main.getByRole("group", { name: "What is this account for?" }).getByRole("radio", { name: "Both" }).check();
  await answerHowFarBack(main);
  await main.getByRole("button", { name: "Continue" }).click();
  await expect(main.getByRole("heading", { level: 2, name: "People" })).toBeVisible({ timeout: 120_000 });
  await leaveOut(page, main);
  await expect(main.getByRole("heading", { level: 2, name: "Backups" })).toBeVisible(LOADED);
  await pickFolder(page, main, ["offsite"]);
  await expect(main.getByText(/That folder works/)).toBeVisible(LOADED);
  await continueBackups(main);
  await expect(main.getByRole("heading", { level: 2, name: "You're set." })).toBeVisible(LOADED);
  await main.getByRole("button", { name: "Go to Today" }).click();
  await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeVisible(LOADED);
  await startOnToday(page);
}

/** Something came in and was worked through, handed in here so that what the assistant did has a row whatever ran before. */
export async function handOneIn(page: Page): Promise<void> {
  const read = { "X-Thimbleby-Read": "background" };
  const cases = (await (await page.request.get("__e2e/cases", { headers: read })).json()) as Array<{ pasted?: string; stub_answer?: { ops: Array<{ op: string }> } }>;
  const one = cases.find((c) => c.pasted && c.stub_answer?.ops.some((o) => o.op === "action.add"))!;
  const handed = await page.request.post("api/handin", { headers: read, data: { pasted: `${one.pasted}\n\nReference ${Date.now()}`, note: "" } });
  const { request } = (await handed.json()) as { request: string };
  const listed = async () => (await (await page.request.get("api/handled/work?q=", { headers: read })).text()).includes(`"${request}"`);
  await expect.poll(listed, { timeout: 60_000 }).toBe(true);
}
