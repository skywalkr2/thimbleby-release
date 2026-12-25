// The to-dos just ticked in a list: each stays in its place, struck through, with Undo beside its words, until the person moves on.
// The one object `useTickedRows` returns is what a list hands to every to-do's row (`ActionRow`'s `kept`), and it is all or nothing: a
// row that has it draws its own struck-through form, and only then does the message at the bottom leave its Undo to the row. A row
// without it leaves the Undo in the message, so there is always one Undo and never none.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { OpenAction } from "./open-items";

export interface KeptRows {
  /** Whether the to-do is one just ticked, drawn struck through. */
  has: (id: string) => boolean;
  /** Its mark was pressed: it is shown done at once, before the save answers. */
  press: (a: OpenAction) => void;
  /** The save answered: it is done. */
  done: (a: OpenAction) => void;
  /** It is open again (taken back, or the save failed). */
  undone: (id: string) => void;
}

interface Ticked {
  action: OpenAction;
  /** The rows drawn above it when it was ticked, the nearest first. */
  above: string[];
}

export function useTickedRows(open: OpenAction[], stillShown: (a: OpenAction) => boolean): { kept: KeptRows; rows: OpenAction[]; ticked: OpenAction[]; clear: () => void } {
  const [settled, setSettled] = useState<Map<string, Ticked>>(new Map());
  // The ids whose mark is pressed while the list still holds them as open.
  const [pressed, setPressed] = useState<Set<string>>(new Set());
  // The to-dos taken back that the list has not been read again with yet: each is drawn open in its place meanwhile, so its row
  // never goes and comes back.
  const [back, setBack] = useState<Map<string, Ticked>>(new Map());
  const drawn = useRef<string[]>([]);
  const listed = open.map((a) => a.id).join("\u0000");
  useEffect(() => {
    const held = new Set(listed.split("\u0000"));
    setPressed((now) => (now.size === 0 || [...now].every((id) => held.has(id)) ? now : new Set([...now].filter((id) => held.has(id)))));
    setBack((now) => ([...now.keys()].some((id) => held.has(id)) ? new Map([...now].filter(([id]) => !held.has(id))) : now));
  }, [listed]);

  const settledNow = useRef(settled);
  settledNow.current = settled;
  const openNow = useRef(open);
  openNow.current = open;
  const done = useCallback((a: OpenAction) => {
    const at = drawn.current.indexOf(a.id);
    const above = drawn.current.slice(0, Math.max(0, at)).reverse();
    setSettled((now) => (now.has(a.id) ? now : new Map(now).set(a.id, { action: a, above })));
    setBack((now) => (now.has(a.id) ? new Map([...now].filter(([id]) => id !== a.id)) : now));
  }, []);
  const press = useCallback(
    (a: OpenAction) => {
      done(a);
      setPressed((now) => new Set(now).add(a.id));
    },
    [done],
  );
  const undone = useCallback((id: string) => {
    const was = settledNow.current.get(id);
    if (was && !openNow.current.some((a) => a.id === id)) setBack((now) => new Map(now).set(id, was));
    setSettled((now) => {
      const next = new Map(now);
      next.delete(id);
      return next;
    });
    setPressed((now) => {
      const next = new Set(now);
      next.delete(id);
      return next;
    });
  }, []);
  const clear = useCallback(() => {
    setSettled((now) => (now.size === 0 ? now : new Map()));
    setBack((now) => (now.size === 0 ? now : new Map()));
  }, []);

  // A to-do the list holds as open again (reopened somewhere else) is drawn as open.
  const left = open.filter((a) => !pressed.has(a.id));
  const openIds = new Set(left.map((a) => a.id));
  const shown = [...settled.values()].filter((x) => !openIds.has(x.action.id) && stillShown(x.action));
  const rows = left.filter(stillShown);
  const returning = [...back.values()].filter((x) => !openIds.has(x.action.id) && !settled.has(x.action.id) && stillShown(x.action));
  for (const { action, above } of [...returning, ...shown]) {
    const after = above.map((id) => rows.findIndex((a) => a.id === id)).find((n) => n >= 0) ?? -1;
    rows.splice(after + 1, 0, action);
  }
  useEffect(() => {
    drawn.current = rows.map((a) => a.id);
  });
  const ticked = shown.map((x) => x.action);
  const tickedIds = ticked.map((a) => a.id).join("\u0000");
  const kept = useMemo<KeptRows>(() => {
    const ids = new Set(tickedIds ? tickedIds.split("\u0000") : []);
    return { has: (id) => ids.has(id), press, done, undone };
  }, [tickedIds, press, done, undone]);
  return { kept, rows, ticked, clear };
}
