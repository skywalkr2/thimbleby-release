// Every main screen, and the panes that open over them, pass the accessibility checks in light and dark at four widths
// (design 7.11, 7.12, 7.13). The checks run from the top of the page; none is run on a screen that is still loading.
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen, screenReady } from "./open-screen";

/** Opens Ask the way a person does: whatever is open (Ask from an earlier width) is closed first, then the header's search
 * field (on a phone, the bar's Search button first) and its Ask row. */
async function openAsk(page: Page) {
  const open = page.getByRole("dialog").or(page.getByRole("complementary", { name: /^Ask / }));
  for (let i = 0; i < 3 && (await open.count()) > 0; i++) await page.keyboard.press("Escape");
  await expect(open).toHaveCount(0);
  // The header as it is drawn at the window's own width, a frame after a change of it.
  await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
  const field = page.getByRole("banner").getByRole("searchbox");
  const phone = page.getByRole("button", { name: "Search", exact: true }).first();
  await expect(field.or(phone)).toBeVisible();
  if (!(await field.isVisible())) await phone.click();
  await page.getByRole("searchbox").first().click();
  await page.getByRole("list", { name: "Results" }).getByRole("button", { name: /^Ask / }).click();
}

const WIDTHS = [390, 1024, 1440, 1920];
const HEIGHT = 900;

async function signIn(page: Page) {
  await openScreen(page);
}

async function expectNoViolations(page: Page) {
  await page.evaluate(() => window.scrollTo(0, 0));
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  const found = results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
  expect(found).toEqual([]);
}

/** Opens a screen by its address and waits for the app's ready mark, so its heading shows and no skeleton is left. */
async function open(page: Page, hash: string) {
  await page.evaluate((h) => {
    window.location.hash = h;
  }, hash);
  await expect(page).toHaveURL(new RegExp(`#${hash}$`));
  await screenReady(page);
  await expect(page.locator("main [data-skeleton]")).toHaveCount(0);
}

// Today and the walkthrough are checked in the shell spec; these are the other main screens.
const SCREENS = [
  { name: "What changed", hash: "work/changed" },
  { name: "Since yesterday", hash: "work/since" },
  { name: "Taken care of", hash: "work/handled" },
  { name: "Follow-ups", hash: "work/followups" },
  { name: "Stages", hash: "work/stages" },
  { name: "Projects", hash: "records/projects" },
  { name: "People", hash: "records/people" },
  { name: "Files", hash: "records/files" },
  { name: "Notes", hash: "records/notes" },
  { name: "Knowledge", hash: "records/knowledge" },
  { name: "Connections", hash: "settings/connections" },
  { name: "Add-ons", hash: "settings/addons" },
  { name: "Settings", hash: "settings" },
  { name: "Settings, Notices", hash: "settings/today" },
  { name: "Settings, Quick links", hash: "settings/links" },
  { name: "Quality", hash: "quality" },
  { name: "Handover", hash: "handover" },
];

