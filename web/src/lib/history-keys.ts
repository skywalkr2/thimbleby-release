// The computer's own keys for Back and Forward, in the installed app's window, which has no buttons for them: Command and the square
// brackets on a Mac, Alt and the arrows elsewhere. In a browser tab the keys are the browser's own. They never act while the person types
// in a field or a dialog is open, and Back never leaves the app for whatever the window showed before it.
import { inAppWindow } from "./external-links";
import { typing } from "./keys";

const FIRST = "firstOfVisit";

const onMac = (): boolean => /Mac/.test(navigator.platform || navigator.userAgent);

/** Which way a key asks to go, or null for any other key. */
export function historyKey(event: Pick<KeyboardEvent, "key" | "code" | "metaKey" | "ctrlKey" | "altKey" | "shiftKey">, mac: boolean): "back" | "forward" | null {
  if (event.ctrlKey || event.shiftKey) return null;
  if (mac) {
    if (!event.metaKey || event.altKey) return null;
    return event.key === "[" || event.code === "BracketLeft" ? "back" : event.key === "]" || event.code === "BracketRight" ? "forward" : null;
  }
  if (!event.altKey || event.metaKey) return null;
  return event.key === "ArrowLeft" ? "back" : event.key === "ArrowRight" ? "forward" : null;
}

const canGoBack = (): boolean =>
  !(window.history.state as Record<string, unknown> | null)?.[FIRST] && (window as { navigation?: { canGoBack?: boolean } }).navigation?.canGoBack !== false;

/** Set up once, as the app starts. Returns a way to stop. */
export function installHistoryKeys(): () => void {
  if (!inAppWindow()) {
    // The window's bridge may be ready only a moment after the page.
    window.addEventListener("pywebviewready", markFirst, { once: true });
  } else markFirst();
  const onKey = (event: KeyboardEvent) => {
    if (!inAppWindow() || event.defaultPrevented) return;
    const way = historyKey(event, onMac());
    if (!way) return;
    // The key is the app's here also while typing, where it does nothing, so the window never goes back with words unsaved.
    event.preventDefault();
    if (typing(event.target) || document.querySelector("[data-modal-open]")) return;
    if (way === "forward") window.history.forward();
    else if (canGoBack()) window.history.back();
  };
  window.addEventListener("keydown", onKey);
  return () => window.removeEventListener("keydown", onKey);
}

/** Marks the page the visit began at, so Back stops there. A page read again keeps the mark it had, or has none. */
function markFirst(): void {
  const how = (performance.getEntriesByType?.("navigation")[0] as PerformanceNavigationTiming | undefined)?.type;
  if (how && how !== "navigate") return;
  try {
    window.history.replaceState({ ...(window.history.state as object | null), [FIRST]: true }, "");
  } catch {
    // The history can't be written; Back then goes by what the browser says.
  }
}
