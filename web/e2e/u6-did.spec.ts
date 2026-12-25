// What the assistant did is one screen with three tabs (S-1382, S-1365), the Handled for you tab counts only the work taken
// care of, never the items not read yet (S-1302, S-1683), and the status popover never lets a row sit under its footer
// (S-1319). It runs with the layout project's server.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { overflow, tooWide } from "./overflow";

const LOADED = { timeout: 20_000 };
const DID = /^What .+ did$/;
const TABS: Array<{ tab: string; hash: string; heading: string }> = [
  { tab: "Since yesterday", hash: "work/since", heading: "Since yesterday" },
  { tab: "Changes", hash: "work/changed", heading: "What changed" },
  { tab: "Taken care of", hash: "work/handled", heading: "Taken care of" },
];

async function oneScreen(page: Page, size: { width: number; height: number }) {
  await page.setViewportSize(size);
  for (const { tab, hash, heading } of TABS) {
    await page.goto(`?token=e2e-token#${hash}`);
    // One page title, the list's own heading is unseen beside it, and the menu has the one entry marked.
    await expect(page.getByRole("heading", { level: 1, name: DID })).toBeVisible(LOADED);
    await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
    await expect(page.getByRole("heading", { level: 2, name: heading, exact: true })).toBeAttached(LOADED);
    const entries = page.getByRole("navigation").first().locator('a[data-view="work/changed"]');
    await expect(entries).toHaveCount(1);
    await expect(entries).toContainText(/^What .+ did/);
    await expect(entries.first()).toHaveAttribute("aria-current", "page");
    await expect(page.getByRole("navigation").first().getByRole("link", { name: /^Taken care of/ })).toHaveCount(0);
    const tabs = page.getByRole("group", { name: /^What .+ did, by view$/ });
    await expect(tabs.getByRole("button", { name: tab })).toHaveAttribute("aria-pressed", "true");
    expect(tooWide(await overflow(page))).toBeFalsy();
  }
  // A tab opens its list at its own address.
  await page.goto("?token=e2e-token#work/changed");
  const tabs = page.getByRole("group", { name: /^What .+ did, by view$/ });
  await tabs.getByRole("button", { name: "Taken care of" }).click();
  await expect(page).toHaveURL(/#work\/handled$/);
  await expect(page.getByRole("heading", { level: 2, name: "Taken care of", exact: true })).toBeAttached(LOADED);
}

test("what the assistant did is one menu entry and one title with three tabs, each tab at its own address, at 1440px", async ({ page }) => {
  await oneScreen(page, { width: 1440, height: 900 });
});

test("what the assistant did is one menu entry and one title with three tabs, each tab at its own address, at 1024px", async ({ page }) => {
  await oneScreen(page, { width: 1024, height: 768 });
});

test("the Handled for you tab counts only the work taken care of: the items not read yet are their own line, never in the count (S-1683)", async ({ page }) => {
  const unread = Array.from({ length: 3 }, (_, n) => ({ id: `REQ-u${n}`, title: `Welcome mail ${n + 1}`, source: "Inbox", source_id: "m", side: null, at: "2026-10-11T08:30:00+00:00", reading: "not_read" }));
  await page.route(/\/api\/handled\/work\?/, (route) =>
    route.fulfill({ json: { query: "", kept_days: 30, page_rows: 25, counts: { work: 0, set_aside: 0, read: 0, today: 0 }, days: [], unread } }),
  );
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("?token=e2e-token#work/handled");
  await expect(page.getByText("3 items aren't read yet")).toBeVisible(LOADED);
  await expect(page.getByRole("group", { name: "Which list" }).getByRole("button", { name: /^What .+ did/ })).not.toContainText("3");
  await expect(page.locator("[data-handled-unread] li")).toHaveCount(1);
  await page.getByRole("button", { name: "Show them" }).click();
  await expect(page.locator("[data-handled-unread] li")).toHaveCount(4);
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

async function popoverFits(page: Page) {
  await page.getByRole("button", { name: /^App status: / }).click();
  const dialog = page.getByRole("dialog", { name: "Status" });
  await expect(dialog).toBeVisible(LOADED);
  return dialog.evaluate((box) => {
    const scroll = box.querySelector<HTMLElement>("[class*=scroll]")!;
    const footer = box.querySelector<HTMLElement>('[data-state="updates"]')!;
    const hits = () => {
      const f = footer.getBoundingClientRect();
      return [...scroll.querySelectorAll<HTMLElement>("[data-state]")]
        .filter((row) => {
          const r = row.getBoundingClientRect();
          // The part of a row inside the scroll box that is also inside the footer.
          return Math.min(r.bottom, scroll.getBoundingClientRect().bottom) > f.top + 1 && r.top < f.bottom && r.bottom > f.top + 1 && Math.max(r.top, scroll.getBoundingClientRect().top) < Math.min(r.bottom, scroll.getBoundingClientRect().bottom);
        })
        .map((row) => row.getAttribute("data-state"));
    };
    const start = hits();
    scroll.scrollTop = scroll.scrollHeight;
    const end = hits();
    const b = box.getBoundingClientRect();
    return { start, end, footerInside: footer.getBoundingClientRect().bottom <= b.bottom + 1, scrolls: scroll.scrollHeight > scroll.clientHeight, within: b.bottom <= window.innerHeight };
  });
}

async function popoverTest(page: Page, size: { width: number; height: number }) {
  await page.setViewportSize(size);
  await page.goto("?token=e2e-token");
  const found = await popoverFits(page);
  expect(found.start).toEqual([]);
  expect(found.end).toEqual([]);
  expect(found.footerInside).toBe(true);
  expect(found.within).toBe(true);
}

test("the status popover's rows are never under its footer, and the footer is inside the box, at 1440px", async ({ page }) => {
  await popoverTest(page, { width: 1440, height: 900 });
});

test("the status popover's rows are never under its footer, and the footer is inside the box, at 1024px", async ({ page }) => {
  await popoverTest(page, { width: 1024, height: 768 });
});
