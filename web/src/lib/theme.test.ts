import { act, renderHook } from "@testing-library/react";
import { accentContrast, applyAppearanceChanges, applyBrand, applyDensity, applyTheme, brandTokens, contrast, initAppearance, parseHex, setDensity, setTextSize, setTheme, stepTextSize, textSizeKey, useAppearance } from "./theme";

const root = () => document.documentElement;

afterEach(() => {
  root().removeAttribute("style");
  root().removeAttribute("data-theme");
  root().removeAttribute("data-density");
  root().removeAttribute("data-text-size");
  delete (window as unknown as { pywebview?: unknown }).pywebview;
  delete (window as unknown as { webkit?: unknown }).webkit;
  delete (window as unknown as { chrome?: unknown }).chrome;
  window.localStorage.clear();
  vi.restoreAllMocks();
});

test("contrast follows the WCAG ratio", () => {
  expect(contrast("#000000", "#ffffff")).toBeCloseTo(21, 1);
  expect(contrast("#ffffff", "#ffffff")).toBeCloseTo(1, 5);
  expect(contrast("#3446b5", "#ffffff")).toBeGreaterThan(7);
  // The order doesn't matter, and something that isn't a color has no contrast.
  expect(contrast("#ffffff", "#3446b5")).toBeCloseTo(contrast("#3446b5", "#ffffff"), 5);
  expect(contrast("nope", "#ffffff")).toBe(0);
});

test("only #rrggbb is a brand color", () => {
  expect(parseHex("#3446B5")).toEqual([52, 70, 181]);
  expect(parseHex("3446b5")).toBeNull();
  expect(parseHex("#fff")).toBeNull();
  expect(brandTokens("blue")).toBeNull();
});

test("the brand shades are derived from the color", () => {
  const tokens = brandTokens("#3446b5")!;
  expect(tokens["--brand-600"]).toBe("#3446b5");
  // Hover is darker; the soft tint is nearly white; the dark-mode shades are lighter and the deep tint is dark.
  expect(contrast(tokens["--brand-700"], "#ffffff")).toBeGreaterThan(contrast("#3446b5", "#ffffff"));
  expect(contrast(tokens["--brand-50"], "#ffffff")).toBeLessThan(1.3);
  expect(contrast(tokens["--brand-300"], "#171a20")).toBeGreaterThan(4.5);
  expect(contrast(tokens["--brand-200"], "#171a20")).toBeGreaterThan(contrast(tokens["--brand-300"], "#171a20"));
  expect(contrast(tokens["--brand-900"], "#ffffff")).toBeGreaterThan(10);
  // White text on this color is readable, so it is the text on the day accent; the night accent is a light shade, so its text is near-black.
  expect(tokens["--brand-on"]).toBe("#ffffff");
  expect(contrast(tokens["--brand-on-night"], tokens["--brand-300"])).toBeGreaterThanOrEqual(4.5);
  for (const value of Object.values(tokens)) expect(value).toMatch(/^#[0-9a-f]{6}$/);
});

test("the link shade reads on the surface and on the soft tint, even for a pale brand color", () => {
  for (const color of ["#3446b5", "#2e7d32", "#c2185b", "#f2b65c", "#ffd54f"]) {
    const tokens = brandTokens(color)!;
    expect(contrast(tokens["--brand-650"], "#ffffff")).toBeGreaterThanOrEqual(4.5);
    expect(contrast(tokens["--brand-650"], tokens["--brand-50"])).toBeGreaterThanOrEqual(4.5);
  }
});

test("white on a pale brand color is replaced by near-black", () => {
  const tokens = brandTokens("#f2b65c")!;
  expect(contrast("#ffffff", "#f2b65c")).toBeLessThan(4.5);
  expect(tokens["--brand-on"]).toBe("#171717");
  expect(contrast(tokens["--brand-on"], "#f2b65c")).toBeGreaterThan(4.5);
});

test("applyBrand sets the primitives on the page and clears them again", () => {
  applyBrand("#2e7d32");
  expect(root().style.getPropertyValue("--brand-600")).toBe("#2e7d32");
  expect(root().style.getPropertyValue("--brand-700")).not.toBe("");
  applyBrand(null);
  expect(root().style.getPropertyValue("--brand-600")).toBe("");
  applyBrand("not a color");
  expect(root().style.getPropertyValue("--brand-600")).toBe("");
});

test("system theme has no attribute, and comfortable density has none either", () => {
  applyTheme("dark");
  expect(root()).toHaveAttribute("data-theme", "dark");
  applyTheme("system");
  expect(root()).not.toHaveAttribute("data-theme");
  applyDensity("compact");
  expect(root()).toHaveAttribute("data-density", "compact");
  applyDensity("comfortable");
  expect(root()).not.toHaveAttribute("data-density");
});

test("this device's choice wins over the workspace's, and the workspace's applies when there is none", () => {
  initAppearance({ brand_color: null, theme: "dark", density: "compact" });
  expect(root()).toHaveAttribute("data-theme", "dark");
  expect(root()).toHaveAttribute("data-density", "compact");
  window.localStorage.setItem("cockpit:theme", "light");
  window.localStorage.setItem("cockpit:density", "comfortable");
  initAppearance({ brand_color: null, theme: "dark", density: "compact" });
  expect(root()).toHaveAttribute("data-theme", "light");
  expect(root()).not.toHaveAttribute("data-density");
});

test("a saved value that isn't one of the choices is ignored", () => {
  window.localStorage.setItem("cockpit:theme", "neon");
  initAppearance({ brand_color: null, theme: "light", density: "comfortable" });
  expect(root()).toHaveAttribute("data-theme", "light");
});

test("choices are remembered on this device and reach whoever is watching", () => {
  initAppearance({ brand_color: null, theme: "system", density: "comfortable" });
  const { result } = renderHook(() => useAppearance());
  expect(result.current).toEqual({ theme: "system", density: "comfortable", textSize: "normal" });
  act(() => setTheme("dark"));
  act(() => setDensity("compact"));
  expect(result.current).toEqual({ theme: "dark", density: "compact", textSize: "normal" });
  expect(window.localStorage.getItem("cockpit:theme")).toBe("dark");
  expect(window.localStorage.getItem("cockpit:density")).toBe("compact");
  expect(root()).toHaveAttribute("data-theme", "dark");
});

test("blocked storage never breaks the page", () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new Error("blocked");
  });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("blocked");
  });
  expect(() => initAppearance({ brand_color: null, theme: "light", density: "comfortable" })).not.toThrow();
  expect(root()).toHaveAttribute("data-theme", "light");
  expect(() => setTheme("dark")).not.toThrow();
  expect(root()).toHaveAttribute("data-theme", "dark");
});