for (const scheme of ["light", "dark"] as const) {
  test.describe(`${scheme} screens`, () => {
    for (const screen of SCREENS) {
      test(`${screen.name} passes the accessibility checks in ${scheme} at four widths, with no sideways scrolling`, async ({ page }) => {
        await page.emulateMedia({ colorScheme: scheme });
        await signIn(page);
        for (const width of WIDTHS) {
          await page.setViewportSize({ width, height: HEIGHT });
          await open(page, screen.hash);
          await expect(page.locator("html")).toHaveCSS("color-scheme", scheme);
          await expectNoViolations(page);
          expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
        }
      });
    }

    test(`Settings' pages with their More settings open, and every topic of Advanced open, pass in ${scheme} at four widths`, async ({ page }) => {
      test.setTimeout(180_000);
      await page.emulateMedia({ colorScheme: scheme });
      await signIn(page);
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: HEIGHT });
        for (const hash of ["settings/ai", "settings/today", "settings/appearance", "settings/backups"]) {
          await open(page, hash);
          await page.locator("details.more-settings > summary").click();
          await expect(page.locator("details.more-settings")).toHaveAttribute("open", "");
          await expectNoViolations(page);
          expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), hash).toBeLessThanOrEqual(0);
        }
        // The money boxes read as currency with two decimals.
        await open(page, "settings/ai");
        await expect(page.getByRole("textbox", { name: "Most to spend in a day" })).toHaveValue(/^\$\d[\d,]*\.\d{2}$/);
        await open(page, "settings/advanced");
        const toggles = page.locator(".settings-topic .topic-toggle");
        for (let n = 0; n < (await toggles.count()); n += 1) {
          if ((await toggles.nth(n).getAttribute("aria-expanded")) !== "true") await toggles.nth(n).click();
        }
        await expectNoViolations(page);
        expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
      }
    });

    test(`the stages board, with a card's menu open, passes in ${scheme} at four widths`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await signIn(page);
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: HEIGHT });
        await open(page, "work/stages");
        // A phone starts with the list; the board is one switch away.
        await page.getByRole("radio", { name: "Board" }).check();
        await expect(page.getByRole("group", { name: /, by stage$/ }).first()).toBeVisible();
        await expectNoViolations(page);
        await page.getByRole("button", { name: /^More actions for / }).first().click();
        await expect(page.getByRole("menu")).toBeVisible();
        await expectNoViolations(page);
        await page.keyboard.press("Escape");
      }
    });

    test(`Hand something in, as a drawer, passes in ${scheme} at four widths`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await signIn(page);
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: HEIGHT });
        await open(page, "today");
        await page.getByRole("button", { name: "Hand something in" }).first().click();
        const drawer = page.getByRole("dialog", { name: "Hand something in" });
        await expect(drawer).toBeVisible();
        await expectNoViolations(page);
        await page.keyboard.press("Escape");
        await expect(drawer).toHaveCount(0);
      }
    });

    test(`Ask, as a dialog or a pane, passes in ${scheme} at four widths`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await signIn(page);
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: HEIGHT });
        await open(page, "today");
        await openAsk(page);
        // A pane from 1024px, a dialog below it.
        const asking = width >= 1024 ? page.getByRole("complementary", { name: /^Ask / }) : page.getByRole("dialog", { name: /^Ask / });
        await expect(asking).toBeVisible();
        // The cursor lands in the question once Ask has drawn; Escape closes the pane only from inside it, as a person's does.
        await expect(asking.getByLabel("Your question")).toBeFocused();
        await expectNoViolations(page);
        await page.keyboard.press("Escape");
        await expect(asking).toHaveCount(0);
      }
    });
  });
}

// Day mode (UI/UX review F7) and one filled button a screen (VP04): a row's action is tonal or an outline, so a screen's own content draws
// at most one filled button (its primary); "Hand something in" is in the header and is the outline weight, so it never competes with it.
// A filled button is one drawn in the accent color itself. The shared-rules spec counts them over the whole viewport on six screens.
/** How many buttons in the main content are filled with the accent color. */
async function filledButtons(page: Page): Promise<number> {
  return page.evaluate(() => {
    const probe = document.createElement("span");
    probe.style.backgroundColor = "var(--accent)";
    document.body.append(probe);
    const accent = getComputedStyle(probe).backgroundColor;
    probe.remove();
    return Array.from(document.querySelectorAll<HTMLElement>("main button")).filter((b) => getComputedStyle(b).backgroundColor === accent && b.getBoundingClientRect().width > 0).length;
  });
}

test.describe("day mode", () => {
  for (const screen of [{ name: "Today", hash: "today" }, { name: "To-dos and questions", hash: "work/open" }, { name: "Follow-ups", hash: "work/followups" }]) {
    test(`${screen.name} draws at most one filled button in light at 1440px, and the header's Hand something in is the outline weight`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: "light" });
      await signIn(page);
      await page.setViewportSize({ width: 1440, height: HEIGHT });
      await open(page, screen.hash);
      expect(await filledButtons(page)).toBeLessThanOrEqual(1);
      if (screen.hash === "today") {
        const handIn = page.getByRole("banner").getByRole("button", { name: "Hand something in" });
        await expect(handIn).toHaveAttribute("data-weight", "outline");
        await expect(handIn).not.toHaveCSS("background-color", await page.evaluate(() => {
          const probe = document.createElement("span");
          probe.style.backgroundColor = "var(--accent)";
          document.body.append(probe);
          const accent = getComputedStyle(probe).backgroundColor;
          probe.remove();
          return accent;
        }));
      }
    });
  }
});

