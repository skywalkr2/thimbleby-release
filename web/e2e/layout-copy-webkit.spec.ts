// What a layout must hold in WebKit, the engine of the Mac app's window, as well as in Chromium: Today's columns at a narrow, a middle
// and a wide window (design 7.7), a to-do's grey line under its title (7.5), and the rows of a record's page that have a button after
// their value (7.12). Every size is measured in the page. The project `copy-webkit` runs it in WebKit and `layout-chromium` in
// Chromium, on the same server.
import { TEXT_ZOOM } from "../src/lib/theme";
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

/** The "Filter by side" box as the window draws it now: how the picked name stands in it, and what it leaves the parts beside it. */
const sideBox = async (page: Page) => {
  // The layout follows the window through a listener, so it is read once two frames have been drawn.
  await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
  await expect(page.locator("[data-side-current]:visible")).toHaveCount(1);
  return page.evaluate(() => {
    const drawn = (s: string) => [...document.querySelectorAll<HTMLElement>(s)].find((el) => el.getBoundingClientRect().width > 0);
    const control = drawn("[data-side-control]")!;
    const [select, shown] = [control.querySelector<HTMLElement>("[data-side-select]")!, control.querySelector<HTMLElement>("[data-side-current]")!];
    const [box, room] = [select, shown].map((el) => el.getBoundingClientRect());
    const words = document.createRange();
    words.selectNodeContents(shown);
    const said = words.getBoundingClientRect();
    const clips = getComputedStyle(shown).overflowX !== "visible";
    const beside = ["[data-search-field]", "[data-status]"].map((s) => [s, drawn(`header ${s}`)?.getBoundingClientRect()] as const);
    return {
      box: `${Math.round(box.width)}x${Math.round(box.height)}`,
      strip: !control.closest("header"),
      lines: new Set([...words.getClientRects()].map((r) => Math.round(r.top))).size,
      cut: shown.scrollWidth > shown.clientWidth,
      crosses: room.right > box.right || room.left < box.left || said.bottom > box.bottom || said.top < box.top || (!clips && said.right > box.right),
      overlap: beside.find(([, r]) => r && r.left < box.right - 0.5 && r.right > box.left + 0.5)?.[0],
      hover: control.title,
      search: Math.round(beside[0][1]?.width ?? 0),
      status: Math.round(beside[1][1]?.width ?? 0),
      wordCut: [...document.querySelectorAll<HTMLElement>("header [data-status-word]")].some((el) => el.scrollWidth > el.clientWidth),
      sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    };
  });
};

test("the side picked stands on one line in its box at every width and text size: whole up to 24 characters from 1280px, a longer one cut with its whole name on hover (S-3201)", async ({ page }) => {
  test.setTimeout(240_000);
  let name = "";
  await page.route("**/api/setup/business", async (route) => {
    const asked = await route.fetch();
    await route.fulfill({ response: asked, json: { ...(await asked.json()), business: true, unassigned: false, sides: [{ project: "PRJ-900", name, kind: "business" }] } });
  });
  const FITS = "Harbor Street Books Ltd.";
  expect(FITS).toHaveLength(24);
  const wrong: string[] = [];
  for (name of ["Meridian Press LLC", FITS, "Harbor Street Books and Stationery Shops"]) {
    await openScreen(page, "today");
    await page.evaluate(() => window.localStorage.setItem("cockpit:side-filter", "PRJ-900"));
    await page.goto("about:blank");
    await openScreen(page, "today");
    await expect(page.locator("[data-side-current]:visible")).toHaveText(name);
    for (const width of [390, 780, 1000, 1024, 1150, 1280, 1440, 2000]) {
      // The window draws a larger text size by zooming the page, which leaves the layout that much less width.
      for (const zoom of [TEXT_ZOOM.normal, TEXT_ZOOM.larger, TEXT_ZOOM.largest]) {
        const room = Math.round(width / zoom);
        if (room < 390) continue;
        await page.setViewportSize({ width: room, height: 900 });
        const at = `${name.length} letters, ${width}px, text x${zoom}`;
        const seen = await sideBox(page);
        if (process.env.MEASURE) console.log(`M ${at}: ${JSON.stringify(seen)}`);
        if (seen.crosses) wrong.push(`${at}: outside its box`);
        if (seen.sideways > 0) wrong.push(`${at}: the page is ${seen.sideways}px too wide`);
        if (seen.strip) {
          if (seen.cut) wrong.push(`${at}: cut in the strip`);
          continue;
        }
        if (seen.lines !== 1) wrong.push(`${at}: ${seen.lines} lines`);
        if (room >= 1024 && seen.wordCut) wrong.push(`${at}: the status word is cut in ${seen.status}px`);
        if (seen.overlap) wrong.push(`${at}: over ${seen.overlap}`);
        if (room >= 1280 && name.length <= 24 && seen.cut) wrong.push(`${at}: cut in ${seen.box}`);
        if (seen.hover !== name) wrong.push(`${at}: on hover "${seen.hover}"`);
      }
    }
  }
  expect(wrong).toEqual([]);
});

