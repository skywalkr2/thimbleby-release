import { describe, expect, it } from "vitest";
import en from "../wording/en.json";
import type { S } from "./api";
import { relationToYou, whoTheyAre } from "./people-who";

describe("how somebody relates to the person", () => {
  const t = (key: string) => (en as Record<string, string>)[key];

  it("is said to the person, however it was kept", () => {
    expect(relationToYou("my sister", t)).toBe("your sister");
    expect(relationToYou("My child", t)).toBe("your child");
    expect(relationToYou("our plumber", t)).toBe("your plumber");
  });

  it("leaves words that name no owner, or somebody else's, as they are", () => {
    for (const kept of ["landlord", "Dana's sister", "mystery reader", "your doctor", ""]) expect(relationToYou(kept, t)).toBe(kept);
  });
});

describe("who somebody is, on a line", () => {
  const t = (key: string, vars: Record<string, string | number> = {}) => (en as Record<string, string>)[key].replace(/\{(\w+)\}/g, (_, k: string) => String(vars[k]));
  const firm = { project: "PRJ-firm", name: "Orchard Press" } as S["SideView"];
  const shop = { sides: ["PRJ-firm"], role: null, relation: null, side: "business" } as unknown as S["PersonView"];

  it("never gives the side they are on as their role (S-3215)", () => {
    expect(whoTheyAre(shop, "PRJ-me", [firm], t)).toBe("");
    expect(whoTheyAre({ ...shop, role: "Printer" }, "PRJ-me", [firm], t)).toBe("Printer at Orchard Press");
  });
});