// To-dos with the chosen to-do's page in the pane beside the list (design 7.13): the pane passes the same checks as the screen.
for (const scheme of ["light", "dark"] as const) {
  test(`To-dos with its detail pane passes the accessibility checks in ${scheme} at 1440px, with no sideways scrolling`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await signIn(page);
    await page.setViewportSize({ width: 1440, height: HEIGHT });
    await open(page, "work/open");
    await expect(page.locator("[data-detail-pane]")).toBeVisible();
    await expect(page.locator("[data-detail-pane] [data-skeleton]")).toHaveCount(0);
    await expectNoViolations(page);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  });
}

// Target sizes (WCAG 2.5.8; check C52): no visible interactive element is smaller than 24 by 24 CSS pixels. A checkbox or
// radio is measured as the element itself (its 18px box is drawn inside a 24px control), never by its label; a link inside a
// sentence is exempt, as the standard says.
/** The visible interactive elements of the page smaller than 24px either way, each named for the report. */
async function smallTargets(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const selector = "a[href], button, input:not([type='hidden']), select, textarea, summary, [role='button'], [role='menuitem'], [role='menuitemcheckbox'], [role='menuitemradio'], [role='tab'], [role='switch']";
    const found: string[] = [];
    for (const el of Array.from(document.querySelectorAll<HTMLElement>(selector))) {
      const style = getComputedStyle(el);
      if (style.visibility === "hidden" || style.display === "none" || el.closest("[hidden], [inert]")) continue;
      const own = el.getBoundingClientRect();
      // Out of the window (the skip link), clipped to nothing (screen-reader-only text) or not drawn.
      if (own.width === 0 || own.height === 0 || own.right <= 0 || own.bottom <= 0 || el.classList.contains("sr")) continue;
      if (style.clip !== "auto" && style.position === "absolute" && own.width <= 1) continue;
      // A link running in a sentence is an inline target.
      if (el.tagName === "A" && style.display === "inline") continue;
      const rect = own;
      if (rect.width < 24 - 0.5 || rect.height < 24 - 0.5) {
        const name = el.getAttribute("aria-label") ?? el.textContent?.trim().slice(0, 30) ?? "";
        found.push(`${el.tagName.toLowerCase()} "${name}" ${Math.round(rect.width)}x${Math.round(rect.height)}`);
      }
    }
    return found;
  });
}

test.describe("target sizes", () => {
  for (const screen of [{ name: "Today", hash: "today" }, ...SCREENS]) {
    test(`${screen.name} has no visible interactive element under 24×24 at 1024, 1440 and 390px`, async ({ page }) => {
      await signIn(page);
      for (const width of [390, 1024, 1440]) {
        await page.setViewportSize({ width, height: HEIGHT });
        await open(page, screen.hash);
        expect(await smallTargets(page), `at ${width}px`).toEqual([]);
      }
    });
  }
});

