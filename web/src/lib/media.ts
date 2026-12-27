// Reacting to the window's width. The phone layout follows the workspace's setting (`narrow_below_px`, and the page's
// `data-narrow` attribute the styles key off); every width is the page's own, without its scroll bar.
import { useEffect, useLayoutEffect, useState, type RefObject } from "react";
import { belowOf } from "./widths";

const WIDTH = /^\((min|max)-width:\s*([\d.]+)px\)$/;

/** Under this width the page keeps no room for a bar it doesn't have: a sheet there takes the screen from edge to edge. */
const ROOM_FROM = 768;

/** The room a scroll bar takes in this browser: none where bars lie over the page. */
function barWidth(): number {
  const probe = document.createElement("div");
  probe.style.cssText = "position:absolute;visibility:hidden;width:100px;height:100px;overflow:scroll";
  document.body.append(probe);
  const width = probe.offsetWidth - probe.clientWidth;
  probe.remove();
  return width;
}

let bar = 0;
/** The page's width without its scroll bar, whether or not it has one at the moment, so nothing the page holds can change the layout back
 * and forth; the same in every browser, and 0 where nothing is laid out. */
export function pageWidth(): number {
  return document.documentElement.clientWidth === 0 ? 0 : window.innerWidth - bar;
}

/** What asks about the page's width, told when the width of the bar has changed it with the window as it was. */
const followers = new Set<() => void>();

/** Whether a media query matches now. A query on the width is asked of the page's own width, as the styles are (widths.ts). */
export function matches(query: string): boolean {
  const width = pageWidth();
  const asked = WIDTH.exec(query);
  if (asked && width > 0) return asked[1] === "min" ? width >= Number(asked[2]) : width <= Number(asked[2]);
  return typeof window.matchMedia === "function" && window.matchMedia(query).matches;
}

/** Marks on the page which of the layout's widths it is below, for the styles, and the room to keep while it has no scroll bar, now and as
 * the window or the bar changes (both are seen before the page is drawn). Called once, before the first screen is drawn. */
export function markPageWidth(): void {
  let marked = -1;
  let measured = -1;
  const { style } = document.documentElement;
  const mark = () => {
    const drawn = window.innerWidth - document.documentElement.clientWidth;
    if (drawn > 0) bar = drawn;
    else if (measured !== window.innerWidth) bar = barWidth();
    measured = window.innerWidth;
    style.setProperty("--bar-room", drawn > 0 || window.innerWidth < ROOM_FROM ? "0px" : `${bar}px`);
    const width = pageWidth();
    if (width === marked) return;
    marked = width;
    document.documentElement.setAttribute("data-below", belowOf(width));
    for (const follow of followers) follow();
  };
  mark();
  window.addEventListener("resize", mark);
  if (typeof ResizeObserver === "function") new ResizeObserver(mark).observe(document.documentElement);
}

/** Whether a media query matches now, kept up to date. */
export function useMediaQuery(query: string): boolean {
  const [on, setOn] = useState(() => matches(query));
  useEffect(() => {
    const apply = () => setOn(matches(query));
    apply();
    const list = typeof window.matchMedia === "function" ? window.matchMedia(query) : null;
    list?.addEventListener("change", apply);
    window.addEventListener("resize", apply);
    followers.add(apply);
    return () => {
      followers.delete(apply);
      list?.removeEventListener("change", apply);
      window.removeEventListener("resize", apply);
    };
  }, [query]);
  return on;
}

/** Whether the page is in the phone layout now (`data-narrow`, set by `useNarrow`), kept up to date, for a screen deep in the
 * tree that has no need of the width itself. */
export function useIsNarrow(): boolean {
  const read = () => document.documentElement.hasAttribute("data-narrow");
  const [narrow, setNarrow] = useState(read);
  useEffect(() => {
    setNarrow(read());
    const watch = new MutationObserver(() => setNarrow(read()));
    watch.observe(document.documentElement, { attributes: true, attributeFilter: ["data-narrow"] });
    return () => watch.disconnect();
  }, []);
  return narrow;
}

/** True below the configured width: the sidebar gives way to the bottom bar. Sets `data-narrow` on the page. */
export function useNarrow(px: number): boolean {
  const narrow = useMediaQuery(`(max-width: ${px - 1}px)`);
  useEffect(() => {
    document.documentElement.toggleAttribute("data-narrow", narrow);
  }, [narrow]);
  return narrow;
}

/** The width of an element, kept up to date, for a screen whose layout depends on the room it has rather than the window's
 * (the calendar, with its sidebar and pane). Null while the width isn't known: nothing measured yet, or no layout at all. */
export function useWidth(ref: RefObject<HTMLElement | null>): number | null {
  const [width, setWidth] = useState<number | null>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const read = () => setWidth(el.clientWidth > 0 ? el.clientWidth : null);
    read();
    if (typeof ResizeObserver !== "function") return;
    const watch = new ResizeObserver(read);
    watch.observe(el);
    return () => watch.disconnect();
  }, [ref]);
  return width;
}
