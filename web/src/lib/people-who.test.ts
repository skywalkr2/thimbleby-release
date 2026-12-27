import { describe, expect, it } from "vitest";
import en from "../wording/en.json";
import { relationToYou } from "./people-who";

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
