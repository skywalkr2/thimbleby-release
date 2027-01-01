// A text box as tall as its words: sized in code, so every web view sizes it alike, up to the CSS `max-height`, past which it scrolls.
import { useLayoutEffect, type RefObject } from "react";

/** Sets the box's height to what its words need, the example when it is empty, never above its CSS `max-height`; it scrolls
 * only beyond that. Measured by the box itself, so it needs no engine support for sizing a box by its content. */
export function fitHeight(el: HTMLTextAreaElement, example: string | undefined) {
  el.style.height = "auto";
  el.style.overflowY = "hidden";
  const typed = el.value;
  // An empty box is as tall as its example: measure it by holding the example for a moment.
  const measuring = !typed && !!example;
  if (measuring) el.value = example ?? "";
  const needed = el.scrollHeight + (el.offsetHeight - el.clientHeight);
  if (measuring) el.value = typed;
  const limit = parseFloat(getComputedStyle(el).maxHeight);
  const max = Number.isFinite(limit) ? limit : Infinity;
  el.style.height = `${Math.min(needed, max)}px`;
  el.style.overflowY = needed > max ? "auto" : "hidden";
}

/** Keeps a box as tall as its words: sized when they change, and again when its width does (a narrower window wraps them onto more
 * lines, and a box that stood in a closed fold has a width only once the fold is open). */
export function useFitHeight(box: RefObject<HTMLTextAreaElement | null>, value: string, example?: string) {
  useLayoutEffect(() => {
    if (box.current) fitHeight(box.current, example);
  }, [box, value, example]);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    let width = el.clientWidth;
    const watch = new ResizeObserver(() => {
      if (el.clientWidth === width) return;
      width = el.clientWidth;
      fitHeight(el, example);
    });
    watch.observe(el);
    return () => watch.disconnect();
  }, [box, example]);
}
