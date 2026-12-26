import { describe, expect, it } from "vitest";
import { pageEnd } from "./page-foot";

describe("where the page ends", () => {
  it("is the end of what the page holds, not of what an open menu holds open", () => {
    expect(pageEnd(600, 3000, 560)).toBe(3040);
    expect(pageEnd(-2190, 2770, 560)).toBe(20);
  });
  it("is the top for a page shorter than the window", () => {
    expect(pageEnd(-2470, 2770, 560)).toBe(0);
  });
});
