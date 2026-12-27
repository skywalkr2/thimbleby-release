// What changed and the shell (the UI/UX review of build 63, batch U5: S3, S4, S10, M3): at exactly 1024×768 no screen that has a
// detail pane opens one over its list on arrival; the icon rail and the labelled menu show an entry's name, and what its count
// counts, on hover and on focus; a press outside a row's menu on What changed closes it.
import { expect, type Locator, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";

const change = (n: number, state: "review" | "done") => ({
  id: `REQ-${n}`,
  version: 1,
  state,
  created_at: "2026-10-30T09:00:00Z",
  dismissed: false,
  first_go: false,
  stage_task: false,
  refused: false,
  waiting: null,
  note: null,
  source: null,
  source_title: `Confirm the seating plan ${n}`,
  changeset: { id: `CS-${n}`, summary: "", status: "applied", reviewed: state === "done", trust: "trusted", ops: [{ index: 0, op: "fact", status: "applied", reason: null, group: "op0", title: `A fact ${n}`, meta: { owners: [] }, evidence: null, record: { kind: "fact", id: `FACT-${n}` }, ask: null }] },
});

/** Moves the pointer onto an element the way a hand does, in a few steps: the tooltip opens on a pointer that moves over it, not on one that appears. */
async function pointAt(page: Page, target: Locator) {
  const box = (await target.boundingBox())!;
  await page.mouse.move(box.x + 2, box.y + box.height + 20);
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 6 });
}

async function serveChanges(page: Page) {
  await page.route("**/api/changes", (route) => route.fulfill({ json: [change(1, "review"), change(2, "done"), change(3, "review")] }));
}

