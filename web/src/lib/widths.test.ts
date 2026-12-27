import postcss from "postcss";
import { expect, test } from "vitest";
import { clientWidth, marked } from "../../client-width";
import { belowOf, BOTH_MIN, COLUMN_GAP, COLUMN_MIN, LIST_MIN, MENU_FROM, PANE_FROM, WIDTHS } from "./widths";

const styles = (css: string) => postcss([clientWidth()]).process(css, { from: undefined }).css.replace(/\s+/g, " ").trim();

test("two columns need the list's room, the other column's and the gap, and the menu gives way before the second column does (S-2824)", () => {
  expect(BOTH_MIN).toBe(LIST_MIN + COLUMN_GAP + COLUMN_MIN);
  expect(PANE_FROM).toBeLessThan(MENU_FROM);
  // The window's first size, less a wide scroll bar, still holds both beside the whole menu.
  expect(MENU_FROM).toBeLessThanOrEqual(1280 - 17);
});

test("the page is marked with each listed width it is below (S-2824)", () => {
  expect(belowOf(5000)).toBe("");
  expect(belowOf(1279).split(" ")).toEqual(WIDTHS.filter((w) => w >= 1280).map(String));
  expect(belowOf(1280).split(" ")).not.toContain("1280");
});

test("a width query becomes the page's own mark, the same width from below and from above (S-2824)", () => {
  expect(styles("@media (max-width: 1023px) { .a, .b:hover { color: red } }")).toBe(
    '.a:where(:root[data-below~="1024"], :root[data-below~="1024"] *), .b:hover:where(:root[data-below~="1024"], :root[data-below~="1024"] *) { color: red }',
  );
  expect(styles("@media (max-width: 1023.98px) { .a { color: red } }")).toContain('[data-below~="1024"]');
  expect(styles("@media (min-width: 1024px) { .a { color: red } }")).toContain(':root:not([data-below~="1024"])');
  expect(marked(".a::before", ["!"])).toBe(".a!::before");
});

test("what is not about the width is left alone, and a width nobody listed stops the build (S-2824)", () => {
  for (const css of ["@media (prefers-reduced-motion: reduce) { .a { color: red } }", "@media print { .a { color: red } }", "@media (min-width: 768px) { .a { color: red } }"]) expect(styles(css)).toBe(css);
  expect(() => styles("@media (max-width: 777px) { .a { color: red } }")).toThrow(/777px/);
});
