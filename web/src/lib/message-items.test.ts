import { expect, test } from "vitest";
import { itemKey, notSaid, type MessageBase, type MessageItem } from "./message-items";

const index: MessageItem = { kind: "question", id: "Q-1", version: 4, words: "Is the index final?" };
const cover: MessageItem = { kind: "action", id: "ACT-1", version: 2, words: "Send the cover" };
const base: MessageBase = { message: "Hi Robin,\n\n1. Is the index final?\n\nAction items with you:\n- Send the cover (Book, due Oct 16)\n\nThanks!", items: [index, cover] };
const missing = (text: string, now = [index, cover], covered: string[] = []) => notSaid(text, now, base, covered).map((i) => i.id);

test("the drafted words say everything the message was about", () => {
  expect(missing(base.message)).toEqual([]);
  expect(missing(`${base.message}\n\nPS: see you Monday`)).toEqual([]);
});

test("a deleted line is not said, though the words left share small words with it", () => {
  expect(missing(base.message.replace("- Send the cover (Book, due Oct 16)\n", ""))).toEqual(["ACT-1"]);
  expect(missing("Hi Robin,\n\nIs the index really final?\n\nThanks!")).toEqual(["ACT-1"]);
});

test("a line renumbered, trimmed or reworded still says its item", () => {
  expect(missing("Hi Robin,\n\n- Is the index final?\n- Send the cover\n")).toEqual([]);
  expect(missing("Robin, could you send me the cover this week, and tell me whether the index is final?")).toEqual([]);
});

test("an item that arrived or changed since the edit began is not said, unless the person says their words cover it", () => {
  const later: MessageItem = { kind: "action", id: "ACT-7", version: 1, words: "Send the cover" };
  const changed = { ...index, version: 5, words: "Is the index final, or is a third pass coming?" };
  expect(missing(base.message, [index, cover, later])).toEqual(["ACT-7"]);
  expect(missing(base.message, [changed, cover])).toEqual(["Q-1"]);
  expect(missing(base.message, [changed, cover, later], [itemKey(later), itemKey(changed)])).toEqual([]);
});

test("words in a script with no spaces are matched whole", () => {
  const item: MessageItem = { kind: "action", id: "ACT-2", version: 1, words: "表紙を送る" };
  const drafted: MessageBase = { message: "- 表紙を送る", items: [item] };
  expect(notSaid("- 表紙を送る", [item], drafted)).toEqual([]);
  expect(notSaid("よろしく", [item], drafted)).toEqual([item]);
});
