// What is measured on one step of setup at the sizes people have (S-3106, S-3157): the header reaches the window's right edge with a
// scroll bar that takes room, nothing moves between a window tall enough for the step and one it scrolls in, no step is wider than the
// window, and in a small window the step's heading and its first field stand above the footer with the steps in one line that opens.
// With SHOT_DIR each step is also pictured at each size, light and dark.
import type { Page } from "@playwright/test";

/** The sizes a step is looked at: a wide window, a tablet's, the two small windows of a laptop, and two phones. */
export const SIZES = [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 920, height: 680 },
  { width: 911, height: 600 },
  { width: 390, height: 844 },
  { width: 375, height: 812 },
];
/** The two sizes every story's own check is made at. */
export const WIDE = SIZES[0];
export const PHONE = SIZES[5];

const PICTURED = [1440, 1024, 920, 390];

/** Where the header, its words and the step stand now, from the page itself. */
const places = (page: Page) =>
  page.evaluate(() => {
    const left = (selector: string) => Math.round(document.querySelector(selector)?.getBoundingClientRect().left ?? -1);
    const root = document.documentElement;
    return {
      scrolls: root.scrollHeight > root.clientHeight,
      // The part of the window a scroll bar doesn't take: all of it when there is none.
      edge: root.clientWidth,
      header: Math.round(document.querySelector("[data-wizard] > header")?.getBoundingClientRect().right ?? -1),
      title: left("[data-wizard] > header h1"),
      heading: left("main#main h2"),
      footer: left("[data-step-footer] button"),
    };
  });

/** The step's heading, its first field, the line of steps and the footer in a small window, before anything is scrolled. */
const firstSight = (page: Page, first?: string) =>
  page.evaluate((first) => {
    window.scrollTo(0, 0);
    const box = (el: Element | null | undefined) => {
      const r = el?.getBoundingClientRect();
      return r ? { top: Math.round(r.top), bottom: Math.round(r.bottom), height: Math.round(r.height) } : null;
    };
    const main = document.querySelector("main#main");
    const foot = main?.querySelector("[data-step-footer]");
    const field = Array.from(main?.querySelectorAll(first ?? 'input:not([type="hidden"]), textarea, select, [data-ui="select"], [role="combobox"]') ?? []).find(
      (el) => !foot?.contains(el) && el.getClientRects().length > 0,
    );
    const list = document.querySelector('nav ol[id="walkthrough-steps"]');
    return {
      heading: box(main?.querySelector("h2")),
      field: box(field),
      footer: box(foot)?.top ?? window.innerHeight,
      steps: box(list?.closest("nav")),
      open: !!list && list.getClientRects().length > 0,
    };
  }, first);

/** What is wrong with the step on screen, one line each; the window is left as it was. */
export async function look(page: Page, name: string, opts: { /** What the step asks first when that is no field: a button to press. */ first?: string; /** What the step opens with has been answered: its next field stands after the instructions for it. */ underWay?: boolean } = {}): Promise<string[]> {
  const faults: string[] = [];
  const original = page.viewportSize();
  for (const { width, height } of SIZES) {
    const at = `${name} at ${width}×${height}`;
    await page.setViewportSize({ width, height });
    await page.evaluate(() => window.scrollTo(0, 0));
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    if (wide > 0) faults.push(`${at}: ${wide}px wider than the window`);
    if (height === 680 || height === 600) {
      const seen = await firstSight(page, opts.first);
      if (!seen.heading || seen.heading.top < 0 || seen.heading.bottom > seen.footer) faults.push(`${at}: the heading is out of sight (${JSON.stringify(seen)})`);
      if (!opts.underWay && seen.field && seen.field.bottom > seen.footer) faults.push(`${at}: the first field ends at ${seen.field.bottom}, under the footer's top at ${seen.footer}`);
      if (seen.open) faults.push(`${at}: the list of steps is open, ${seen.steps?.height}px high`);
      else if ((seen.steps?.height ?? 0) < 20 || (seen.steps?.height ?? 0) > 60) faults.push(`${at}: the line of steps is ${seen.steps?.height}px high`);
    }
    if (process.env.SHOT_DIR && PICTURED.includes(width)) {
      // The small window is pictured as it is; the others as tall as the step, so the whole of it is seen and no bar is drawn.
      const tall = await page.evaluate(() => document.documentElement.scrollHeight);
      if (height !== 680) await page.setViewportSize({ width, height: Math.max(height, tall) });
      for (const scheme of ["light", "dark"] as const) {
        await page.emulateMedia({ colorScheme: scheme });
        await page.screenshot({ path: `${process.env.SHOT_DIR}/${name}-${width}-${scheme}.png` });
      }
      await page.emulateMedia({ colorScheme: "light" });
    }
  }
  for (const width of [WIDE.width, 1024, 920]) {
    await page.setViewportSize({ width, height: 4000 });
    const still = await places(page);
    await page.setViewportSize({ width, height: 420 });
    const scrolled = await places(page);
    const at = `${name} at ${width}`;
    if (still.scrolls || !scrolled.scrolls) faults.push(`${at}: not measured, the step ${still.scrolls ? "scrolls at 4000 high" : "doesn't scroll at 420 high"}`);
    for (const [how, seen] of [["at rest", still], ["scrolling", scrolled]] as const)
      if (seen.header !== seen.edge) faults.push(`${at}, ${how}: the header ends at ${seen.header}, the window at ${seen.edge}`);
    for (const part of ["title", "heading", "footer"] as const)
      if (Math.abs(still[part] - scrolled[part]) > 1) faults.push(`${at}: the ${part} moves from ${still[part]} to ${scrolled[part]} when the step starts to scroll`);
  }
  if (original) await page.setViewportSize(original);
  return faults;
}
