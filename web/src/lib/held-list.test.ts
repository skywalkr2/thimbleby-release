import { heldList, keptAfter, newMemory, remember, scopeOf, successorsOf, type Hold, type ListMemory } from "./held-list";
import type { QueueLine } from "./today";

// What Today's list shows while the person works in it: the lines on screen in their places, new ones waiting, gone ones as ghosts; and
// nothing at all of it once another side or area is picked.
const line = (key: string, over: Partial<QueueLine> = {}): QueueLine => ({ key, group: "decide", kind: "decision", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over }) as QueueLine;
const [a, b, c, d] = ["a", "b", "c", "d"].map((key) => line(key));
const work = scopeOf("PRJ-work", "all");
const all = scopeOf("all", "all");
const health = scopeOf("all", "PRJ-health");
const never = () => false;

/** The list as drawn once with these lines, under this choice. */
const drawnWith = (scope: string, lines: QueueLine[]): ListMemory => ({ ...remember(newMemory(scope), scope, lines), shown: lines.map((l) => l.key), drawn: true });
const list = (lines: QueueLine[], scope: string, memory: ListMemory, over: { hold?: Hold | null; working?: boolean; leaves?: (l: QueueLine) => boolean } = {}) =>
  heldList({ lines, scope, memory: remember(memory, scope, lines), hold: null, working: true, leaves: never, ...over });
const drawn = (view: ReturnType<typeof heldList>) => view.shown.map((d) => (d.ghost ? `${d.line.key}*` : d.line.key));

test("with nothing holding it the list is what the data says", () => {
  const view = list([b, c], all, drawnWith(all, [a, b]), { working: false });
  expect([drawn(view), view.waiting, view.keys]).toEqual([["b", "c"], 0, null]);
});

test("while the person works in it, a new line waits, a settled one stays as a ghost and one they settled themselves goes", () => {
  const memory = drawnWith(all, [a, b, c]);
  memory.touched.add("b");
  const view = list([d, c], all, memory);
  expect(drawn(view)).toEqual(["a*", "c"]);
  expect(view.waiting).toBe(1);
});

test("an empty list, or one not drawn yet, holds nothing: new lines come straight in", () => {
  expect(drawn(list([a], all, drawnWith(all, [])))).toEqual(["a"]);
  expect(drawn(list([a, b], all, newMemory(all)))).toEqual(["a", "b"]);
});

test("a line of a kind that never stays is gone at once", () => {
  expect(drawn(list([b], all, drawnWith(all, [a, b]), { leaves: (l) => l.key === "a" }))).toEqual(["b"]);
});

test("picking an area while the list is held draws that area's lines, none of the others as settled and none as new", () => {
  const memory = drawnWith(all, [a, b, c]);
  const view = list([b], health, memory, { hold: { scope: all, keys: ["a", "b", "c"] } });
  expect([drawn(view), view.waiting]).toEqual([["b"], 0]);
});

test("going from a side back to every side draws every line, though the list was held under the side", () => {
  const memory = drawnWith(work, [a, b]);
  const hold = { scope: work, keys: ["a", "b"] };
  const view = list([d, a, b, c], all, memory, { hold });
  expect([drawn(view), view.waiting]).toEqual([["d", "a", "b", "c"], 0]);
  // And the hold itself is let go, so the next drawing doesn't bring the side's lines back.
  expect(keptAfter({ lines: [d, a, b, c], scope: all, hold, working: true, memory: remember(memory, all, [d, a, b, c]), leaves: never })).toBeNull();
});

test("what the hold keeps after a change: each line in its place, a line that stands in for a gone one, and one the person took back", () => {
  const memory = drawnWith(all, [a, b, c]);
  memory.touched.add("d");
  const next = line("b2", { replaces: ["b"] });
  const lines = [a, d, next, c, line("new")];
  expect(keptAfter({ lines, scope: all, hold: null, working: true, memory: remember(memory, all, lines), leaves: never })).toEqual({ scope: all, keys: ["a", "d", "b2", "c"] });
  expect(keptAfter({ lines, scope: all, hold: null, working: false, memory, leaves: never })).toBeNull();
});

test("the same hold is given back when nothing in it changed, so nothing is drawn again for it", () => {
  const memory = drawnWith(all, [a, b]);
  const hold = { scope: all, keys: ["a", "b"] };
  expect(keptAfter({ lines: [c, a, b], scope: all, hold, working: true, memory: remember(memory, all, [c, a, b]), leaves: never })).toBe(hold);
});

test("the question left of a move's group stands in the group's place", () => {
  const move = { request: "R-1" } as QueueLine["after_move"];
  const memory = drawnWith(all, [line("group", { after_move: move })]);
  expect(successorsOf("group", ["group"], [line("one", { after_move: move }), line("two", { after_move: move })], memory)).toEqual(["one"]);
});
