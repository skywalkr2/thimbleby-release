// Keeps the page on screen when it gets shorter under an open menu (design 7.12). An open menu or popover stands at a place on the
// page, beside its button, and holds the page as tall as that place. A choice in it that makes the page short (a filter on a long
// list) would leave the window far below the page's end, blank but for the menu. The page is brought back to its own end, and the
// open menu is told to find its button again. Without an open menu the browser does this by itself, and nothing here moves.
import { useEffect } from "react";

/** The furthest a page may be scrolled down: to where its own content ends, whatever else holds the document open. */
export function pageEnd(contentBottom: number, scrolled: number, windowHeight: number): number {
  return Math.max(0, Math.ceil(contentBottom + scrolled - windowHeight));
}

export function useKeepsPageInView() {
  useEffect(() => {
    const page = document.getElementById("root");
    if (!page || typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(() => {
      const end = pageEnd(page.getBoundingClientRect().bottom, window.scrollY, window.innerHeight);
      if (window.scrollY <= end + 1) return;
      window.scrollTo({ top: end, behavior: "instant" });
      window.dispatchEvent(new Event("resize"));
    });
    watch.observe(page);
    return () => watch.disconnect();
  }, []);
}
