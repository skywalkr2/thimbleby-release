// What a layout must hold in WebKit, the engine of the Mac app's window, as well as in Chromium: Today's columns at a narrow, a middle
// and a wide window (design 7.7), a to-do's grey line under its title (7.5), and the rows of a record's page that have a button after
// their value (7.12). Every size is measured in the page. The project `copy-webkit` runs it in WebKit and `layout-chromium` in
// Chromium, on the same server.
import { MENU_FROM, PANE_FROM } from "../src/lib/widths";
import { expect, type Page } from "@playwright/test";
import { openScreen } from "./open-screen";
import { test } from "./test";
import { places, serveEvening, wrongColumns } from "./today-columns";

const shot = (name: string) => (process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/${name}.png` : null);

// The title is the one its story cites; the widths are the ones the layout changes at now (src/lib/widths.ts).
test("Today is one column on a phone and in a middle window and two where two columns fit, with no sideways scroll", async ({ page, baseURL }) => {
  await serveEvening(page, baseURL);
  await openScreen(page, "today");
  for (const width of [320, 390, 768, PANE_FROM - 1, PANE_FROM, MENU_FROM - 1, MENU_FROM, 1280, 1680]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(async () => {
      const p = await places(page);
      expect(p.width).toBe(width);
      expect(wrongColumns(p)).toEqual([]);
    }).toPass({ timeout: 10_000 });
  }
});

test("the header's search field, side filter and Hand something in are one height on one middle line, in both spacings and with larger text (S-2869)", async ({ page }) => {
  test.setTimeout(120_000);
  // A person with a side beside Personal, answered here so the server both engines share keeps none.
  await page.route("**/api/setup/business", async (route) => {
    const asked = await route.fetch();
    await route.fulfill({ response: asked, json: { ...(await asked.json()), business: true, unassigned: false, sides: [{ project: "PRJ-900", name: "Example Imprint", kind: "business" }] } });
  });
  await openScreen(page, "today");
  await expect(page.locator("header [data-side-select]")).toBeVisible();
  for (const width of [1680, 1440, 1280, 1100, 1000, 860, 780, 700]) {
    await page.setViewportSize({ width, height: 900 });
    for (const [density, size] of [["comfortable", ""], ["compact", ""], ["comfortable", "larger"], ["comfortable", "largest"], ["compact", "largest"]]) {
      const at = `${width}px, ${density}, text ${size || "as shipped"}`;
      await expect(async () => {
        const boxes = await page.evaluate(
          ([density, size]) => {
            const root = document.documentElement;
            if (density === "compact") root.setAttribute("data-density", density);
            else root.removeAttribute("data-density");
            if (size) root.setAttribute("data-text-size", size);
            else root.removeAttribute("data-text-size");
            const select = document.querySelector<HTMLElement>("header [data-side-select]")!;
            const parts = [document.querySelector("header [data-search-field]")!, select, document.querySelector("header button[title]")!];
            const edge = select.getBoundingClientRect();
            const words = [...select.querySelectorAll<HTMLElement>("span")].map((s) => s.getBoundingClientRect());
            const row = document.querySelector("header")!.getBoundingClientRect();
            return {
              boxes: parts.map((p) => p.getBoundingClientRect()).map((r) => ({ height: Math.round(r.height * 10) / 10, middle: Math.round((r.top + r.height / 2) * 10) / 10 })),
              // Its label and the side picked are inside it, whole.
              inside: words.every((w) => w.top >= edge.top && w.bottom <= edge.bottom && w.left >= edge.left && w.right <= edge.right),
              within: parts.every((p) => p.getBoundingClientRect().bottom <= row.bottom),
            };
          },
          [density, size],
        );
        expect(boxes.boxes[1], at).toEqual(boxes.boxes[0]);
        expect(boxes.boxes[2], at).toEqual(boxes.boxes[0]);
        expect(boxes.boxes[0].height, at).toBeGreaterThanOrEqual(44);
        if (!size) expect(boxes.boxes[0].height, at).toBe(44);
        expect(boxes, at).toMatchObject({ inside: true, within: true });
      }).toPass({ timeout: 5_000 });
    }
  }
});

/** Each row of a record's page with a button after its value: how tall the row is, and how tall its words and button need it to be. */
const buttonRows = (page: Page) =>
  page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>("[data-value-line]")]
      .filter((line) => line.querySelector("button") && line.getBoundingClientRect().height > 0)
      .map((line) => {
        const row = line.closest<HTMLElement>("[data-definition]")!;
        const label = row.querySelector("dt")!.getBoundingClientRect();
        const [value, button] = [line.firstElementChild!.getBoundingClientRect(), line.querySelector("button")!.getBoundingClientRect()];
        const style = getComputedStyle(row);
        const room = parseFloat(style.paddingTop) + parseFloat(style.paddingBottom);
        return {
          height: Math.round(row.getBoundingClientRect().height),
          needs: Math.ceil(Math.max(parseFloat(style.minHeight) || 0, Math.max(label.height, value.height, button.height) + room)),
          sameLine: button.top < value.bottom && value.top < button.bottom,
          gap: Math.round(button.left - value.right),
        };
      }),
  );

test("a to-do's owner and day are each on one line with Change beside the value, with the menu open, as icons, and just after changing from one to the other", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "work/open");
  // A to-do with one owner, whose owner and day both have Change.
  const both = page.getByRole("complementary").locator("[data-value-line] button");
  await expect(both.first()).toBeVisible();
  for (const row of await page.locator("[data-cursor-row]").all()) {
    await row.locator("[data-row-title] a").first().click();
    const title = await row.locator("[data-row-title] a").first().innerText();
    await expect(page.getByRole("complementary", { name: title })).toBeVisible();
    await expect(both.first()).toBeVisible();
    if ((await both.count()) === 2) break;
  }
  await expect(both).toHaveCount(2);
  const held = async (when: string) => {
    const rows = await buttonRows(page);
    expect(rows).toHaveLength(2);
    for (const row of rows) {
      // The two stand on one baseline, so their heights overlap by a pixel or two less than the taller of them.
      expect(row.height, `${when}: ${JSON.stringify(row)}`).toBeLessThanOrEqual(row.needs + 4);
      expect(row.sameLine, when).toBe(true);
      expect(row.gap, when).toBeGreaterThanOrEqual(0);
      expect(row.gap, when).toBeLessThanOrEqual(16);
    }
  };
  await held("with the menu open");
  const open = shot("todo-pane-menu-open");
  if (open) await page.screenshot({ path: open });
  const menu = page.getByRole("navigation", { name: "Views" });
  const toggle = page.locator("[data-sidebar-toggle]");
  await toggle.click();
  await held("just after changing to icons");
  await expect.poll(async () => Math.round((await menu.boundingBox())!.width)).toBe(64);
  await held("as icons");
  const icons = shot("todo-pane-icons");
  if (icons) await page.screenshot({ path: icons });
  await toggle.click();
  await held("just after changing back");
  await expect.poll(async () => Math.round((await menu.boundingBox())!.width)).toBe(232);
  await held("with the menu open again");
});

/** What scrolls down the page beside the menu: the page itself, and any part of it with a bar of its own but the panel
 * beside a list, whose details scroll inside it so that it stays in view (S-2949). */
const bars = (page: Page) =>
  page.evaluate(() => {
    const root = document.documentElement;
    const parts = [...document.querySelectorAll<HTMLElement>("main *")]
      .filter((el) => ["auto", "scroll"].includes(getComputedStyle(el).overflowY) && el.scrollHeight > el.clientHeight + 1 && el.getBoundingClientRect().height > 0 && !el.parentElement?.matches("[data-detail-pane]"))
      .map((el) => `${el.tagName.toLowerCase()}.${el.className}`);
    return { page: root.scrollHeight > root.clientHeight + 1, parts, sideways: root.scrollWidth - window.innerWidth };
  });

test("a to-do whose words are a long sentence is readable open beside its list: its title is three lines at most and one link, its owner and day keep Change by the value, and only the page and that panel scroll", async ({ page, baseURL }) => {
  test.setTimeout(120_000);
  const headers = { Authorization: "Bearer e2e-token" };
  const items = await (await page.request.get(new URL("api/open-items", baseURL).href, { headers })).json();
  const people = await (await page.request.get(new URL("api/people", baseURL).href, { headers })).json();
  const me = people.find((p: { is_pm?: boolean }) => p.is_pm)?.id;
  const chosen = items.actions.find((a: { due: string | null; needs_date: boolean; owners: Array<{ person: string }> }) => a.due && !a.needs_date && a.owners.length === 1 && a.owners[0].person !== me);
  const long = "Tell the bindery that parcel 4471-0098-2265-1180 and parcel 4471-0098-2265-1181 are both to be left with the porter at the side gate before the hall opens, since the front desk is shut until the afternoon and nobody can sign for them there";
  for (const a of items.actions) if (a.id === chosen.id) a.text = long;
  await page.route(/\/api\/open-items(\?.*)?$/, (route) => route.fulfill({ json: items }));
  await page.route(/\/api\/knowledge\/learned(\?.*)?$/, (route) => route.fulfill({ json: { lines: [{ signal: "SIG-1", kind: "sent_back", changeset: null, refs: [chosen.id], state: "nothing", entry: null }] } }));
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "work/open");
  const pane = page.getByRole("complementary", { name: long });
  await page.locator("[data-row-title] a", { hasText: "Tell the bindery" }).first().click();
  await expect(pane.locator("[data-value-line] button")).toHaveCount(2);
  const toggle = page.locator("[data-sidebar-toggle]");
  const menu = page.getByRole("navigation", { name: "Views" });
  for (const size of [{ width: 1440, height: 900 }, { width: 1280, height: 870 }, { width: 1024, height: 670 }]) {
    await page.setViewportSize(size);
    for (const wide of [true, false]) {
      const width = Math.round((await menu.boundingBox())!.width);
      if (width > 64 !== wide) await toggle.click();
      await expect.poll(async () => Math.round((await menu.boundingBox())!.width) > 200).toBe(wide);
      const at = `${size.width}px, menu ${wide ? "open" : "as icons"}`;
      // With the menu open in a narrow window the details lie over the list, from the next draw on.
      await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
      await expect(pane, at).toBeVisible();
      for (const row of await buttonRows(page)) {
        expect(row.sameLine, `${at}: ${JSON.stringify(row)}`).toBe(true);
        expect(row.height, at).toBeLessThanOrEqual(row.needs + 4);
      }
      const title = await pane.getByRole("heading", { level: 2 }).first().evaluate((h) => {
        const link = h.querySelector("a")!;
        const clamp = h.querySelector<HTMLElement>("[data-clamp]")!;
        return { lines: Math.round(clamp.getBoundingClientRect().height / parseFloat(getComputedStyle(clamp).lineHeight)), line: getComputedStyle(link).textDecorationLine, links: h.querySelectorAll("a").length, words: link.textContent };
      });
      expect(title, at).toEqual({ lines: expect.any(Number), line: "none", links: 1, words: long });
      expect(title.lines, at).toBeLessThanOrEqual(3);
      await expect(page.getByText("Couldn't learn from this; it applies to this to-do only."), at).toHaveCount(1);
      const seen = await bars(page);
      expect(seen.parts, at).toEqual([]);
      expect(seen.sideways, at).toBeLessThanOrEqual(0);
      const path = shot(`todo-pane-long-${size.width}-${wide ? "menu" : "icons"}`);
      if (path) await page.screenshot({ path });
    }
  }
  // Under the pointer the title is underlined, as every other row's title is.
  const link = pane.getByRole("heading", { level: 2 }).first().getByRole("link");
  await link.hover();
  expect(await link.evaluate((a) => getComputedStyle(a).textDecorationLine)).toBe("underline");
  // A value too long for Change beside it: Change goes under it, its words at the value's own edge.
  const under = await pane.locator("[data-value-line]").first().evaluate((line) => {
    line.firstElementChild!.textContent = "The people at the bindery, the courier and the porter at the side gate together";
    const button = line.querySelector("button")!;
    const left = (el: Element) => {
      const words = document.createRange();
      words.selectNodeContents(el);
      return words.getBoundingClientRect().left;
    };
    return { below: button.getBoundingClientRect().top >= line.firstElementChild!.getBoundingClientRect().bottom - 4, off: Math.round(Math.abs(left(button) - left(line.firstElementChild!))) };
  });
  expect(under).toEqual({ below: true, off: expect.any(Number) });
  expect(under.off).toBeLessThanOrEqual(2);
  // Under 1024px there is no pane: the to-do's own page holds the same rows, and scrolls by the page alone.
  await page.setViewportSize({ width: 1000, height: 670 });
  await openScreen(page, `records/action/${chosen.id}`);
  await expect(page.locator("[data-value-line] button")).toHaveCount(2);
  for (const pressed of [false, true]) {
    if (pressed && (await toggle.isVisible())) await toggle.click();
    const rows = await buttonRows(page);
    expect(rows).toHaveLength(2);
    for (const row of rows) expect(row.sameLine, `1000px: ${JSON.stringify(row)}`).toBe(true);
    expect((await bars(page)).parts).toEqual([]);
    const path = shot(`todo-page-1000-${pressed ? "menu" : "first"}`);
    if (path) await page.screenshot({ path });
  }
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("a to-do's grey line starts at its title's edge, and its day, side and reminder stand on one line of writing", async ({ page }) => {
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page, "work/open");
    const rows = await page.evaluate(() => {
      /** The bottom of a part's words, by a mark of no size put where its text stands. */
      const baseline = (el: Element) => {
        const mark = document.createElement("span");
        mark.style.cssText = "display:inline-block;width:0;height:0;vertical-align:baseline";
        let into: Element = el;
        for (const text of [...el.querySelectorAll("*"), el]) if ([...text.childNodes].some((n) => n.nodeType === 3 && n.textContent!.trim())) into = text;
        into.append(mark);
        const y = mark.getBoundingClientRect().bottom;
        mark.remove();
        return y;
      };
      const words = (el: Element) => {
        const range = document.createRange();
        range.selectNodeContents(el);
        return range.getClientRects()[0];
      };
      return [...document.querySelectorAll<HTMLElement>("[data-cursor-row]")].map((row) => {
        const title = row.querySelector("[data-row-title] a")!;
        const meta = row.querySelector('[class*="_meta_"]');
        if (!meta || !meta.textContent!.trim()) return null;
        const parts = [...meta.querySelectorAll("[data-side-mark], [data-due], [data-tag], button")].filter((el) => el.getClientRects().length > 0);
        const first = words(meta).top;
        const top = parts.filter((el) => Math.abs(el.getBoundingClientRect().top - first) < 12);
        const lines = top.map(baseline);
        return { text: meta.textContent, edge: Math.abs(words(title).left - words(meta).left), apart: lines.length ? Math.max(...lines) - Math.min(...lines) : 0, parts: lines.length };
      });
    });
    const seen = rows.filter((r) => r !== null);
    expect(seen.length).toBeGreaterThan(0);
    expect(seen.some((r) => r.parts > 1)).toBe(true);
    for (const row of seen) {
      expect(row.edge, `${width}px: ${row.text}`).toBeLessThanOrEqual(1);
      expect(row.apart, `${width}px: ${row.text}`).toBeLessThanOrEqual(0.5);
    }
    const path = shot(`todos-${width}`);
    if (path) await page.screenshot({ path });
  }
});
