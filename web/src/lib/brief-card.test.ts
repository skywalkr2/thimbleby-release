import { expect, test } from "vitest";
import type { S } from "./api";
import { fitsLead, inOrder, leadLines, opening, recordOf, todoOf, withoutRepeats, type Shown, type ShownGroup } from "./brief-card";

type Line = S["BriefLineView"];
const line = (over: Partial<Line> & { key: string; kind: string }): Line => ({ ready: false, you: false, closed: false, on_today_line: false, statement: "confirmed", ...over });
const shown = (key: string, record: string | null = null): Shown => ({ key, todo: null, record, words: key, when: "", side: null });
const group = (key: string, ...lines: string[]): ShownGroup => ({ key, lines: lines.map((x) => shown(x)), more: 0 });
const keys = (groups: ShownGroup[]) => groups.map((g) => `${g.key}:${g.lines.map((x) => x.key).join("")}`);

test("a morning is read from what to watch out for down to what Today holds, and an evening from what is still open", () => {
  const given = ["today", "changed", "prepare", "risk", "yes"].map((k) => group(k, "a"));
  expect(inOrder("morning", given).map((g) => g.key)).toEqual(["risk", "changed", "prepare", "yes", "today"]);
  const evening = ["tomorrow", "done", "moved", "carried", "waiting"].map((k) => group(k, "a"));
  expect(inOrder("evening", evening).map((g) => g.key)).toEqual(["carried", "done", "waiting", "moved", "tomorrow"]);
});

test("eleven lines open as five in three groups, one each and the room filled from the top, and the rest are counted", () => {
  const found = opening([group("risk", "a", "b", "c", "d"), group("changed", "e", "f", "g"), group("prepare", "h", "i"), group("yes", "j", "k")]);
  expect(keys(found.groups)).toEqual(["risk:abc", "changed:e", "prepare:h"]);
  expect(found.hidden).toBe(6);
});

test("room one group leaves goes to the next, and a fourth group waits behind the count", () => {
  const found = opening([group("risk", "a"), group("changed", "b", "c", "d", "e"), group("prepare", "f"), group("yes", "g"), group("today", "h")]);
  expect(keys(found.groups)).toEqual(["risk:a", "changed:bcd", "prepare:f"]);
  expect(found.hidden).toBe(3);
});

test("a single line that would be left over is shown, never counted", () => {
  const six = opening([group("risk", "a", "b", "c", "d", "e", "f")]);
  expect(keys(six.groups)).toEqual(["risk:abcdef"]);
  expect(six.hidden).toBe(0);
  const four = opening(["risk", "changed", "prepare", "yes"].map((k) => group(k, "a")));
  expect([four.groups.length, four.hidden]).toEqual([4, 0]);
});

test("the same thing shows once, in the earlier group, and never under the sentence that says it", () => {
  const groups: ShownGroup[] = [
    { key: "risk", more: 0, lines: [shown("dated", "fact:1"), shown("due", "action:9")] },
    { key: "changed", more: 0, lines: [shown("told", "fact:1"), shown("other", "fact:2")] },
    { key: "yes", more: 2, lines: [shown("remind", "action:9")] },
  ];
  expect(keys(withoutRepeats(groups, null))).toEqual(["risk:dateddue", "changed:other", "yes:"]);
  expect(keys(withoutRepeats(groups, shown("lead", "action:9"), ["other"]))).toEqual(["risk:dated", "yes:"]);
  // A second change to what the sentence is about is news of its own, in the sentence's group.
  const changes: ShownGroup[] = [{ key: "changed", more: 0, lines: [shown("moved", "event:1"), shown("room", "event:1")] }, { key: "prepare", more: 0, lines: [shown("next", "event:1")] }];
  expect(keys(withoutRepeats(changes, shown("moved", "event:1")))).toEqual(["changed:room"]);
});

test("the sentence is looked for among news, then what to watch out for, what is coming, what others closed, then details", () => {
  const brief = {
    sections: [
      { key: "changed", more: 0, lines: [line({ key: "fact", kind: "fact" }), line({ key: "closed", kind: "closed" }), line({ key: "gone", kind: "news", closed: true }), line({ key: "news", kind: "news" })] },
      { key: "prepare", more: 0, lines: [line({ key: "prepare", kind: "prepare" })] },
      { key: "risk", more: 0, lines: [line({ key: "dated", kind: "dated" }), line({ key: "listed", kind: "own_due" })] },
    ],
    next_meeting: line({ key: "meeting", kind: "meeting" }),
  } as unknown as S["BriefView"];
  expect(leadLines(brief, (x) => x.key === "listed").map((x) => x.key)).toEqual(["news", "dated", "prepare", "meeting", "closed", "fact"]);
});

test("a sentence is whole and at most 160 characters", () => {
  expect(fitsLead("a".repeat(160))).toBe(true);
  expect(fitsLead("a".repeat(161))).toBe(false);
  expect(fitsLead("The case was closed…")).toBe(false);
  expect(fitsLead("")).toBe(false);
});

test("a line is about its to-do before the record it opens, and one that tells of an end is never marked as ended", () => {
  const asked = line({ key: "a", kind: "requested_action", todo: "ACT-1", link: { kind: "event", id: "EVT-1" } });
  expect([todoOf(asked), recordOf(asked)]).toEqual(["ACT-1", "action:ACT-1"]);
  const closed = line({ key: "b", kind: "closed", link: { kind: "action", id: "ACT-2" } });
  expect([todoOf(closed), recordOf(closed)]).toEqual([null, "action:ACT-2"]);
});