// A whole-app keyboard walk (S-0121): every screen the menu lists is reached with the keyboard alone (Tab to its entry, Enter),
// the cursor is on the screen's heading when it arrives, and one more Tab reaches a control of the screen itself, never a
// control of the menu or nothing. The list is the menu's own, read from the page, so a screen added to the menu is walked too.
test("every screen in the menu is reached by keyboard alone, opens with the cursor on its heading, and the next Tab reaches a control on the screen", async ({ page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1440, height: HEIGHT });
  await signIn(page);
  const menu = page.getByRole("navigation", { name: "Views" });
  const hrefs = await menu.locator("a[href]").evaluateAll((links) => links.map((a) => (a as HTMLAnchorElement).getAttribute("href") ?? ""));
  expect(hrefs.length).toBeGreaterThan(5);
  const visited: string[] = [];
  for (const href of hrefs) {
    // Each screen is reached from a different one: the page is moved to another screen first when it is on this one, or on
    // no hash at all (the screen the app opens on), so Enter on the entry really opens a screen.
    const at = await page.evaluate(() => location.hash);
    const target = href.replace(/^.*#/, "#");
    if (at === target || at === "" || at === "#") {
      const other = hrefs.find((h) => h.replace(/^.*#/, "#") !== target)!.replace(/^.*#/, "");
      await page.evaluate((h) => {
        window.location.hash = h;
      }, other);
      await expect(page).toHaveURL(new RegExp(`#${other.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&")}$`));
      await screenReady(page);
    }
    // Start from the top of the page, so the keyboard has to find the menu entry as a person's does.
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    let found = false;
    for (let presses = 0; presses < 150 && !found; presses++) {
      await page.keyboard.press("Tab");
      // The menu's own entry: a link of the screen with the same address (the Today rail's "Open the schedule", present once a
      // meeting is on the calendar) is not the entry this walk is about.
      found = await page.evaluate((h) => {
        const at = document.activeElement;
        return at?.getAttribute("href") === h && at.closest('nav[aria-label="Views"]') !== null;
      }, href);
    }
    expect(found, `Tab reaches the menu entry ${href}`).toBe(true);
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(new RegExp(`${href.replace(/^.*#/, "#").replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}$`));
    await screenReady(page);
    await expect(page.locator("main [data-skeleton]")).toHaveCount(0);
    // The cursor is on the screen's heading (a screen of settings has its own section's heading), never in a field.
    await expect
      .poll(() =>
        page.evaluate(() => {
          const at = document.activeElement;
          const main = document.querySelector("main");
          return !!at && !!main && main.contains(at) && (at.tagName === "H1" || at.tagName === "H2");
        }),
        { message: `the cursor is on the heading of ${href}` },
      )
      .toBe(true);
    // One Tab on: a control of the screen. A screen with nothing to operate has none, and then the cursor leaves the screen.
    const hasControl = await page.evaluate(
      () => !!document.querySelector("main a[href], main button:not([disabled]), main input:not([type='hidden']):not([disabled]), main select, main textarea, main [tabindex='0']"),
    );
    if (hasControl) {
      await page.keyboard.press("Tab");
      const inMain = await page.evaluate(() => {
        const at = document.activeElement;
        const main = document.querySelector("main");
        return !!at && !!main && main.contains(at) && at !== main;
      });
      expect(inMain, `the next Tab on ${href} reaches a control of the screen`).toBe(true);
    }
    visited.push(href);
  }
  expect(visited).toEqual(hrefs);
});

// S-1092: a link inside a screen (Today's "Open the schedule") opens the Schedule with the cursor on its heading, also
// when the page reads again during the move: every read is slowed, and the page is told to read again (the window
// regains focus, the tab shows again) while Enter is pressed, and for a moment after.
test("Today's Open the schedule link, by keyboard, puts the cursor on the Schedule's heading while the page reads again", async ({ page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1440, height: HEIGHT });
  await signIn(page);
  const today = ((await (await page.request.get("api/schedule")).json()) as { today: string }).today;
  const made = await page.request.post("api/calendar/meetings", { data: { what: "Keyboard walk meeting", day: today, time: "23:30" } });
  expect(made.ok()).toBe(true);
  // The meeting is taken back once the test ends, pass or fail: a meeting left on the shared server changes what the other
  // specs on it see (S-1091's keyboard walk met one).
  const { changeset } = (await made.json()) as { changeset: string | null };
  try {
    await page.route(/\/api\/.*/, async (route) => {
      if (route.request().method() === "GET") await new Promise((done) => setTimeout(done, 120));
      await route.continue();
    });
    for (let round = 0; round < 3; round++) {
      await openScreen(page, "today");
      const link = page.getByRole("main").getByRole("link", { name: "Open the schedule" });
      await expect(link).toBeVisible();
      await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
      let found = false;
      for (let presses = 0; presses < 200 && !found; presses++) {
        await page.keyboard.press("Tab");
        found = await page.evaluate(() => {
          const at = document.activeElement;
          return at?.getAttribute("aria-label") === "Open the schedule" || at?.textContent?.trim() === "Open the schedule";
        });
      }
      expect(found, "Tab reaches the rail link Open the schedule").toBe(true);
      await page.keyboard.press("Enter");
      for (let again = 0; again < 4; again++) {
        await page.evaluate(() => {
          window.dispatchEvent(new Event("focus"));
          document.dispatchEvent(new Event("visibilitychange"));
        });
      }
      await expect(page).toHaveURL(/#schedule$/);
      await screenReady(page);
      await expect(page.locator("main [data-skeleton]")).toHaveCount(0);
      await expect
        .poll(() => page.evaluate(() => document.activeElement?.tagName + ":" + (document.activeElement?.textContent ?? "").trim().slice(0, 20)), {
          message: `round ${round}: the cursor is on the Schedule's heading`,
        })
        .toBe("H1:Schedule");
      // And it stays there once everything has settled.
      await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
      expect(await page.evaluate(() => document.activeElement?.tagName)).toBe("H1");
    }
  } finally {
    if (changeset) await page.request.post(`api/changesets/${changeset}/undo`, { data: {} });
  }
});
