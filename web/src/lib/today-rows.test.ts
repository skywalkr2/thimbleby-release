import type { ReminderWhere } from "./reminder-where";
import { rowsOf } from "./today-rows";

// The rows Today draws besides the queue's lines, as the one list its count is made from.
type Given = Parameters<typeof rowsOf>[0];
const none: Given = { accounts: [], stage: { waiting: [], moves: [] }, acts: [], reminders: undefined, readingOff: [], plugins: [] };
const stale = { where: "mail", stale: ["template"] } as unknown as ReminderWhere;
const plugin = (id: string, group: string | null, until: string | null = null) => ({ plugin: "demo", id, text: id, group, until }) as unknown as Given["plugins"][number];

test("reminders that have stopped are a row, and ones that go are none", () => {
  expect(rowsOf({ ...none, reminders: stale }).map((r) => r.kind)).toEqual(["reminders"]);
  expect(rowsOf({ ...none, reminders: { ...stale, stale: [] } })).toEqual([]);
  // Reasons with no way of sending left to look at again say nothing.
  expect(rowsOf({ ...none, reminders: { ...stale, where: "app" } })).toEqual([]);
});

test("each add-on that isn't running is a row of its own", () => {
  const off = (name: string) => ({ plugin: name, count: 2, installed: true });
  expect(rowsOf({ ...none, readingOff: [off("one"), off("two")] }).map((r) => r.key)).toEqual(["reading-off:one", "reading-off:two"]);
});

test("every row has its own key and a place, in the order drawn: accounts, stages, sends, reminders, add-ons that are off, add-ons' lines", () => {
  const rows = rowsOf({
    accounts: [{ key: "mailbox:1" }] as unknown as Given["accounts"],
    stage: { waiting: [{ request: { id: "R-1" }, item: null }], moves: [{ record: { kind: "k", id: "1" } }] } as unknown as Given["stage"],
    acts: [{ act: { id: "2" }, group: "risk" }, { act: { id: "1" }, group: "decide" }] as unknown as Given["acts"],
    reminders: stale,
    readingOff: [{ plugin: "one", count: 1, installed: false }],
    plugins: [plugin("loose", null), plugin("later", "send", "2026-12-24"), plugin("soon", "send", "2026-12-20"), plugin("first", "decide")],
  });
  expect(rows.map((r) => r.key)).toEqual(["account:mailbox:1", "go:R-1", "move:k/1", "act:1", "act:2", "reminders", "reading-off:one", "plugin:demo:first", "plugin:demo:soon", "plugin:demo:later", "plugin:demo:loose"]);
  expect(new Set(rows.map((r) => r.key)).size).toBe(rows.length);
  expect(rows.filter((r) => r.place === "risk").map((r) => r.kind)).toEqual(["account"]);
  expect(rows.filter((r) => r.place === "apart").map((r) => r.key)).toEqual(["plugin:demo:loose"]);
});