test("the contrast of the text on an accent color is measured against white and the near-black the app switches to", () => {
  expect(accentContrast("#4f46e5")).toMatchObject({ text: "white", ok: true });
  // A light accent keeps its look and gets dark text.
  expect(accentContrast("#ffd166")).toMatchObject({ text: "dark", ok: true });
  // A middle grey is readable with neither.
  const mid = accentContrast("#7a7a7a");
  expect(mid!.ok).toBe(false);
  expect(mid!.ratio).toBeLessThan(4.5);
  expect(accentContrast("not a color")).toBeNull();
});

test("a saved theme or spacing is this device's choice at once, and other settings change nothing", () => {
  expect(applyAppearanceChanges([{ key: "demo.title", after: "x" }])).toBe(false);
  expect(applyAppearanceChanges([{ key: "ui.theme", after: "nonsense" }])).toBe(false);
  expect(root().hasAttribute("data-theme")).toBe(false);
  expect(applyAppearanceChanges([{ key: "ui.theme", after: "dark" }, { key: "ui.density", after: "compact" }])).toBe(true);
  expect(root().getAttribute("data-theme")).toBe("dark");
  expect(root().getAttribute("data-density")).toBe("compact");
  expect(window.localStorage.getItem("cockpit:theme")).toBe("dark");
});

// ---------------------------------------------------------------- Text size (S-1852)

/** The installed Mac window as the app's page really gets it: the library's functions are missing (the page's script
 * policy refuses how they are built) and only the window's message channel is there. Each zoom asked for is recorded. */
function inTheWindow() {
  const zoom = vi.fn();
  const postMessage = (body: string) => {
    const message = JSON.parse(body) as { funcName: string; params: unknown[] };
    if (message.funcName === "zoom") zoom(...message.params);
  };
  (window as unknown as { pywebview: unknown }).pywebview = { api: {} };
  (window as unknown as { webkit: unknown }).webkit = { messageHandlers: { jsBridge: { postMessage } } };
  return zoom;
}

const press = (key: string, extra: KeyboardEventInit = {}) => {
  const event = new KeyboardEvent("keydown", { key, metaKey: true, bubbles: true, cancelable: true, ...extra });
  window.dispatchEvent(event);
  return event;
};

test("a step goes one size up or down and stops at the ends; Actual size is normal", () => {
  expect(stepTextSize("normal", "bigger")).toBe("larger");
  expect(stepTextSize("larger", "bigger")).toBe("largest");
  expect(stepTextSize("largest", "bigger")).toBe("largest");
  expect(stepTextSize("normal", "smaller")).toBe("normal");
  expect(stepTextSize("largest", "smaller")).toBe("larger");
  expect(stepTextSize("largest", "actual")).toBe("normal");
});

