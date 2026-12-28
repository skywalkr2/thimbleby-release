// The one guard for "nothing is wider than the window or cut off at the edge of the box that clips it", shared by the specs that measure a
// screen's width (`layout.spec.ts`, `handled.spec.ts`).
import type { Page } from "@playwright/test";

/** The page has laid itself out for its new size: it hears of one just before it draws the next frame, so a measure read at once is of
 * the layout for the size before. */
export const laidOut = (page: Page) => page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));

/** How wide the page and its body are against the window, and what sticks out past it without making the page scroll
 * or is wider than the nearest box that clips it (content a parent clips is as bad: it is cut off). Fixed layers and anything inside a box that scrolls itself are the
 * box's own business; so is text a cell ends in an ellipsis with its whole value as the title. */
export const overflow = (page: Page) =>
  page.evaluate(() => {
    const limit = window.innerWidth;
    const scrolls = (el: Element | null): boolean => {
      for (; el; el = el.parentElement) if (/auto|scroll/.test(getComputedStyle(el).overflowX)) return true;
      return false;
    };
    // Text that a table cell shortens on purpose is not cut off: it ends in an ellipsis and the cell's title holds the whole value.
    const shortened = (el: Element): boolean => {
      for (let up: Element | null = el; up; up = up.parentElement) {
        const style = getComputedStyle(up);
        if (style.overflowX === "hidden" && style.textOverflow === "ellipsis") return !!el.closest("[title]");
      }
      return false;
    };
    // The nearest ancestor that clips what is wider than itself.
    const clipper = (el: Element): Element | null => {
      for (let up = el.parentElement; up && up !== document.body; up = up.parentElement) if (/hidden|clip/.test(getComputedStyle(up).overflowX)) return up;
      return null;
    };
    const cut: string[] = [];
    for (const el of Array.from(document.querySelectorAll("body *"))) {
      const box = el.getBoundingClientRect();
      const clips = clipper(el);
      if (clips && box.width > 0 && box.height > 0 && getComputedStyle(el).position !== "fixed" && !scrolls(el) && !shortened(el)) {
        const room = clips.getBoundingClientRect().width;
        // A clipping box 1px wide or less is the visually-hidden pattern (text for a screen reader, cut off on purpose), not a layout fault.
        if (room > 1 && box.width > room + 1) cut.push(`${el.tagName.toLowerCase()}.${String(el.className).split(" ")[0]} is ${box.width.toFixed(1)} wide in a clipping box of ${room.toFixed(1)}`);
      }
      const parent = el.parentElement!.getBoundingClientRect();
      if (box.width > 0 && box.height > 0 && box.right > limit + 1 && parent.right <= limit + 1 && getComputedStyle(el).position !== "fixed" && !scrolls(el) && !shortened(el)) {
        cut.push(`${el.tagName.toLowerCase()}.${String(el.className).split(" ")[0]} reaches ${Math.round(box.right)}`);
      }
    }
    return { window: limit, page: document.documentElement.scrollWidth, body: document.body.scrollWidth, cut: cut.slice(0, 5) };
  });

export const tooWide = (found: Awaited<ReturnType<typeof overflow>>) => found.page > found.window || found.body > found.window || found.cut.length > 0;

/** Puts an element wider than the box that clips it on the page, wholly inside the window: what both specs' check must refuse. */
export const plantClipped = (page: Page) =>
  page.evaluate(() => {
    const box = document.createElement("div");
    box.setAttribute("data-planted", "");
    box.style.cssText = "overflow:hidden;width:200px;height:30px";
    const inner = document.createElement("div");
    inner.textContent = "wider than its box";
    inner.style.cssText = "width:300px;height:20px";
    box.append(inner);
    document.body.prepend(box);
  });
