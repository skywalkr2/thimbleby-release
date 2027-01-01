// The rows of the main screens, in WebKit and in Chromium: one line for what takes one line, as tall as what it holds, and marks that wrap
// inside their row (S-2807, S-2811, S-2827); what the Schedule and the Projects list say of what they hold (S-2840, S-2831).
import { expect, type Page } from "@playwright/test";
import { openScreen, screenReady } from "./open-screen";
import { test } from "./test";
import { pageFaults, seeded, showBars } from "./walk-faults";

const WIDTHS = [1680, 1440, 1280, 1100, 1000, 860, 700, 390];
const settled = (page: Page) => page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(() => done())))));

/** Every "Add ..." and "Write ..." of a record's facts on one line, and every address broken only after "@" or a dot. */
const factFaults = (page: Page) =>
  page.evaluate(() => {
    const found: string[] = [];
    const line = (el: Element) => parseFloat(getComputedStyle(el).lineHeight) || 20;
    for (const button of document.querySelectorAll<HTMLElement>("[data-definition] button")) {
      const words = button.textContent!.trim();
      if (!/^(Add|Write)\b/.test(words) || !button.getClientRects().length) continue;
      const range = document.createRange();
      range.selectNodeContents(button);
      if (range.getBoundingClientRect().height > line(button) * 1.5) found.push(`"${words}" takes more than one line`);
    }
    for (const address of document.querySelectorAll<HTMLElement>("[data-definition] [data-address]")) {
      if (!address.getClientRects().length) continue;
      const walker = document.createTreeWalker(address, NodeFilter.SHOW_TEXT);
      let [whole, tops] = ["", [] as number[]];
      for (let node = walker.nextNode(); node; node = walker.nextNode())
        for (let i = 0; i < node.textContent!.length; i++) {
          const range = document.createRange();
          range.setStart(node, i);
          range.setEnd(node, i + 1);
          whole += node.textContent![i];
          tops.push(Math.round(range.getBoundingClientRect().top));
        }
      for (let i = 1; i < whole.length; i++) if (tops[i] > tops[i - 1] + 4 && !/[@.]/.test(whole[i - 1])) found.push(`${whole} breaks before "${whole.slice(i)}"`);
    }
    return found;
  });

test("on a project's page, a person's page and a person's card every Add and Write takes one line and every row is as tall as what it holds, at every width (S-2807)", async ({ page, baseURL }) => {
  test.setTimeout(120_000);
  await showBars(page, 16);
  const made = await seeded(page, baseURL);
  const found: string[] = [];
  const at = async (where: string) => {
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 860 });
      await settled(page);
      found.push(...[...(await factFaults(page)), ...(await pageFaults(page))].map((f) => `${where} at ${width}px: ${f}`));
    }
    await page.setViewportSize({ width: 1440, height: 860 });
  };
  await page.setViewportSize({ width: 1440, height: 860 });
  await openScreen(page, `records/project/${made.bare}`);
  await expect(page.getByRole("button", { name: /^Write a summary/ })).toBeVisible();
  await at("a project with nothing but a name");
  await openScreen(page, `records/person/${made.people[0]}`);
  await expect(page.locator("[data-definition]").filter({ hasText: "@example.com" }).first()).toBeVisible();
  await at("a person's page");
  await openScreen(page, "records/people");
  await page.locator("main [data-preview]").first().click();
  await expect(page.locator("[data-detail-pane] [data-definition]").first()).toBeVisible();
  for (const width of [1680, 1440, 1280, 1100, 1000]) {
    await page.setViewportSize({ width, height: 860 });
    await settled(page);
    found.push(...[...(await factFaults(page)), ...(await pageFaults(page))].map((f) => `a person's card at ${width}px: ${f}`));
  }
  expect(found).toEqual([]);
});

test("a row is as tall as its words on To-dos, What the assistant did, Today and Follow-ups, from the first width to the last (S-2811)", async ({ page }) => {
  test.setTimeout(120_000);
  await showBars(page, 0);
  const found: string[] = [];
  for (const view of ["work/open", "work/changed", "today", "work/followups"]) {
    await page.setViewportSize({ width: 1680, height: 860 });
    await openScreen(page, view);
    await expect(page.locator("main [data-row]").first()).toBeVisible();
    // Narrower and wider again: a row that was tall in one width keeps none of it in the next.
    for (const width of [...WIDTHS, ...[...WIDTHS].reverse()]) {
      await page.setViewportSize({ width, height: 860 });
      await settled(page);
      found.push(...(await pageFaults(page)).map((f) => `${view} at ${width}px: ${f}`));
    }
  }
  expect([...new Set(found)]).toEqual([]);
});

