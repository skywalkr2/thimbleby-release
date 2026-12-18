import { expect, test } from "vitest";
import { diffLines, pieces } from "./line-diff";

test("lines both texts have are unchanged and the rest are removed or added, in reading order", () => {
  const steps = diffLines(["a", "b", "c"], ["a", "x", "c"]);
  expect(steps.map((s) => `${s.kind}:${s.line}`)).toEqual(["same:a", "del:b", "add:x", "same:c"]);
});

test("a run of three or more unchanged lines folds, a shorter one does not", () => {
  const long = pieces(diffLines(["1", "2", "3", "4", "old"], ["1", "2", "3", "4", "new"]));
  expect(long[0]).toEqual({ kind: "same", lines: ["1", "2", "3", "4"], fold: true });
  const short = pieces(diffLines(["1", "2", "old"], ["1", "2", "new"]));
  expect(short[0]).toEqual({ kind: "same", lines: ["1", "2"], fold: false });
});

test("a text with nothing in common is all removed then all added", () => {
  expect(pieces(diffLines(["a"], ["b", "c"])).map((p) => p.kind)).toEqual(["del", "add", "add"]);
});
