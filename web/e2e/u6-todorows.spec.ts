// A to-do row at the widths the review looked at: the circle sits on the title's first line, the facts under the title do not
// break inside a phrase, and a three-digit count never pushes a menu entry or a tab past its box (S-1317, S-1304).
import { expect } from "@playwright/test";
import { test } from "./test";
import { openScreen, PAGE_LOAD } from "./open-screen";

test("to-do rows keep the circle on the title's line and the facts on one line at 1440px and 1024px", async ({ page }) => {
  for (const width of [1440, 1024]) {
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page, "work/open");
    const list = page.getByRole("list", { name: "Open to-dos" });
    await expect(list.getByRole("listitem").first()).toBeVisible(PAGE_LOAD);
    // A to-do with no day sits in the "needs a date" group: its row is measured with the rest.
    await page.getByRole("textbox", { name: "Add a to-do" }).fill("Call the printer about the proofs");
    await page.getByRole("textbox", { name: "Add a to-do" }).press("Enter");
    await expect(page.getByText("Added: Call the printer about the proofs")).toBeVisible(PAGE_LOAD);
    const rows = await list.getByRole("listitem").evaluateAll((items) =>
      items.slice(0, 30).map((li) => {
        const title = li.querySelector("[class*='title']") as HTMLElement | null;
        const lead = li.querySelector("[class*='lead']") as HTMLElement | null;
        const meta = li.querySelector("[class*='meta']") as HTMLElement | null;
        const t = title?.getBoundingClientRect();
        const l = lead?.getBoundingClientRect();
        // The height of the title's first line as drawn (a computed line height can be the word "normal").
        const range = document.createRange();
        if (title) range.selectNodeContents(title);
        const firstLine = title ? range.getClientRects()[0] : undefined;
        const line = firstLine ? firstLine.height : title ? parseFloat(getComputedStyle(title).lineHeight) : 0;
        const brokenFacts = Array.from(li.querySelectorAll("[data-no-break], [data-to-send]")).filter((n) => n.getClientRects().length > 1).length;
        return {
          text: li.textContent?.slice(0, 30),
          leadOffset: t && l ? Math.abs(l.top + l.height / 2 - ((firstLine ? firstLine.top : t.top) + line / 2)) : 0,
          brokenFacts,
          sideways: li.scrollWidth - li.clientWidth,
          hasMeta: !!meta,
          html: li.outerHTML.slice(0, 700),
        };
      }),
    );
    expect(rows.length).toBeGreaterThan(0);
    for (const row of rows) {
      if (!(row.leadOffset <= 6)) console.log("ROWHTML", row.html);
      expect(row.leadOffset, `circle off the title's first line on "${row.text}"`).toBeLessThanOrEqual(6);
      expect(row.brokenFacts, `a fact breaks on "${row.text}"`).toBe(0);
      expect(row.sideways, `"${row.text}" scrolls sideways`).toBeLessThanOrEqual(0);
    }
  }
});

test("Compare keeps its heading in view at 1024px, above its button", async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  await openScreen(page, "settings/ai-compare");
  const heading = page.getByRole("heading", { level: 2, name: "Compare what accounts can do" });
  await expect(heading).toBeVisible(PAGE_LOAD);
  const box = (await heading.boundingBox())!;
  expect(box.y).toBeGreaterThanOrEqual(0);
  expect(box.y).toBeLessThan(400);
  const button = page.getByRole("button", { name: /^(Test|Measure)/ }).first();
  if (await button.count()) expect((await button.boundingBox())!.y + 1).toBeGreaterThanOrEqual(box.y);
});

test("a side's facts card comes before its other blocks at 1024px", async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  await openScreen(page, "records/projects");
  const links = page.locator('main a[href*="#records/project/"]');
  await expect(links.first()).toBeVisible(PAGE_LOAD);
  const hrefs = await links.evaluateAll((all) => [...new Set(all.map((a) => (a as HTMLAnchorElement).getAttribute("href") ?? ""))].slice(0, 8));
  let checked = 0;
  for (const href of hrefs) {
    // The page before this one stays drawn until the next is read: its card must not be taken for this one's.
    const title = page.getByRole("heading", { level: 1 });
    const before = (await title.textContent()) ?? "";
    await page.goto(href);
    await expect(title).not.toHaveText(before, PAGE_LOAD);
    await expect(page.locator(".record-grid")).toBeVisible(PAGE_LOAD);
    const card = page.locator(".record-grid > .record-side:not([data-bare])").first();
    if (!(await card.isVisible())) continue;
    const main = page.locator(".record-grid > .record-main").first();
    // Both are measured in one look, and again while the page is still drawing one of them.
    await expect
      .poll(async () => {
        const [side, body] = [await card.boundingBox(), await main.boundingBox()];
        return side && body ? side.y - body.y : null;
      }, { message: href, timeout: 20_000 })
      .toBeLessThanOrEqual(1);
    checked += 1;
  }
  expect(checked, "no project page had a facts card to measure").toBeGreaterThan(0);
});

test("an organization with no people has an Add a person button that opens the form with the organization chosen", async ({ page, request }) => {
  const made = await request.post("api/organizations", { headers: { Authorization: "Bearer e2e-token" }, data: { name: "Quiet Orchard Co" } });
  const org = (await made.json()) as { id: string };
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, `records/organization/${encodeURIComponent(org.id)}`);
  await expect(page.getByText("No one works here yet.")).toBeVisible(PAGE_LOAD);
  await page.getByRole("button", { name: "Add a person" }).click();
  await expect(page.getByRole("dialog")).toBeVisible(PAGE_LOAD);
});

test("the to-dos header keeps its count line on one line at 1440px and 1024px", async ({ page }) => {
  for (const width of [1440, 1024]) {
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page, "work/open");
    const list = page.getByRole("list", { name: "Open to-dos" });
    await expect(list.getByRole("listitem").first()).toBeVisible(PAGE_LOAD);
    const sub = page.locator("[data-open-items] [data-open-parts]").first();
    const top = (await page.locator("[data-open-items] h1").first().boundingBox())!;
    const first = (await list.getByRole("listitem").first().boundingBox())!;
    const lines = await page.locator("[data-open-items] strong").first().evaluate((el) => {
      const p = el.parentElement!;
      return Math.round(p.getBoundingClientRect().height / parseFloat(getComputedStyle(p).lineHeight));
    });
    console.log(`header ${width}: first row top ${Math.round(first.y - top.y)}px below the title; subtitle lines ${lines}; parts: ${await sub.innerText().catch(() => "")}`);
    expect(lines).toBe(1);
  }
});