test("the mark of a paused to-do wraps inside its row at every width, with a space each side of the name in it, and its details give the reason whole (S-2827)", async ({ page, baseURL }) => {
  test.setTimeout(120_000);
  await showBars(page, 16);
  const made = await seeded(page, baseURL);
  const found: string[] = [];
  const seen: string[] = [];
  const marks = (where: string) =>
    page.evaluate((at) => {
      const faults: string[] = [];
      let n = 0;
      for (const pill of document.querySelectorAll<HTMLElement>("[data-pill]")) {
        if (!/^(Paused|Blocked)/.test(pill.textContent!.trim()) || !pill.getClientRects().length) continue;
        n++;
        const row = pill.closest<HTMLElement>("[data-row], [data-cursor-row], [data-definition], li, section, aside")!.getBoundingClientRect();
        const range = document.createRange();
        range.selectNodeContents(pill);
        const box = pill.getBoundingClientRect();
        if (box.right > row.right + 1 || box.left < row.left - 1) faults.push(`${at}: the mark runs ${Math.round(box.right - row.right)}px past its row`);
        for (const r of range.getClientRects()) if (r.right > box.right + 1 || r.bottom > box.bottom + 1) faults.push(`${at}: words outside the mark`);
        const link = pill.querySelector("a");
        if (link) {
          // The gap drawn between a name and the word before it, where both are on one line.
          const before = document.createRange();
          const node = link.previousSibling;
          if (node?.textContent) {
            before.setStart(node, node.textContent.trimEnd().length - 1);
            before.setEnd(node, node.textContent.trimEnd().length);
            const [a, b] = [before.getBoundingClientRect(), link.getClientRects()[0]];
            if (Math.abs(a.top - b.top) < 4 && b.left - a.right < 2) faults.push(`${at}: no space before the name (${(b.left - a.right).toFixed(1)}px)`);
          }
        }
      }
      return { faults, n };
    }, where);
  for (const view of ["work/open", "work/followups", "today", `records/project/${made.bare}`, ...made.paused.map((id) => `records/action/${id}`)]) {
    await page.setViewportSize({ width: 1440, height: 860 });
    // A drawer the width before had open closes and takes its step out of the browser's history; a page loaded meanwhile would be lost.
    await page.waitForFunction(() => !(history.state as { backCloses?: number } | null)?.backCloses);
    await openScreen(page, view);
    if (view === "work/followups") {
      await page.getByRole("button", { name: /^Waiting on them/ }).click();
      await page.locator("main").getByRole("button", { name: new RegExp(`^${made.waits_on}`) }).first().click();
      await expect(page.locator("[data-detail-pane]")).toContainText(made.waits_on);
    } else await expect(page.locator("main :is([data-row], [data-cursor-row], [data-line-key], [data-definition]):visible").first(), view).toBeVisible();
    let most = 0;
    // The paused are among what waits on others, which is past the first page of To-dos: every page of a list is measured.
    const next = page.getByRole("button", { name: "Next page" });
    for (let at = 1; ; at++) {
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: 860 });
        await settled(page);
        const { faults, n } = await marks(`${view}, page ${at}, at ${width}px`);
        found.push(...faults);
        most = Math.max(most, n);
      }
      if (view !== "work/open" || (await next.count()) === 0 || !(await next.isEnabled())) break;
      // The details a narrow window drew over the list stand beside it again in a wide one.
      await page.setViewportSize({ width: 1440, height: 860 });
      await page.waitForFunction(() => !(history.state as { backCloses?: number } | null)?.backCloses);
      await next.click();
    }
    seen.push(`${view}: ${most}`);
  }
  expect([...new Set(found)]).toEqual([]);
  // The mark is drawn on these two; the other screens hold a paused to-do without it, and its own page writes the reason out.
  for (const view of ["work/open", "work/followups"]) expect(seen.join(" | "), view).not.toContain(`${view}: 0`);
  await openScreen(page, `records/action/${made.paused[0]}`);
  await expect(page.locator("main")).toContainText(made.reason);
});

