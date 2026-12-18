// Compact is materially denser (design 7.14, "Density"; S-0922): with one fixture and one window, Compact's repeated rows are 15 to
// 25% shorter than Comfortable's in light and in dark, at least one more complete row fits where the list overflows, a long title
// still shows whole, the keyboard reaches each row's control with a visible focus ring, and a touch screen keeps its 44px targets.
// The queue is served by the test, so the checks are of the density and not of the demo's data; it shares the server of Today's capacity.
import { expect, type Browser, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";

const base = { untrusted: false, unpriced: 0, actions: [] as string[], questions: [] as string[], outcome: {}, count: 1 };
const LONG = "Reconcile the print-run invoice, the proof approvals and the warehouse delivery schedule for the autumn catalogue, then send the signed-off figures to the whole production group";
const decision = (n: number) => ({ ...base, key: `decision:Q-${n}`, group: "decide", kind: "decision", text: n === 0 ? LONG : `Cover finish ${n}: matte or soft-touch?`, question: `Q-${n}` });
// Thirty decisions, so the list overflows the 900px window in every combination.
const lines = Array.from({ length: 30 }, (_, n) => decision(n));
// Pictures only when a capture folder is given (SHOT_DIR, with SHOT_TAG naming before or after); a plain run writes none.
const SHOTS = process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/${process.env.SHOT_TAG ?? "after"}` : null;

type Combo = { theme: "light" | "dark"; density: "comfortable" | "compact" };
const combos: Combo[] = [
  { theme: "light", density: "comfortable" }, { theme: "light", density: "compact" },
  { theme: "dark", density: "comfortable" }, { theme: "dark", density: "compact" },
];

// The choices are set before the page loads: a change after load re-renders, and that run would not be comparable.
async function open(page: Page, { theme, density }: Combo, width = 1440, height = 900) {
  await page.addInitScript(([t, d]) => {
    window.localStorage.setItem("cockpit:theme", t);
    window.localStorage.setItem("cockpit:density", d);
  }, [theme, density]);
  await page.route("**/api/today/queue", (route) => route.fulfill({ json: lines }));
  await page.route("**/api/today/agenda", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/today/learning", (route) => route.fulfill({ json: { active: false, state: "idle", read: 0, of: 0, reason: null, until: null } }));
  await page.setViewportSize({ width, height });
  await openScreen(page, "today");
  await expect(page.locator("[data-queue-line]").first()).toBeVisible();
  // Today shows its first few lines and tucks the rest behind "Show N more": the list that overflows is the opened one.
  const more = page.getByRole("button", { name: /^Show \d+ more/ });
  if (await more.count()) await more.first().click();
  await expect(page.locator("[data-queue-line]")).toHaveCount(30);
  if (density === "compact") await expect(page.locator("html")).toHaveAttribute("data-density", "compact");
  else await expect(page.locator("html")).not.toHaveAttribute("data-density", "compact");
}

// The heights of the repeated rows after the long one (rows 1 to 10 of the same text), and how many rows are whole in the window.
const measure = (page: Page) =>
  page.evaluate(() => {
    const rows = [...document.querySelectorAll<HTMLElement>("[data-queue-line]")].map((r) => r.getBoundingClientRect());
    return {
      heights: rows.slice(1, 11).map((r) => Math.round(r.height * 10) / 10),
      whole: rows.filter((r) => r.top >= 0 && r.bottom <= window.innerHeight).length,
      py: getComputedStyle(document.querySelector("[data-queue-line]")!).paddingTop,
    };
  });
const mean = (a: number[]) => a.reduce((s, x) => s + x, 0) / a.length;

test.describe("Compact density on Today's queue", () => {
  async function rowsAreShorter(browser: Browser, theme: "light" | "dark") {
    const got: Record<string, Awaited<ReturnType<typeof measure>>> = {};
    for (const combo of combos.filter((c) => c.theme === theme)) {
      const context = await browser.newContext();
      const page = await context.newPage();
      await open(page, combo);
      got[combo.density] = await measure(page);
      console.log(`MEASURE ${theme} ${combo.density} ${JSON.stringify(got[combo.density])}`);
      if (SHOTS) await page.screenshot({ path: `${SHOTS}-${theme}-${combo.density}.png` });
      await context.close();
    }
    const shorter = 1 - mean(got.compact.heights) / mean(got.comfortable.heights);
    console.log(`MEASURE ${theme} shorter ${(shorter * 100).toFixed(1)}%`);
    expect(shorter, "Compact rows are at least 15% shorter").toBeGreaterThanOrEqual(0.15);
    expect(shorter, "and no more than 25% shorter").toBeLessThanOrEqual(0.25);
    expect(got.compact.whole, "at least one more complete row in the window").toBeGreaterThanOrEqual(got.comfortable.whole + 1);
  }
  test("in light, Compact's repeated rows are 15 to 25% shorter than Comfortable's and one more row fits the window", async ({ browser }) => rowsAreShorter(browser, "light"));
  test("in dark, Compact's repeated rows are 15 to 25% shorter than Comfortable's and one more row fits the window", async ({ browser }) => rowsAreShorter(browser, "dark"));

  test("in Compact a long title shows whole, wrapped, and Tab reaches each row's control with a visible focus ring", async ({ page }) => {
    await open(page, { theme: "light", density: "compact" });
    const first = page.locator("[data-queue-line]").first();
    const fits = await first.evaluate((row) => {
      const t = row.querySelector<HTMLElement>("[data-row-title]")!;
      console.log(`TITLE ${t.innerText}`);
      return { shown: t.textContent, whole: t.scrollHeight <= t.clientHeight + 1, text: t.innerText.length > 40, lines: Math.round(t.getBoundingClientRect().height / parseFloat(getComputedStyle(t).lineHeight)) };
    });
    expect(fits.shown!.replace(/^\s*Decide\s*/i, "").trim(), "the rendered title is the full fixture text").toBe(LONG);
    expect(fits.text).toBe(true);
    expect(fits.whole, "no part of the title is cut off").toBe(true);
    expect(fits.lines, "the long title wraps onto more than one line").toBeGreaterThan(1);
    // Tab from the top reaches a control in each of the first five rows, and the ring is drawn.
    await page.locator("main").first().focus().catch(() => undefined);
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    const seen = new Set<number>();
    for (let i = 0; i < 80 && seen.size < 5; i++) {
      await page.keyboard.press("Tab");
      const at = await page.evaluate(() => {
        const el = document.activeElement as HTMLElement | null;
        const row = el?.closest("[data-queue-line]");
        if (!el || !row) return null;
        const index = [...document.querySelectorAll("[data-queue-line]")].indexOf(row);
        return { index, ring: getComputedStyle(el).boxShadow !== "none" || getComputedStyle(el).outlineStyle !== "none" };
      });
      if (at) {
        expect(at.ring, `a visible focus ring on row ${at.index}`).toBe(true);
        seen.add(at.index);
      }
    }
    expect(seen.size, "the keyboard reaches the controls of five rows").toBe(5);
  });
});

test.describe("A decision's title is its full text in either density", () => {
  async function titleIsWhole(page: Page, density: Combo["density"]) {
    await open(page, { theme: "light", density });
    const got = await page.locator("[data-queue-line]").first().evaluate((row) => {
      const box = row.querySelector<HTMLElement>("[data-row-title]")!;
      return { shown: box.textContent ?? "", cut: box.scrollHeight > box.clientHeight + 1 };
    });
    expect(got.shown.replace(/^\s*Decide\s*/i, "").trim()).toBe(LONG);
    expect(got.cut, "no word is hidden by a clamp").toBe(false);
  }
  test("in comfortable the rendered long title equals the full text and nothing is clamped", async ({ page }) => titleIsWhole(page, "comfortable"));
  test("in compact the rendered long title equals the full text and nothing is clamped", async ({ page }) => titleIsWhole(page, "compact"));
});

test.describe("Compact density on another list built on the shared row", () => {
  test("the to-dos' rows are shorter in Compact too, and nothing scrolls sideways", async ({ browser }) => {
    const got: Record<string, number[]> = {};
    for (const density of ["comfortable", "compact"] as const) {
      const context = await browser.newContext();
      const page = await context.newPage();
      await page.addInitScript((d) => window.localStorage.setItem("cockpit:density", d), density);
      await page.setViewportSize({ width: 1440, height: 900 });
      await openScreen(page, "work/open");
      await expect(page.locator("[data-row]").first()).toBeVisible();
      got[density] = await page.evaluate(() => [...document.querySelectorAll<HTMLElement>("main [data-row]")].slice(0, 6).map((r) => Math.round(r.getBoundingClientRect().height * 10) / 10));
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      if (SHOTS) await page.screenshot({ path: `${SHOTS}-todos-${density}.png` });
      await context.close();
    }
    console.log(`MEASURE todos ${JSON.stringify(got)}`);
    expect(got.comfortable.length).toBeGreaterThanOrEqual(3);
    expect(1 - mean(got.compact) / mean(got.comfortable), "Compact to-do rows are at least 10% shorter").toBeGreaterThanOrEqual(0.1);
  });
});

test.describe("Compact density under a touch screen", () => {
  test.use({ hasTouch: true, isMobile: true });
  test("the row's buttons and menu are at least 44px high in Compact", async ({ page }) => {
    await open(page, { theme: "light", density: "compact" }, 390, 844);
    const sizes = await page.evaluate(() =>
      [...document.querySelectorAll<HTMLElement>("[data-queue-line] button, [data-queue-line] a")].slice(0, 12).map((e) => {
        const r = e.getBoundingClientRect();
        return { h: Math.round(r.height), w: Math.round(r.width), label: (e.textContent || e.getAttribute("aria-label") || "").trim().slice(0, 20) };
      }),
    );
    expect(sizes.length).toBeGreaterThan(0);
    for (const s of sizes) expect(s.h, `${s.label} is at least 44px high`).toBeGreaterThanOrEqual(44);
  });
});
