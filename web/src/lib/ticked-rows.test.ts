import { act, renderHook } from "@testing-library/react";
import { expect, test } from "vitest";
import type { OpenAction } from "./open-items";
import { useTickedRows } from "./ticked-rows";

const todo = (id: string) => ({ id, text: `To-do ${id}` }) as OpenAction;
const [a, b, c] = [todo("A-1"), todo("A-2"), todo("A-3")];

test("a to-do taken back keeps its place while the list is read again, and is drawn once when the list has it", () => {
  const { result, rerender } = renderHook(({ open }) => useTickedRows(open, () => true), { initialProps: { open: [a, b, c] } });
  const ids = () => result.current.rows.map((x) => x.id);
  act(() => result.current.kept.press(b));
  rerender({ open: [a, c] });
  expect(ids()).toEqual(["A-1", "A-2", "A-3"]);
  expect(result.current.kept.has("A-2")).toBe(true);
  // Undone before the list has been read again: the row is open and has not moved, so a cursor on it stays.
  act(() => result.current.kept.undone("A-2"));
  expect(ids()).toEqual(["A-1", "A-2", "A-3"]);
  expect(result.current.kept.has("A-2")).toBe(false);
  rerender({ open: [a, b, c] });
  expect(ids()).toEqual(["A-1", "A-2", "A-3"]);
  // Settled somewhere else afterwards, it goes with the list: nothing keeps a row the person didn't tick here.
  rerender({ open: [a, c] });
  expect(ids()).toEqual(["A-1", "A-3"]);
});

test("a tick that couldn't be saved leaves the to-do open, and it goes when the list no longer has it", () => {
  const { result, rerender } = renderHook(({ open }) => useTickedRows(open, () => true), { initialProps: { open: [a, b] } });
  act(() => result.current.kept.press(b));
  act(() => result.current.kept.undone("A-2"));
  expect(result.current.kept.has("A-2")).toBe(false);
  rerender({ open: [a] });
  expect(result.current.rows.map((x) => x.id)).toEqual(["A-1"]);
});
