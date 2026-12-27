import { expect, test } from "vitest";
import en from "../wording/en.json";
import { heldWords } from "../components/ScheduleEntry";
import { deliveryTitle } from "./deliveries";
import { entry } from "./schedule-fixtures";

const words = en as Record<string, string>;
const tn = ((key: string, n: number) => (words[`${key}.${n === 1 ? "one" : "other"}`] ?? key).replace("{n}", String(n))) as Parameters<typeof heldWords>[1];

test("a delivery is titled by what is in it, then the shop; a title that names no contents stays as it is (S-2840)", () => {
  expect(deliveryTitle("Corner shop delivery: a pair of shoes")).toBe("A pair of shoes \u00b7 Corner shop delivery");
  expect(deliveryTitle("Corner shop delivery")).toBe("Corner shop delivery");
  expect(deliveryTitle("Corner shop delivery: ")).toBe("Corner shop delivery: ");
});

test("what some days hold is counted by its kind, one delivery over several days once, and what was called off not at all (S-2840)", () => {
  const parcel = entry({ title: "Parcel", snapshot: "D-1", kind: "delivery" });
  const second = entry({ title: "Parcel 2", snapshot: "D-2", kind: "delivery" });
  const meeting = entry({ title: "Standup", snapshot: "M-1" });
  const off = entry({ title: "Off", snapshot: "M-2", cancelled: true });
  expect(heldWords([{ all_day: [parcel, second], timed: [meeting] }, { all_day: [parcel], timed: [off] }], tn)).toEqual(["1 entry", "2 deliveries"]);
  expect(heldWords([{ all_day: [], timed: [] }], tn)).toEqual([]);
});