test("Cmd or Ctrl with plus, minus or zero is a step; the same keys alone, or with Alt, are not", () => {
  const key = (k: string, mods: Partial<KeyboardEvent> = { metaKey: true }) => textSizeKey({ key: k, code: "", metaKey: false, ctrlKey: false, altKey: false, ...mods });
  expect(key("=")).toBe("bigger");
  expect(key("+", { ctrlKey: true })).toBe("bigger");
  expect(key("-")).toBe("smaller");
  expect(key("_", { ctrlKey: true })).toBe("smaller");
  expect(key("0")).toBe("actual");
  expect(textSizeKey({ key: "", code: "NumpadAdd", metaKey: false, ctrlKey: true, altKey: false })).toBe("bigger");
  expect(key("=", {})).toBeNull();
  expect(key("=", { metaKey: true, altKey: true })).toBeNull();
  expect(key("9")).toBeNull();
});

test("in the installed window the keys step the size, draw the window at it and keep it for this device", () => {
  const zoom = inTheWindow();
  initAppearance({ brand_color: null, theme: "system", density: "comfortable", text_size: "normal" });
  expect(zoom).toHaveBeenLastCalledWith(1);
  const event = press("=");
  expect(event.defaultPrevented).toBe(true);
  expect(root().getAttribute("data-text-size")).toBe("larger");
  expect(zoom).toHaveBeenLastCalledWith(1.5);
  press("+", { metaKey: false, ctrlKey: true });
  press("=");
  expect(zoom).toHaveBeenLastCalledWith(2);
  expect(window.localStorage.getItem("cockpit:text-size")).toBe("largest");
  press("0");
  expect(root().hasAttribute("data-text-size")).toBe(false);
  expect(zoom).toHaveBeenLastCalledWith(1);
});

test("in the Windows window the kept size is drawn at the start and the keys step it, as on the Mac", () => {
  const posted: unknown[] = [];
  const postMessage = (body: unknown) => posted.push((body as unknown[]).slice(0, 2));
  (window as unknown as { chrome: unknown }).chrome = { webview: { postMessage } };
  window.localStorage.setItem("cockpit:text-size", "largest");
  initAppearance({ brand_color: null, theme: "system", density: "comfortable", text_size: "normal" });
  expect(posted.at(-1)).toEqual(["zoom", "[2]"]);
  expect(press("-", { metaKey: false, ctrlKey: true }).defaultPrevented).toBe(true);
  expect(posted.at(-1)).toEqual(["zoom", "[1.5]"]);
  expect(window.localStorage.getItem("cockpit:text-size")).toBe("larger");
});

test("in a browser tab the keys are the browser's own zoom: the page leaves them alone", () => {
  initAppearance({ brand_color: null, theme: "system", density: "comfortable", text_size: "normal" });
  const event = press("=");
  expect(event.defaultPrevented).toBe(false);
  expect(root().hasAttribute("data-text-size")).toBe(false);
});

test("the View menu's lines reach the page as an event, which steps the size like the keys", () => {
  const zoom = inTheWindow();
  initAppearance({ brand_color: null, theme: "system", density: "comfortable", text_size: "normal" });
  window.dispatchEvent(new CustomEvent("thimbleby:text-size", { detail: "bigger" }));
  expect(zoom).toHaveBeenLastCalledWith(1.5);
  window.dispatchEvent(new CustomEvent("thimbleby:text-size", { detail: "nonsense" }));
  expect(zoom).toHaveBeenLastCalledWith(1.5);
  window.dispatchEvent(new CustomEvent("thimbleby:text-size", { detail: "actual" }));
  expect(zoom).toHaveBeenLastCalledWith(1);
});

test("this device's text size wins over the workspace's, and the workspace's is used when the device has none or a broken one", () => {
  const zoom = inTheWindow();
  initAppearance({ brand_color: null, theme: "system", density: "comfortable", text_size: "larger" });
  expect(zoom).toHaveBeenLastCalledWith(1.5);
  window.localStorage.setItem("cockpit:text-size", "huge");
  initAppearance({ brand_color: null, theme: "system", density: "comfortable", text_size: "largest" });
  expect(zoom).toHaveBeenLastCalledWith(2);
  setTextSize("normal");
  initAppearance({ brand_color: null, theme: "system", density: "comfortable", text_size: "largest" });
  expect(zoom).toHaveBeenLastCalledWith(1);
});

test("a text size saved in Settings applies at once, and a value that is not a size is ignored", () => {
  const zoom = inTheWindow();
  expect(applyAppearanceChanges([{ key: "ui.text_size", after: "largest" }])).toBe(true);
  expect(zoom).toHaveBeenLastCalledWith(2);
  expect(applyAppearanceChanges([{ key: "ui.text_size", after: "enormous" }])).toBe(false);
});

test("a window bridge that fails to zoom leaves the page working", async () => {
  (window as unknown as { pywebview: unknown }).pywebview = { api: { zoom: vi.fn(async () => { throw new Error("gone"); }) } };
  expect(() => setTextSize("larger")).not.toThrow();
  expect(root().getAttribute("data-text-size")).toBe("larger");
});
