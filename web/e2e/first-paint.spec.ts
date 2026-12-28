// S-1233: a brand-new install opens straight on the welcome. The page is watched from its first change: every state the page's
// content passes through is recorded, and none before the welcome may be the start screen (the shell, with Today in it). The
// setup read is held back, as on a slow first start, so a start screen drawn before setup is known would be seen.
import { expect } from "@playwright/test";
import { test } from "./test";
import { FIRST_SCREEN } from "./journey-helpers";

interface Frame {
  shell: boolean;
  welcome: boolean;
}

declare global {
  interface Window {
    __frames: Frame[];
  }
}

test("a fresh workspace's first screen is the welcome, with no start screen drawn before it, at a slow setup read", async ({ page }) => {
  await page.addInitScript(() => {
    window.__frames = [];
    const note = () => {
      const frame = {
        // The shell's main region; the walkthrough's screens have their own, marked with the screen they show.
        shell: document.querySelector("main#main:not([data-screen])") !== null,
        welcome: [...document.querySelectorAll("h1")].some((h) => h.textContent?.trim() === "Getting started"),
      };
      const last = window.__frames[window.__frames.length - 1];
      if (!last || last.shell !== frame.shell || last.welcome !== frame.welcome) window.__frames.push(frame);
    };
    // Every change to the page, and every frame drawn, until the welcome has been up for a while.
    new MutationObserver(note).observe(document, { childList: true, subtree: true, attributes: true });
    const tick = () => {
      note();
      if (window.__frames.filter((f) => f.welcome).length === 0 || performance.now() < 20_000) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
  // The setup read answers late, as it can on a first start.
  await page.route(/\/api\/setup(\?|$)/, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 1_500));
    await route.continue();
  });
  await page.goto("?token=e2e-token");
  await expect(page.getByRole("heading", { level: 1, name: "Getting started" })).toBeVisible(FIRST_SCREEN);
  const frames = await page.evaluate(() => window.__frames);
  const first = frames.findIndex((f) => f.welcome);
  expect(first, JSON.stringify(frames)).toBeGreaterThanOrEqual(0);
  expect(frames.slice(0, first + 1).filter((f) => f.shell), JSON.stringify(frames)).toEqual([]);
});

test("a resize is over only when the page has heard of it, however slow the machine", async ({ page }) => {
  await page.setContent("<main></main><script>new ResizeObserver(() => (document.body.dataset.heard = String(innerWidth))).observe(document.body)</script>");
  const devtools = await page.context().newCDPSession(page);
  await devtools.send("Emulation.setCPUThrottlingRate", { rate: 6 });
  for (const width of [1440, 390, 1024, 320, 768, 480, 1280, 360]) {
    await page.setViewportSize({ width, height: 800 });
    expect(await page.evaluate(() => document.body.dataset.heard)).toBe(String(width));
  }
});
