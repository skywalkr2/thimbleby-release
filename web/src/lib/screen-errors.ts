// An error in the screens reaches the app's log (design 6.13): the installed window has no console a person can open. What is sent is
// the error's kind and its places in the app's own built files, never its message, which can quote a record, a draft or what was typed.
// A screen that fails in a loop sends little: each error once while the page is open, and no more than `MOST` in all.
import { api, ApiError, type S } from "./api";

type ScreenError = S["ScreenErrorIn"];

const MOST = 10;
const PLACES = 6;
const KINDS = new Set<string>(["Error", "TypeError", "RangeError", "ReferenceError", "SyntaxError", "URIError", "DOMException"]);
const sent = new Set<string>();

/** The places in the app's own built files a stack names, innermost first. The error's message, which some browsers put at its head, is
 * left out before it is read. */
function placesIn(stack: string, message: string): ScreenError["places"] {
  const frames = message && stack.includes(message) ? stack.slice(stack.indexOf(message) + message.length) : stack;
  const own = new URL("assets/", document.baseURI).href;
  return Array.from(frames.matchAll(/(https?:\/\/[^\s()@]+\/)([\w.-]+\.js):(\d+):(\d+)/g))
    .filter((found) => found[1] === own)
    .slice(0, PLACES)
    .map((found) => ({ file: found[2], line: Number(found[3]), column: Number(found[4]) }));
}

/** What is said of an error. The drawing library's own errors are told apart by their number; what follows it can hold a value. */
export function described(way: ScreenError["way"], error: unknown, drawnBy?: string | null): ScreenError {
  const known = error instanceof Error || error instanceof DOMException;
  const name = error instanceof DOMException ? "DOMException" : known ? error.name : "other";
  const message = known ? error.message : "";
  const places = known ? placesIn((error as Error).stack ?? "", message) : [];
  const code = /^Minified React error #(\d{1,4})\b/.exec(message);
  return {
    way,
    kind: (KINDS.has(name) ? name : "other") as ScreenError["kind"],
    code: code ? Number(code[1]) : null,
    places: places.length > 0 ? places : placesIn(drawnBy ?? "", ""),
  };
}

/** Send one error to the app's log. It never fails in its turn: with no answer there is nothing more to do. */
export function reportScreenError(way: ScreenError["way"], error: unknown, drawnBy?: string | null): void {
  try {
    const found = described(way, error, drawnBy);
    const same = JSON.stringify([found.kind, found.code, found.places]);
    if (sent.has(same) || sent.size >= MOST) return;
    sent.add(same);
    void api.screenError(found).catch(() => undefined);
  } catch {
    // Nothing about an error may make another.
  }
}

/** Listen for what no part of a screen caught. A request that was refused or stopped is not an error of the screens. */
export function installScreenErrors(): () => void {
  const onError = (event: ErrorEvent) => {
    // With no error in it, it is a notice of the browser's own or a script of another address.
    if (event.error) reportScreenError("page", event.error);
  };
  const onRejection = (event: PromiseRejectionEvent) => {
    const reason: unknown = event.reason;
    if (reason instanceof ApiError || (reason instanceof DOMException && reason.name === "AbortError")) return;
    reportScreenError("promise", reason);
  };
  window.addEventListener("error", onError);
  window.addEventListener("unhandledrejection", onRejection);
  return () => {
    window.removeEventListener("error", onError);
    window.removeEventListener("unhandledrejection", onRejection);
  };
}

/** For tests: as when the page has just opened. */
export function forgetScreenErrors(): void {
  sent.clear();
}
