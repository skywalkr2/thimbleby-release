// A long list comes in pages (design 7.5): one page of rows at a time, with Previous, Next and the page shown at its foot
// (ui/Pager). The page is kept in the address, so a reload, a bookmark and Back open the same rows; a filter, a tab, a search or
// another order starts at the first page. When rows leave, the last page that has any is shown, never an empty one. Pages run over
// the rows in their order, whatever groups they are in; a count is always of the whole list.
import { useQuery } from "@tanstack/react-query";
import { useCallback, useLayoutEffect, useRef, useState } from "react";
import { hold, useHeld } from "./address";
import { api } from "./api";
import { beingRestored, restoredRow } from "./origin-place";
import { useStoredChoice } from "./sides";

/** The rows on a page until the runtime configuration has been read: the setting's own default. */
export const LIST_ROWS = 25;

/** How many rows a page of a list holds (`ui.list_rows`), read from the runtime configuration the app holds. */
export function useListRows(): number {
  const rc = useQuery({ queryKey: ["runtime-config"], queryFn: api.runtimeConfig, enabled: false, staleTime: Infinity });
  return rc.data?.list_rows ?? LIST_ROWS;
}

export interface Pages {
  /** The page shown, from 1. */
  page: number;
  /** How many pages the list has, at least 1. */
  pages: number;
  /** The rows a page holds. */
  size: number;
  /** The place in the whole list of the first row shown, and of the first one after the page. */
  from: number;
  to: number;
  /** Goes to a page: the list then starts at the top with the cursor on its first row. */
  go: (page: number) => void;
  /** Opens the page that holds this place in the whole list (from 0), leaving the cursor where it is. */
  at: (place: number) => void;
  /** Opens the page that holds the row, leaving the cursor to the caller. False when the list has no such row. */
  show: (key: string) => boolean;
  /** Goes up by one each time the person turned a page. */
  turned: number;
  /** The page asked for is still being read. */
  waiting: boolean;
}

/** The page that holds the row at this place in the whole list. */
export const pageOf = (at: number, size: number): number => Math.floor(at / size) + 1;

/** The pages of a list. `total` is the number of its rows, or `keys` its rows in order, for a link or a way back to one of them.
 * `reset` names what the person chose (the tab, the filters, the search, the order): another choice starts at the first page; the side
 * filter is always one of those choices. `waiting` is true while the list, or the page asked for, is still being read. `name` tells the
 * lists of one screen apart in the address; a list inside a row, whose page is not worth an address, has none (`null`). */
export function usePages(list: { total?: number; keys?: readonly string[]; reset?: string; waiting?: boolean; name?: string | null; size?: number }): Pages {
  const { keys, waiting = false, name = "page" } = list;
  const rows = useListRows();
  const size = Math.max(1, list.size ?? rows);
  const total = list.total ?? keys?.length ?? 0;
  const [kept, setKept] = useHeld<string>(name ?? "page", "1");
  const [own, setOwn] = useState("1");
  const [asked, setAsked] = name === null ? [own, setOwn] : [kept, setKept];
  const [turned, setTurned] = useState(0);
  const side = useStoredChoice();
  const chosen = `${side}|${list.reset ?? ""}`;
  const was = useRef(chosen);
  const fresh = was.current !== chosen && !beingRestored();
  const pages = Math.max(1, Math.ceil(total / size));
  const wanted = fresh ? 1 : Math.max(1, Math.floor(Number(asked)) || 1);
  const page = waiting ? wanted : Math.min(wanted, pages);

  useLayoutEffect(() => {
    was.current = chosen;
    if (!fresh) return;
    if (name === null) setOwn("1");
    else hold({ [name]: null });
  }, [chosen, fresh, name]);

  const go = useCallback(
    (next: number) => {
      setAsked(String(Math.max(1, next)));
      setTurned((n) => n + 1);
    },
    [setAsked],
  );
  const at = useCallback((place: number) => setAsked(String(pageOf(place, size))), [setAsked, size]);
  const latest = useRef(keys);
  latest.current = keys;
  const show = useCallback(
    (key: string) => {
      const place = latest.current?.indexOf(key) ?? -1;
      if (place >= 0) at(place);
      return place >= 0;
    },
    [at],
  );

  // Coming back to a row: the page that holds it now is the one to open, whichever it was on before.
  const looked = useRef(false);
  const ready = !waiting && total > 0;
  useLayoutEffect(() => {
    if (!ready || looked.current) return;
    looked.current = true;
    const row = restoredRow();
    if (row) show(row);
  }, [ready, show]);

  const from = (page - 1) * size;
  return { page, pages, size, from, to: Math.min(from + size, waiting ? from + size : total), go, at, show, turned, waiting };
}

/** The rows of the page shown. */
export const cut = <T>(rows: readonly T[], by: Pick<Pages, "from" | "to">): T[] => rows.slice(by.from, by.to);

/** The groups of the page shown, each with its rows on this page. A group that goes on from the page before stands again at the top, and one
 * with no row on this page is left out. `places` is how many places a group takes where that isn't its rows: a folded group has one, its
 * heading. */
export function cutGroups<G extends { rows: readonly unknown[] }>(groups: readonly G[], by: Pick<Pages, "from" | "to">, folded: (group: G) => boolean = () => false): Array<CutGroup<G>> {
  const out: Array<CutGroup<G>> = [];
  const all = groups.reduce((n, group) => n + placesOf(group, folded), 0);
  let at = 0;
  for (const group of groups) {
    const places = placesOf(group, folded);
    const rows = (folded(group) ? [] : group.rows.slice(Math.max(0, by.from - at), Math.max(0, by.to - at))) as Array<G["rows"][number]>;
    const here = places > 0 ? at < by.to && at + places > by.from : at >= by.from && (at < by.to || by.to >= all);
    if (here) out.push({ ...group, rows, whole: group });
    at += places;
  }
  return out;
}

/** A group with its rows on the page shown, and the whole of it, for its count. */
export type CutGroup<G extends { rows: readonly unknown[] }> = Omit<G, "rows"> & { rows: Array<G["rows"][number]>; whole: G };

/** How many places a group takes: its rows, or one for its heading while it is folded. */
export const placesOf = <G extends { rows: readonly unknown[] }>(group: G, folded: (group: G) => boolean): number => (folded(group) ? 1 : group.rows.length);