/** Each row of a record's page with a button after its value: how tall the row is, how tall its words and button need it to be, and how
 * far the button's words end from the row's right edge. */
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
        const words = document.createRange();
        words.selectNodeContents(line.querySelector("button")!);
        return {
          height: Math.round(row.getBoundingClientRect().height),
          needs: Math.ceil(Math.max(parseFloat(style.minHeight) || 0, Math.max(label.height, value.height) + room, button.height)),
          sameLine: button.top < value.bottom && value.top < button.bottom,
          overlaps: button.left < value.right - 1,
          fromEdge: Math.round(row.getBoundingClientRect().right - parseFloat(style.paddingRight) - words.getBoundingClientRect().right),
          weight: getComputedStyle(line.querySelector("button")!).fontWeight,
        };
      }),
  );
type ButtonRow = Awaited<ReturnType<typeof buttonRows>>[number];

/** "Change" stands at the right edge of every row, on the value's first line, in one weight (S-3147). */
const atTheEdge = (rows: ButtonRow[], at: string) => {
  for (const row of rows) {
    expect(row.sameLine, `${at}: ${JSON.stringify(row)}`).toBe(true);
    expect(row.overlaps, at).toBe(false);
    expect(Math.abs(row.fromEdge), `${at}: ${JSON.stringify(row)}`).toBeLessThanOrEqual(1);
    expect(row.height, at).toBeLessThanOrEqual(row.needs + 1);
  }
  expect(new Set(rows.map((r) => r.weight)).size, at).toBe(1);
};

test("a to-do's owner, day and side are each on one line with Change at the right edge and one height, with the menu open, as icons, and just after changing from one to the other", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "work/open");
  // A to-do with one owner, whose owner, day and side all have Change.
  const every = page.getByRole("complementary").locator("[data-value-line] button");
  await expect(every.first()).toBeVisible();
  for (const row of await page.locator("[data-cursor-row]").all()) {
    await row.locator("[data-row-title] a").first().click();
    const title = await row.locator("[data-row-title] a").first().innerText();
    await expect(page.getByRole("complementary", { name: title })).toBeVisible();
    await expect(every.first()).toBeVisible();
    if ((await every.count()) === 3) break;
  }
  await expect(every).toHaveCount(3);
  const held = async (when: string) => {
    const rows = await buttonRows(page);
    expect(rows).toHaveLength(3);
    atTheEdge(rows, when);
    const heights = rows.map((r) => r.height);
    expect(Math.max(...heights) - Math.min(...heights), `${when}: ${heights}`).toBeLessThanOrEqual(1);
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

test("a to-do whose words are a long sentence is readable open beside its list: its title is three lines at most and one link, its owner, day and side keep Change at the right edge, and only the page and that panel scroll", async ({ page, baseURL }) => {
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
  await expect(pane.locator("[data-value-line] button")).toHaveCount(3);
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
      atTheEdge(await buttonRows(page), at);
      const title = await pane.getByRole("heading", { level: 2 }).first().evaluate((h) => {
        const link = h.querySelector("a")!;
        const clamp = h.querySelector<HTMLElement>("[data-clamp]")!;
        return { lines: Math.round(clamp.getBoundingClientRect().height / parseFloat(getComputedStyle(clamp).lineHeight)), line: getComputedStyle(link).textDecorationLine, links: h.querySelectorAll("a").length, words: link.textContent };
      });
      expect(title, at).toEqual({ lines: expect.any(Number), line: "none", links: 1, words: long });
      expect(title.lines, at).toBeLessThanOrEqual(3);
      await expect(page.getByText("Nothing in it to learn for future to-dos."), at).toHaveCount(1);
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
  // A value too long for one line goes on under itself, and Change keeps its place on the first line at the edge.
  await pane.locator("[data-value-line]").first().evaluate((line) => {
    line.firstElementChild!.textContent = "The people at the bindery, the courier and the porter at the side gate together";
  });
  const grown = await buttonRows(page);
  expect(grown[0].height).toBeGreaterThan(grown[1].height + 10);
  atTheEdge(grown, "a long value");
  // Under 1024px there is no pane: the to-do's own page holds the same rows, and scrolls by the page alone.
  await page.setViewportSize({ width: 1000, height: 670 });
  await openScreen(page, `records/action/${chosen.id}`);
  await expect(page.locator("[data-value-line] button")).toHaveCount(3);
  for (const pressed of [false, true]) {
    if (pressed && (await toggle.isVisible())) await toggle.click();
    const rows = await buttonRows(page);
    expect(rows).toHaveLength(3);
    atTheEdge(rows, "1000px");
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
