import { act, renderHook } from "@testing-library/react";
import { markPageWidth, matches, useMediaQuery, useNarrow } from "./media";

function stubMedia() {
  const listeners = new Set<() => void>();
  const state = { matches: false };
  vi.stubGlobal("matchMedia", () => ({
    get matches() {
      return state.matches;
    },
    addEventListener: (_: string, fn: () => void) => listeners.add(fn),
    removeEventListener: (_: string, fn: () => void) => listeners.delete(fn),
  }));
  return {
    set(matches: boolean) {
      state.matches = matches;
      for (const fn of listeners) fn();
    },
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  document.documentElement.removeAttribute("data-narrow");
});

test("a media query is followed as the window changes", () => {
  const media = stubMedia();
  const { result } = renderHook(() => useMediaQuery("(min-width: 1280px)"));
  expect(result.current).toBe(false);
  act(() => media.set(true));
  expect(result.current).toBe(true);
});

test("without matchMedia a query simply doesn't match", () => {
  vi.stubGlobal("matchMedia", undefined);
  const { result } = renderHook(() => useMediaQuery("(min-width: 1280px)"));
  expect(result.current).toBe(false);
});

test("below the configured width the page is marked narrow, and the mark follows the window", () => {
  const media = stubMedia();
  const { result } = renderHook(() => useNarrow(640));
  expect(result.current).toBe(false);
  expect(document.documentElement).not.toHaveAttribute("data-narrow");
  act(() => media.set(true));
  expect(result.current).toBe(true);
  expect(document.documentElement).toHaveAttribute("data-narrow");
});

describe("a page with a scroll bar that takes 16px (S-2824, S-2804)", () => {
  const page = document.documentElement;
  const was = Object.getOwnPropertyDescriptor(page, "clientWidth")!;
  const outer = window.innerWidth;
  let has = true;
  beforeEach(() => {
    has = true;
    Object.defineProperty(page, "clientWidth", { configurable: true, get: () => window.innerWidth - (has ? 16 : 0) });
    vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(100);
    vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(84);
  });
  afterEach(() => {
    vi.restoreAllMocks();
    Object.defineProperty(page, "clientWidth", was);
    page.removeAttribute("data-below");
    page.removeAttribute("style");
    window.innerWidth = outer;
  });
  const resize = (width: number, bar = true) =>
    act(() => {
      window.innerWidth = width;
      has = bar;
      window.dispatchEvent(new Event("resize"));
    });

  test("a width is asked of the page without the bar, whether or not it has one at the moment", () => {
    window.innerWidth = 1290;
    markPageWidth();
    const { result } = renderHook(() => useMediaQuery("(min-width: 1280px)"));
    expect(result.current).toBe(false);
    expect(page.getAttribute("data-below")!.split(" ")).toContain("1280");
    resize(1290, false);
    expect(result.current).toBe(false);
    resize(1296);
    expect(result.current).toBe(true);
    expect(matches("(max-width: 1280px)")).toBe(true);
  });

  test("while the page has no bar its room is kept, but not in a narrow window", () => {
    window.innerWidth = 1290;
    markPageWidth();
    expect(page.style.getPropertyValue("--bar-room")).toBe("0px");
    resize(1290, false);
    expect(page.style.getPropertyValue("--bar-room")).toBe("16px");
    resize(700, false);
    expect(page.style.getPropertyValue("--bar-room")).toBe("0px");
  });
});
