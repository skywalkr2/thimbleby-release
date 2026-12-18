// Density is carried by tokens (design 7.14, "Density"): a screen never sets a row's padding itself, so Compact reaches every
// list built on the shared row, and Compact's line heights stay legible.
import { readFileSync } from "node:fs";
import { expect, test } from "vitest";

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");
const tokens = read("../theme/tokens.css");
const compact = tokens.slice(tokens.indexOf(':root[data-density="compact"]'));
const block = compact.slice(0, compact.indexOf("}"));

test("the queue and the shared row take their padding and line heights from the density tokens", () => {
  expect(read("../components/Today.module.css")).not.toMatch(/--row-py\s*:/);
  const row = read("./Row.module.css");
  expect(row).toMatch(/padding: var\(--row-py\)/);
  expect(row).toMatch(/line-height: var\(--row-lh-title\)/);
  expect(row).toMatch(/margin: var\(--row-meta-gap\) 0 0/);
  expect(row).toMatch(/line-height: var\(--row-lh-meta\)/);
});

test("Compact sets every row density token, and keeps text at 1.3 times its size or more", () => {
  for (const name of ["--row-py", "--row-meta-gap", "--row-lh-title", "--row-lh-meta"]) expect(block, name).toContain(`${name}:`);
  const px = (name: string) => Number(new RegExp(`${name}:\\s*(\\d+)px`).exec(block)![1]);
  expect(px("--row-lh-title") / 15, "title text is 15px").toBeGreaterThanOrEqual(1.3);
  expect(px("--row-lh-meta") / 13, "meta text is 13px").toBeGreaterThanOrEqual(1.3);
});

test("a touch screen keeps its 44px targets in Compact", () => {
  const coarse = tokens.slice(tokens.indexOf("@media (pointer: coarse)"));
  const rule = coarse.slice(0, coarse.indexOf("\n  }"));
  expect(rule).toContain(':root[data-density="compact"]');
  expect(rule).toMatch(/--btn-h: var\(--tap-min\)/);
  expect(rule).toMatch(/--input-h: var\(--tap-min\)/);
});
