// What the walk of the main screens looks for (S-2810), measured in the page and never read from a picture: a sideways scroll, a row far
// taller than what it holds, words that run past their row, and a panel that is cut off.
import type { Page } from "@playwright/test";

/** The rows of every kind: a list's, a record's fact, a table's. */
const ROWS = "[data-row], [data-cursor-row], [data-definition], tbody tr";

/** What is wrong with the page as it stands, each in one line that names the row by its words. */
export const pageFaults = (page: Page): Promise<string[]> =>
  page.evaluate((rowsOf) => {
    const faults: string[] = [];
    const root = document.documentElement;
    if (root.scrollWidth > root.clientWidth + 1) faults.push(`the page scrolls sideways by ${root.scrollWidth - root.clientWidth}px`);
    const named = (el: Element) => `"${(el.textContent ?? "").replace(/\s+/g, " ").trim().slice(0, 60)}"`;
    /** Hidden for the eye on purpose: words for a screen reader, or a part not drawn, as what a closed fold holds. */
    const unseen = (el: Element) => {
      if (!el.checkVisibility()) return true;
      const style = getComputedStyle(el);
      return style.visibility === "hidden" || style.opacity === "0" || (style.position === "absolute" && el.getBoundingClientRect().width <= 1);
    };
    for (const row of document.querySelectorAll<HTMLElement>(rowsOf)) {
      const box = row.getBoundingClientRect();
      if (box.height < 1 || box.width < 1) continue;
      const pieces: Array<{ top: number; bottom: number; words: string }> = [];
      const walker = document.createTreeWalker(row, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        if (node instanceof Element) {
          if (!node.matches("button, input, select, textarea, img, svg, [data-pill]") || unseen(node)) continue;
          const r = node.getBoundingClientRect();
          if (r.height <= 1 || r.width <= 1) continue;
          // A button drawn taller than its words is not taller for what it holds: it counts as its words, with the room of a usual button.
          const words = document.createRange();
          words.selectNodeContents(node);
          const inside = words.getBoundingClientRect();
          const spare = node.matches("button, [data-pill]") && inside.height > 0 ? Math.max(0, (r.height - Math.max(inside.height + 24, 44)) / 2) : 0;
          pieces.push({ top: r.top + spare, bottom: r.bottom - spare, words: named(node) });
          continue;
        }
        if (!node.textContent!.trim()) continue;
        // Words cut on purpose (a clamp, an ellipsis) or scrolled count as far as the box that cuts them.
        let hidden = false;
        let [top, right, bottom] = [-Infinity, Infinity, Infinity];
        for (let up = node.parentElement; up && up !== row; up = up.parentElement) {
          if (unseen(up)) hidden = true;
          const style = getComputedStyle(up);
          if (/hidden|clip|auto|scroll/.test(style.overflowX + style.overflowY) && style.display !== "inline") {
            const r = up.getBoundingClientRect();
            [top, right, bottom] = [Math.max(top, r.top), Math.min(right, r.right), Math.min(bottom, r.bottom)];
          }
        }
        if (hidden) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        for (const r of range.getClientRects()) {
          if (r.width < 1 || r.height < 1 || r.top >= bottom || r.bottom <= top) continue;
          const piece = { top: Math.max(r.top, top), bottom: Math.min(r.bottom, bottom), words: `"${node.textContent!.trim().slice(0, 40)}"` };
          pieces.push(piece);
          const under = Math.round(piece.bottom - box.bottom);
          const beside = Math.round(Math.min(r.right, right) - box.right);
          if (under > 1) faults.push(`words run ${under}px under their row: ${piece.words} in ${named(row)}`);
          if (beside > 1) faults.push(`words run ${beside}px past their row's side: ${piece.words} in ${named(row)}`);
        }
      }
      if (!pieces.length) continue;
      // The largest stretch of the row with nothing in it, from its top edge to its bottom one.
      pieces.sort((a, b) => a.top - b.top);
      let [reached, hole, after] = [box.top, 0, ""];
      for (const piece of pieces) {
        if (piece.top - reached > hole) [hole, after] = [piece.top - reached, `above ${piece.words}`];
        reached = Math.max(reached, piece.bottom);
      }
      if (box.bottom - reached > hole) [hole, after] = [box.bottom - reached, "at its foot"];
      if (hole > 40) faults.push(`a row is ${Math.round(box.height)}px high with ${Math.round(hole)}px of nothing ${after}: ${named(row)}`);
    }
    return [...new Set(faults)];
  }, ROWS);