test("a week of ten deliveries says how many it holds and what is in each before the shop's name, at the window's first size (S-2840)", async ({ page, baseURL }) => {
  await showBars(page, 16);
  const made = await seeded(page, baseURL);
  await page.setViewportSize({ width: 1280, height: 860 });
  await openScreen(page, "schedule");
  const summary = page.locator("[data-summary]");
  const show = page.getByRole("switch", { name: "Show weekends" });
  if (!(await show.isChecked())) await page.getByText("Show weekends", { exact: true }).click();
  await expect(summary).toContainText(`${made.deliveries} deliveries`);
  for (;;) {
    const more = page.getByRole("button", { name: /^\+\d+ more/ }).first();
    if (!(await more.count()) || !(await more.isVisible())) break;
    await more.click();
    await settled(page);
    if ((await page.getByRole("dialog").count()) > 0) { await page.keyboard.press("Escape"); break; }
  }
  const look = (view: string) =>
    page.evaluate((at) => {
      const found: string[] = [];
      let n = 0;
      for (const entry of document.querySelectorAll<HTMLElement>("button")) {
        const words = entry.textContent!;
        if (!/delivery/.test(words) || !/·/.test(words) || !entry.getClientRects().length) continue;
        n++;
        if (/^\s*(Lantern|Harborview|Fern|Paperhouse)/.test(words)) found.push(`${at}: the shop is first in "${words}"`);
        if (/\bArrived\b/.test([...entry.querySelectorAll("*")].filter((e) => !e.closest(".sr") && e.children.length === 0).map((e) => e.textContent).join(" "))) found.push(`${at}: "Arrived" takes room in "${words}"`);
        // The first word is drawn whole.
        const walker = document.createTreeWalker(entry, NodeFilter.SHOW_TEXT);
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
          if (!/·/.test(node.textContent!) || node.parentElement!.closest(".sr")) continue;
          const range = document.createRange();
          range.setStart(node, 0);
          range.setEnd(node, Math.max(1, node.textContent!.search(/\s/)));
          let cut = Infinity;
          for (let up = node.parentElement; up && up !== entry.parentElement; up = up.parentElement) if (/hidden|clip/.test(getComputedStyle(up).overflowX)) cut = Math.min(cut, up.getBoundingClientRect().right);
          if (range.getBoundingClientRect().right > cut + 1) found.push(`${at}: the first word is cut in "${words}"`);
        }
      }
      return { found, n };
    }, view);
  const week = await look("Week");
  expect(week.found).toEqual([]);
  expect(week.n).toBeGreaterThan(3);
  await page.getByRole("tab", { name: "Month" }).click();
  await screenReady(page);
  await expect(summary).toContainText(/\d+ deliveries/);
  await expect(page.getByRole("button", { name: /^Open .* deliver(y|ies)/ }).first()).toBeAttached();
  const month = await look("Month");
  expect(month.found).toEqual([]);
  await page.getByRole("tab", { name: "Day" }).click();
  await screenReady(page);
  await expect(summary).toContainText(/\d+ deliver(y|ies)/);
  await page.getByRole("tab", { name: "Timeline" }).click();
  await screenReady(page);
  // The parcels' lane is busy, so its week is a count; open, it lists them, and the key names the mark of those that have arrived.
  const thisWeek = page.getByRole("button", { name: /things in the week of .*delivery/ }).first();
  await thisWeek.click();
  await expect(page.locator("main [data-week-open] [data-item-key] [data-shape='done']").first()).toBeVisible();
  await expect(page.getByRole("list", { name: "Key" })).toContainText(/arrived/i);
  expect((await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth))).toBeLessThanOrEqual(0);
});

test("the Projects list counts beside a side's name, which looks like the link it is, and says what is open inside; its columns fill the table (S-2831)", async ({ page, baseURL }) => {
  await showBars(page, 16);
  const made = await seeded(page, baseURL);
  await page.setViewportSize({ width: 1440, height: 860 });
  await openScreen(page, "records/projects");
  const link = page.locator(`main thead + tbody a[href$="records/project/${made.side}"], main tbody th a[href$="records/project/${made.side}"]`).first();
  await expect(link).toHaveCSS("text-decoration-line", "underline");
  const head = link.locator("xpath=ancestor::th");
  const name = (await link.textContent())!.trim();
  await expect(head).toContainText(new RegExp(`${name} 3`));
  await expect(head.locator("[data-group-open]")).toHaveText(/^\d+ open to-dos$/);
  expect(await head.textContent()).not.toMatch(/·/);
  const order = await head.evaluate((th) => [th.querySelector("[data-group-count]")!.getBoundingClientRect().left, th.querySelector("[data-add-project-in]")!.getBoundingClientRect().left]);
  expect(order[0]).toBeLessThan(order[1]);
  await expect(page.locator("[data-open-inside]")).toHaveText("1 open to-do inside it");
  for (const width of [1680, 1440, 1280, 1000]) {
    await page.setViewportSize({ width, height: 860 });
    await settled(page);
    const [shares, table] = await page.evaluate(() => {
      const cells = [...document.querySelectorAll("main thead th")].map((c) => c.getBoundingClientRect().width).filter((w) => w > 0);
      return [cells, document.querySelector("main table")!.getBoundingClientRect().width] as const;
    });
    expect(shares.reduce((a, b) => a + b, 0), `${width}px`).toBeGreaterThan(table - 4);
    // No stretch of the table is left to a name alone: the other columns share what it leaves.
    expect(shares[0] / table, `${width}px: the name's share of ${table}px`).toBeLessThan(0.5);
  }
});
