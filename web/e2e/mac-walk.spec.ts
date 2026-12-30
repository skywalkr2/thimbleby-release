// The walk of the main screens in the engine of the Mac app's window (S-2810): `npm --prefix web run walk:mac`, one of the steps before an
// installer is made. Every main screen at two widths, the header's menus and the search, with a scroll bar
// that takes room and with one that doesn't. It fails on a sideways scroll, a row far taller than what it holds, words that run past their row, and a panel that is
// cut off, and names each. The same walk runs in Chromium.
import { expect } from "@playwright/test";
import { openScreen, screenReady } from "./open-screen";
import { test } from "./test";
import { pageFaults, panelFaults, seeded, showBars } from "./walk-faults";

const SCREENS = [
  "today", "briefing", "schedule", "work/changed", "work/since", "work/handled", "work/followups", "work/open", "work/stages", "records/projects",
  "records/people", "records/files", "records/notes", "records/knowledge", "settings", "settings/ai", "settings/connections", "guide", "quality",
];

// A walk that finds something finds it again: a second try would only take twice as long. Its time covers opening the browser too,
// whose first window can take over a minute on a computer that has just finished other work.
test.describe.configure({ retries: 0, timeout: 600_000 });

test.describe.configure({ mode: "parallel" });
for (const [width, bar, takes] of [[1290, false, "none"], [1290, true, "room"], [1000, false, "none"], [1000, true, "room"]] as const) {
  test(`every main screen, the header's menus and the search are drawn whole at ${width}px with a scroll bar that takes ${takes}, each row as tall as what it holds`, async ({ page, baseURL }, info) => {
    await showBars(page, bar ? 16 : 0);
    await page.setViewportSize({ width, height: 860 });
    const made = await seeded(page, baseURL);
    const records = [made.side, ...made.projects].map((id) => `records/project/${id}`).concat(made.people.map((id) => `records/person/${id}`), made.paused.map((id) => `records/action/${id}`));
    const found: string[] = [];
    const note = (where: string, faults: string[]) => found.push(...faults.map((fault) => `${where}: ${fault}`));
    for (const screen of [...SCREENS, ...records]) {
      await openScreen(page, screen);
      // A screen with tabs of its own is walked tab by tab, back to the one it opened on.
      const tabs = page.locator('main [role="tab"]:visible');
      const all = await tabs.evaluateAll((of) => of.map((tab) => tab.textContent ?? ""));
      const opened = await tabs.evaluateAll((of) => of.findIndex((tab) => tab.getAttribute("aria-selected") === "true"));
      for (const at of all.length ? [...all.keys()] : [-1]) {
        if (at >= 0) {
          await tabs.nth(at).click();
          await expect(tabs.nth(at)).toHaveAttribute("aria-selected", "true");
          await screenReady(page);
        }
        const where = at >= 0 ? `${screen}, "${all[at]}"` : screen;
        note(where, await pageFaults(page));
        if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/${info.project.name}-${width}-${bar ? "bar" : "none"}-${where.replace(/\W+/g, "_")}.png` });
      }
      if (opened >= 0) await tabs.nth(opened).click();
    }
    await openScreen(page, "today");
    const menus = page.getByRole("banner").locator('button[aria-expanded="false"]:visible');
    const names = await menus.evaluateAll((all) => all.map((b) => b.getAttribute("aria-label") ?? b.textContent ?? ""));
    expect(names.length).toBeGreaterThan(2);
    for (const name of names) {
      await page.getByRole("banner").getByRole("button", { name, exact: true }).click();
      const panel = '[role="dialog"], [role="menu"]';
      await expect(page.locator(panel).first()).toBeVisible();
      note(`the header's "${name}"`, await panelFaults(page, panel));
      await page.keyboard.press("Escape");
      await expect(page.locator(panel)).toHaveCount(0);
    }
    const box = page.locator("[data-search-field]").first();
    for (const words of ["Order part", "When does the cover go out?"]) {
      await box.fill(words);
      await expect(page.locator("[data-header-ask] > div:last-child")).toBeVisible();
      note(`the search for "${words}"`, await panelFaults(page, "[data-header-ask] > div:last-child"));
    }
    // The list under the field opens what is pressed, also where a pressed button takes no focus (S-3186).
    await box.fill("");
    await box.click();
    await page.locator("[data-header-ask] > div:last-child button").last().click();
    await expect(page.locator("[data-ask-pane], [role='dialog']").first()).toBeVisible();
    await info.attach("faults", { body: found.join("\n") || "none", contentType: "text/plain" });
    expect(found).toEqual([]);
  });
}