/** Whether a panel that opened is seen whole: inside the window, and not cut off by a part it stands in. The page is asked what is drawn at
 * points all over the panel, so a panel that is there and never painted is told from one that is. */
export const panelFaults = (page: Page, selector: string): Promise<string[]> =>
  page.evaluate((find) => {
    const panel = [...document.querySelectorAll<HTMLElement>(find)].find((el) => el.getClientRects().length > 0);
    if (!panel) return [`no panel is open (${find})`];
    const box = panel.getBoundingClientRect();
    const faults: string[] = [];
    const [width, height] = [document.documentElement.clientWidth, window.innerHeight];
    if (box.left < -1 || box.right > width + 1 || box.top < -1 || box.bottom > height + 1)
      faults.push(`the panel leaves the window: ${Math.round(box.left)} to ${Math.round(box.right)} of ${width}, ${Math.round(box.top)} to ${Math.round(box.bottom)} of ${height}`);
    let [seen, asked] = [0, 0];
    for (let down = 0; down < 9; down++)
      for (const across of [0.1, 0.5, 0.9]) {
        const [x, y] = [box.left + box.width * across, box.top + 4 + ((box.height - 8) * down) / 8];
        if (x < 0 || y < 0 || x >= width || y >= height) continue;
        asked++;
        const at = document.elementFromPoint(x, y);
        if (at && (panel.contains(at) || at.contains(panel))) seen += panel.contains(at) ? 1 : 0;
      }
    // A part the panel stands in and that clips cuts the panel off in some versions of the Mac's engine and not in others, also in the
    // direction it doesn't clip. So a smaller one is a fault wherever it is found, drawn whole here or not.
    let fixed = getComputedStyle(panel).position === "fixed";
    let floats = getComputedStyle(panel).position === "absolute";
    for (let up = panel.parentElement; up && up !== document.body && up !== document.documentElement; up = up.parentElement) {
      const style = getComputedStyle(up);
      const holds = style.position !== "static" || style.transform !== "none" || style.filter !== "none";
      if (fixed && style.transform === "none" && style.filter === "none") continue;
      if (floats && !holds) continue;
      const r = up.getBoundingClientRect();
      if (/hidden|clip|auto|scroll/.test(style.overflowX + style.overflowY) && (r.height < box.height - 1 || r.width < box.width - 1))
        faults.push(`the panel stands in <${up.tagName.toLowerCase()}>, ${Math.round(r.width)} by ${Math.round(r.height)}px, which clips: the panel is ${Math.round(box.width)} by ${Math.round(box.height)}px`);
      fixed = style.position === "fixed";
      floats = style.position === "absolute";
    }
    if (seen < asked) faults.push(`the panel is cut off: ${seen} of ${asked} points of its ${Math.round(box.height)}px are drawn`);
    return faults;
  }, selector);

/** Draws every scroll bar at a width of its own, in both engines: 16 is a Mac set to always show them, 0 one whose bars lie over the page.
 * The page refuses a style element, so the rule goes in as a sheet the page adopts. Called before the first page is opened. */
export const showBars = (page: Page, px = 16) =>
  page.addInitScript((wide) => {
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(`::-webkit-scrollbar { width: ${wide}px; height: ${wide}px; background: #ddd } ::-webkit-scrollbar-thumb { background: #999 }`);
    document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
  }, px);

/** What the seed for the walk made (`tests/e2e_mac_screens.py`). */
export type Seeded = { side: string; bare: string; projects: string[]; paused: string[]; reason: string; people: string[]; waits_on: string; deliveries: number };
export const seeded = async (page: Page, baseURL: string | undefined): Promise<Seeded> => (await page.request.get(new URL("__e2e/mac-screens", baseURL).href)).json();