test.describe("batch U5: What changed and the shell", () => {
  for (const screen of ["work/changed", "work/open", "work/followups", "records/people"]) {
    test(`at exactly 1024×768 ${screen} opens nothing over its list on arrival`, async ({ page }) => {
      await page.setViewportSize({ width: 1024, height: 768 });
      await openScreen(page, screen);
      const split = page.locator("[data-split]").first();
      await expect(split).toBeVisible();
      // Overlay is the one mode that lays a pane over the list: it is never on arrival.
      expect(await split.getAttribute("data-pane")).not.toBe("overlay");
      const list = (await page.locator("[data-split] > [data-region]").first().boundingBox())!;
      const pane = page.locator("aside[data-detail-pane]");
      if ((await pane.count()) > 0) {
        const box = (await pane.boundingBox())!;
        expect(box.x, "a pane on arrival stands beside the list, never over it").toBeGreaterThanOrEqual(list.x + list.width - 1);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    });
  }

  test("at 960×768 What changed's rows have no detail over them and none asks for an approval", async ({ page }) => {
    await serveChanges(page);
    await page.setViewportSize({ width: 960, height: 768 });
    await openScreen(page, "work/changed");
    await expect(page.locator("aside[data-detail-pane]")).toHaveCount(0);
    await expect(page.locator("[data-row-list]:not([data-detail]) > li[data-row]")).toHaveCount(3);
    await expect(page.getByRole("main").getByRole("button", { name: /^(Looks good|Keep)/ })).toHaveCount(0);
  });

  for (const width of [1024, 1440]) {
    test(`at ${width}px hovering and focusing a menu entry shows its name, and with a count what it counts`, async ({ page }) => {
      await serveChanges(page);
      await page.setViewportSize({ width, height: 800 });
      await openScreen(page, "today");
      const nav = page.getByRole("navigation", { name: "Views" });
      const people = nav.locator('a[data-view="records/people"]');
      await pointAt(page, people);
      await expect(page.getByRole("tooltip")).toHaveText("People");
      await page.mouse.move(700, 500, { steps: 4 });
      await expect(page.getByRole("tooltip")).toHaveCount(0);
      // An entry that carries a count: the tooltip says what the number counts, in words, the same as its spoken name.
      const counted = nav.locator('a[data-view="work/open"]');
      await expect(counted).toHaveAttribute("aria-label", /^To-dos, \d+ .+/);
      const spoken = (await counted.getAttribute("aria-label"))!;
      await pointAt(page, counted);
      await expect(page.getByRole("tooltip")).toHaveText(spoken);
      await page.mouse.move(700, 500, { steps: 4 });
      await expect(page.getByRole("tooltip")).toHaveCount(0);
      // The keyboard gets the same.
      await people.focus();
      await page.keyboard.press("Tab");
      await page.keyboard.press("Shift+Tab");
      await expect(page.getByRole("tooltip")).toHaveText("People");
    });
  }

  test("a press outside a row's menu on What changed closes it", async ({ page }) => {
    await serveChanges(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    await openScreen(page, "work/changed");
    const rows = page.locator("[data-row-list]:not([data-detail]) > li[data-row]");
    await rows.nth(1).getByRole("button", { name: /^More actions for/ }).click();
    await expect(page.getByRole("menu")).toBeVisible();
    // A press on another row, then on the heading, each closes it (a real press at the place, as an open menu holds the page's own
    // elements out of the pointer's reach, so the press is made on the page and not on an element).
    const pressAt = async (target: Locator) => {
      const box = (await target.boundingBox())!;
      await page.mouse.click(box.x + 6, box.y + box.height / 2);
    };
    await pressAt(rows.nth(2).locator("[id^='t-']").first());
    await expect(page.getByRole("menu")).toHaveCount(0);
    await rows.nth(1).getByRole("button", { name: /^More actions for/ }).click();
    await expect(page.getByRole("menu")).toBeVisible();
    await pressAt(page.getByRole("heading", { level: 2, name: "What changed" }));
    await expect(page.getByRole("menu")).toHaveCount(0);
  });

  // The hand-in is real; what came of it is given here, about a to-do whose row the message would lie over, so what the message says,
  // where it leads and where it sits are measured on the built app.
  for (const width of [1440, 390]) {
    test(`at ${width}px the hand-in's message says only that it is being read, then names what came of it, keeps its words wide and its row clear, and opens that very item (S-1137, S-2836)`, async ({ page }, info) => {
      await page.setViewportSize({ width, height: 900 });
      await openScreen(page, "today");
      const reply = "Reply to Ana Cole: when the harbor posters are ready and who collects them";
      let request = "";
      let read = false;
      const target = { id: "" };
      await page.route(/\/api\/changes\/REQ-\d+$/, async (route) => {
        const real = await route.fetch();
        if (!request || !route.request().url().endsWith(request)) return route.fulfill({ response: real });
        const found = (await real.json()) as Record<string, unknown>;
        const made = [{ kind: "reply", id: target.id, label: reply, record: { kind: "action", id: target.id } }];
        const changeset = { id: "CS-0", summary: "", status: "applied", reviewed: false, trust: "untrusted", ops: [], made };
        return route.fulfill({ json: { ...found, state: read ? "review" : "running", changeset: read ? changeset : null } });
      });
      await page.getByRole("button", { name: "Hand something in" }).first().click();
      const drawer = page.getByRole("dialog", { name: "Hand something in" });
      await drawer.getByLabel("Paste or type it here").fill(`Order the harbor posters from the print shop (${Date.now()})`);
      const sent = page.waitForResponse((r) => r.url().endsWith("/api/handin/sheet") && r.request().method() === "POST");
      await drawer.getByRole("button", { name: "Hand in", exact: true }).click();
      request = ((await (await sent).json()) as { request: string }).request;
      const toasts = page.getByRole("region", { name: "Notifications" });
      await expect(toasts).toContainText(/^Handed in\. .+ is on it\.$/, { timeout: 20_000 });
      // Nothing of it exists yet, so there is no way to a list that doesn't hold it.
      await expect(toasts.getByRole("button")).toHaveCount(1);
      await expect(toasts.getByRole("button", { name: "Dismiss" })).toBeVisible();
      // The row it will be about: the last one whole in the window, which is then drawn in so the message would lie over that row.
      await page.evaluate(() => (window.location.hash = "#work/open"));
      const list = page.getByRole("list", { name: "Open to-dos" });
      await expect(list.locator('a[href*="#records/action/"]').first()).toBeVisible({ timeout: 20_000 });
      const foot = await list.locator('a[href*="#records/action/"]').evaluateAll((links) => {
        const rows = links.map((link) => ({ link, bottom: link.closest("li")!.getBoundingClientRect().bottom }));
        const last = rows.filter((r) => r.bottom <= window.innerHeight - 40).pop();
        return { id: last?.link.getAttribute("href")!.split("/").pop() ?? "", bottom: last?.bottom ?? 0 };
      });
      target.id = foot.id;
      await page.setViewportSize({ width, height: Math.round(foot.bottom) + 60 });
      expect(target.id, "a to-do's row at the foot of the window").not.toBe("");
      const row = page.locator("main li").filter({ has: page.locator(`a[href$="#records/action/${target.id}"]`) }).first();
      read = true;
      await expect(toasts).toContainText(reply, { timeout: 20_000 });
      const measured = await row.evaluate((about) => {
        const box = (el: Element) => el.getBoundingClientRect();
        const region = document.querySelector('[aria-label="Notifications"]')!;
        const words = region.querySelector("[data-toast-message]")!;
        const [message, line, said] = [box(words.closest('[class*="toast"]')!), box(about), box(words)];
        const button = box([...region.querySelectorAll("button")].find((b) => b.textContent === "Open it")!);
        return {
          share: said.width / message.width,
          moved: (region as HTMLElement).style.bottom !== "",
          covers: message.top < line.bottom && message.bottom > line.top && message.left < line.right && message.right > line.left,
          beside: button.top < said.bottom && button.bottom > said.top,
          wraps: said.height > 1.5 * parseFloat(getComputedStyle(words).lineHeight),
        };
      });
      await page.screenshot({ path: info.outputPath(`handed-news-${width}.png`) });
      expect(measured.share, "the words have at least half the message's width").toBeGreaterThanOrEqual(0.5);
      expect(measured.moved, "the message moved from the foot, where it would lie over the row").toBe(true);
      expect(measured.covers, "the message lies over the row it is about").toBe(false);
      if (measured.wraps) expect(measured.beside, "a button stands on its own line where both don't fit").toBe(false);
      await toasts.getByRole("button", { name: "Open it" }).click();
      await expect(page).toHaveURL(new RegExp(`#records/action/${target.id}$`));
      await expect(toasts.getByText(reply)).toHaveCount(0);
    });
  }
});
